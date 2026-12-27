from uuid import uuid4

import pytest

from app.indexing.graph_store.neo4j_store import delete_revision as delete_graph_revision
from app.indexing.json.postgres_table_store import delete_revision_tables
from app.indexing.vector_store.qdrant_store import delete_revision as delete_vector_revision
from app.services.revision_cleanup import RevisionCleanupRunner, build_store_cleanup
from app.services.job_repository import JobRepository


def test_qdrant_cleanup_filters_all_revision_keys():
    class Client:
        def delete(self, **kwargs):
            self.kwargs = kwargs

    client = Client()
    delete_vector_revision(client, "vectors", "c", "d", "r")
    condition_values = [condition.match.value for condition in client.kwargs["points_selector"].must]
    assert condition_values == ["c", "d", "r"]


def test_neo4j_cleanup_deletes_scoped_relations_then_only_their_orphans():
    queries = []

    class Result:
        def single(self):
            return {"entity_ids": ["source", "target"]}

        def consume(self):
            return None

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute_write(self, callback):
            callback(self)

        def run(self, query, **parameters):
            queries.append((query, parameters))
            return Result()

    class Driver:
        def session(self, database):
            return Session()

    delete_graph_revision(Driver(), "neo", "c", "d", "r")
    assert "relation.collection_id = $collection_id" in queries[0][0]
    assert "relation.document_id = $document_id AND relation.revision_id = $revision_id" in queries[0][0]
    assert "DELETE relation" in queries[1][0]
    assert "UNWIND $entity_ids AS entity_id" in queries[2][0]
    assert "WHERE NOT (entity)--() DELETE entity" in queries[2][0]
    assert queries[2][1] == {"entity_ids": ["source", "target"]}


def test_postgres_cleanup_refuses_active_revision_before_drops():
    statements = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, query, params=None):
            statements.append(query)

        def fetchone(self):
            return ("r",)

    class Connection:
        def transaction(self):
            return self

        def cursor(self):
            return Cursor()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    with pytest.raises(ValueError, match="active document revision"):
        delete_revision_tables(Connection(), "c", "d", "r")
    assert not any(statement.startswith("DROP TABLE") for statement in statements)


def test_cleanup_runner_retries_failed_cleanup_and_completes_owned_job():
    class Repository:
        def __init__(self):
            self.events = []

        def claim_cleanup(self, worker_id):
            self.events.append(("claim", worker_id))
            return {"collection_id": "c", "document_id": "d", "revision_id": "r"}

        def fail_cleanup(self, cleanup, worker_id, error):
            self.events.append(("fail", worker_id, error))

        def complete_cleanup(self, cleanup, worker_id):
            self.events.append(("complete", worker_id))

    repository = Repository()
    calls = []

    def cleanup(revision):
        calls.append(revision)
        if len(calls) == 1:
            raise RuntimeError("transient")

    runner = RevisionCleanupRunner(repository, cleanup, "worker")
    assert runner.run_once() and runner.run_once()
    assert [event[0] for event in repository.events] == ["claim", "fail", "claim", "complete"]
    assert calls[0]["revision_id"] == "r"


def test_repository_cleanup_claim_guards_active_and_delays_retry_exponentially():
    statements = []

    class Cursor:
        rowcount = 1

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, query, params=None):
            statements.append((query, params))

        def fetchone(self):
            return None

    class Connection:
        def transaction(self):
            return self

        def cursor(self):
            return Cursor()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    repository = JobRepository(lambda: Connection())
    assert repository.claim_cleanup("worker") is None
    repository.fail_cleanup(
        {"collection_id": "c", "document_id": "d", "revision_id": "r"}, "worker", "RuntimeError"
    )
    claim_query = statements[1][0]
    finish_query = statements[2][0]
    assert "NOT EXISTS (SELECT 1 FROM ingestion_documents" in claim_query
    assert "active_revision_id=cleanup.revision_id" in claim_query
    assert "next_attempt_at <= now()" in claim_query
    assert "make_interval(secs => LEAST(300, power(2, LEAST(attempts, 8))))" in finish_query


def test_store_cleanup_runs_all_scoped_adapters():
    events = []

    class Neo4j:
        def session(self, database):
            class Session:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def execute_write(self, callback):
                    callback(self)

                def run(self, query, **kwargs):
                    events.append(("neo4j", kwargs))
                    class Result:
                        def single(self):
                            return {"entity_ids": []}

                        def consume(self):
                            return None
                    return Result()
            return Session()

    class Qdrant:
        def delete(self, **kwargs):
            events.append(("qdrant", kwargs))

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, query, params=None):
            events.append(("postgres", query))

        def fetchone(self):
            return None

        def fetchall(self):
            return []

    class Postgres:
        def transaction(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return Cursor()

    cleanup = build_store_cleanup(Postgres(), Qdrant(), "vectors", Neo4j(), "neo")
    cleanup({"collection_id": "c", "document_id": uuid4(), "revision_id": uuid4()})
    assert {event[0] for event in events} == {"postgres", "qdrant", "neo4j"}


def test_store_cleanup_can_run_postgres_only():
    calls = []
    revision = {"collection_id": "c", "document_id": uuid4(), "revision_id": uuid4()}
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr("app.indexing.json.postgres_table_store.delete_revision_tables",
                            lambda *args: calls.append("postgres"))
        monkeypatch.setattr("app.indexing.vector_store.qdrant_store.delete_revision",
                            lambda *args: calls.append("qdrant"))
        monkeypatch.setattr("app.indexing.graph_store.neo4j_store.delete_revision",
                            lambda *args: calls.append("neo4j"))
        cleanup = build_store_cleanup(object(), None, "", None, "")
        cleanup(revision)
    assert calls == ["postgres"]
