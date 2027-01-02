"""Security checks in a disposable database, never in the application corpus."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    os.environ.get("RAG_FOUNDRY_LIVE_TEST") != "1", reason="requires explicit local integration opt-in",
)]


@pytest.fixture(scope="module")
def review_dsn():
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    from app.core.settings import Settings
    from app.services.migrations import apply_migrations

    base_dsn = Settings.load(env_file=Path(".env")).values["POSTGRES_DSN"]
    name = "review_test_" + uuid4().hex
    with psycopg.connect(base_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        dsn = make_conninfo(base_dsn, dbname=name)
        try:
            with psycopg.connect(dsn) as connection:
                apply_migrations(connection)
            yield dsn
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def corpus(review_dsn):
    import psycopg
    from psycopg import sql
    from psycopg.types.json import Jsonb
    from app.services.job_repository import JobRepository
    from app.services.workspace_store import create_workspace
    from app.retrieval.scope import RequestScope, RevisionScope

    workspace = "test_" + uuid4().hex
    repository = JobRepository(lambda: psycopg.connect(review_dsn))
    with psycopg.connect(review_dsn) as connection:
        create_workspace(connection, collection_id=workspace, name="Isolated review test")
    revisions, tables = [], []
    for data_scope in ("shared", "confidential"):
        job_id, _ = repository.submit(collection_id=workspace, data_scope=data_scope, source_hash="a" * 64,
                                      original_filename=data_scope + ".pdf", source_path="unused",
                                      settings_snapshot={}, metadata_schema=None, graph_schema=None)
        job = repository.get(workspace, job_id)
        table_name = "test_" + uuid4().hex
        doc, rev = str(job["document_id"]), str(job["revision_id"])
        with psycopg.connect(review_dsn) as connection, connection.cursor() as cursor:
            cursor.execute("UPDATE ingestion_jobs SET status='published' WHERE job_id=%s", (job_id,))
            cursor.execute("INSERT INTO ingestion_documents (collection_id,document_id,source_hash,active_revision_id,active_job_id,data_scope) VALUES (%s,%s,%s,%s,%s,%s)",
                           (workspace, doc, "a" * 64, rev, job_id, data_scope))
            cursor.execute(sql.SQL("CREATE TABLE {} (value TEXT)").format(sql.Identifier(table_name)))
            cursor.execute(sql.SQL("INSERT INTO {} VALUES (%s)").format(sql.Identifier(table_name)), (data_scope,))
            cursor.execute("INSERT INTO ingestion_table_catalog (table_id,collection_id,document_id,revision_id,postgres_name,origin,title,row_count,metadata,data_scope,sample_row) VALUES (%s,%s,%s,%s,%s,'worksheet',%s,1,%s,%s,%s)",
                           (table_name,workspace,doc,rev,table_name,data_scope,Jsonb({"columns":[{"name":"value","sql_type":"TEXT"}]}),data_scope,Jsonb({})))
            cursor.execute("INSERT INTO ingestion_narrative_sections (section_id,collection_id,document_id,revision_id,block_id,text,source) VALUES (%s,%s,%s,%s,'block',%s,'{}')",
                           (table_name,workspace,doc,rev,(data_scope + " evidence ") * 12))
        revisions.append(RevisionScope(workspace, doc, rev, data_scope))
        tables.append(table_name)
    return RequestScope("shared-manager", workspace, (revisions[0],)), tuple(revisions), tables


def test_custom_sql_reads_only_authorized_active_catalog_tables(review_dsn, corpus):
    import psycopg
    from app.retrieval.custom_tools import execute_sql_tool

    scope, _, tables = corpus
    with psycopg.connect(review_dsn) as connection:
        # Tool lookup already started a transaction on this connection.
        original_path = connection.execute("SHOW search_path").fetchone()
        result = execute_sql_tool(connection, {"sql": f"SELECT value FROM {tables[0]} WHERE value=%s", "parameters":["value"]}, {"value":"shared"}, scope)
        assert result["rows"] == [{"value":"shared"}]
        result = execute_sql_tool(connection, {"sql": f"WITH x AS (SELECT * FROM {tables[0]}) SELECT count(*) AS total FROM x"}, {}, scope)
        assert result["rows"] == [{"total":1}]
        assert connection.execute("SHOW search_path").fetchone() == original_path
        for table in ("local_users", "ingestion_narrative_sections", tables[1]):
            with pytest.raises(ValueError, match="authorized workspace catalog"):
                execute_sql_tool(connection, {"sql": f"SELECT * FROM {table}"}, {}, scope)
        connection.execute("UPDATE ingestion_jobs SET status='failed' WHERE collection_id=%s", (scope.workspace_id,))
        with pytest.raises(ValueError, match="authorized workspace catalog"):
            execute_sql_tool(connection, {"sql": f"SELECT * FROM {tables[0]}"}, {}, scope)
        assert connection.execute("SELECT 1").fetchone() == (1,)


def test_refinement_excludes_confidential_filenames_tables_and_excerpts(review_dsn, corpus):
    import psycopg
    from app.services.configuration_refiner import collect_workspace_context

    scope, _, _ = corpus
    with psycopg.connect(review_dsn) as connection:
        context = collect_workspace_context(connection, scope.workspace_id, data_scopes=("shared",))
        assert [row["filename"] for row in context["documents"]] == ["shared.pdf"]
        assert [row["title"] for row in context["tables"]] == ["shared"]
        assert [row["filename"] for row in context["narrative_excerpts"]] == ["shared.pdf"]
        assert all("confidential" not in row["excerpt"] for row in context["narrative_excerpts"])
        both = collect_workspace_context(connection, scope.workspace_id, data_scopes=("shared","confidential"))
        assert len(both["documents"]) == 2


def test_login_budget_is_atomic_across_store_instances(review_dsn):
    import psycopg
    from app.services.local_user_store import PostgresLocalUserStore

    key = uuid4().hex
    def reserve(_):
        return PostgresLocalUserStore(lambda: psycopg.connect(review_dsn)).reserve_login_attempt(key, 8, 60)
    with ThreadPoolExecutor(max_workers=12) as pool:
        assert sum(pool.map(reserve, range(20))) == 8
    store = PostgresLocalUserStore(lambda: psycopg.connect(review_dsn))
    with psycopg.connect(review_dsn) as connection:
        connection.execute("UPDATE local_login_attempts SET window_start=now()-interval '2 minutes' WHERE client_hash=%s", (key,))
    assert store.reserve_login_attempt(key, 1, 60)
    assert not store.reserve_login_attempt(key, 1, 60)
    store.clear_login_attempts(key)
    assert store.reserve_login_attempt(key, 1, 60)
