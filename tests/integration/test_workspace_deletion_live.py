"""Opt-in isolated workspace deletion test against configured local stores."""
import os
from pathlib import Path
from uuid import uuid4

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    os.environ.get("RAG_FOUNDRY_LIVE_TEST") != "1", reason="requires explicitly enabled local services"
)]


def test_workspace_delete_retries_after_store_failure(tmp_path, monkeypatch):
    import psycopg
    from neo4j import GraphDatabase
    from qdrant_client import QdrantClient, models
    from fastapi.testclient import TestClient
    from app.core.settings import Settings
    from app.services.environment_factory import create_app_from_environment
    from app.services.local_auth import LocalAuthenticator
    from app.services.local_user_store import PostgresLocalUserStore
    import app.indexing.vector_store.qdrant_store as vectors

    settings = Settings.load(env_file=Path(".env"))
    dsn = settings.values["POSTGRES_DSN"]
    auth = LocalAuthenticator.from_environment(settings.values)
    auth.bind_user_store(PostgresLocalUserStore(lambda: psycopg.connect(dsn)))
    admin = next(user for user in auth.list_users() if "Admin" in user["roles"])
    token, _ = auth._issue(admin["user_id"], admin["role"], frozenset(admin["data_scopes"]), frozenset(admin["roles"]))
    headers = {"Authorization": f"Bearer {token}"}
    workspace = "deletion-test-" + uuid4().hex
    app = create_app_from_environment()
    client = TestClient(app)
    assert client.get("/workspace").status_code == 401
    assert client.get("/workspace", headers=headers).status_code == 200
    created = client.post("/workspaces", headers=headers, json={"collection_id": workspace, "name": "Deletion test"})
    assert created.status_code == 201, created.text
    upload = client.post(f"/collections/{workspace}/ingestion-jobs", headers=headers,
                         files={"file": ("test.pdf", b"%PDF-1.7 isolated test", "application/pdf")})
    assert upload.status_code == 202, upload.text
    assert client.delete(f"/workspaces/{workspace}", headers=headers).status_code == 503
    with psycopg.connect(dsn) as connection, connection.cursor() as cursor:
        cursor.execute("UPDATE ingestion_jobs SET status = 'failed' WHERE collection_id = %s", (workspace,))
        cursor.execute("SELECT document_id::text, revision_id::text, source_path FROM ingestion_jobs WHERE collection_id = %s", (workspace,))
        document_id, revision_id, source_path = cursor.fetchone()
    qdrant = QdrantClient(url=settings.values["QDRANT_URL"])
    collection = settings.values["QDRANT_COLLECTION"]
    dimensions = qdrant.get_collection(collection).config.params.vectors["dense"].size
    point_id = str(uuid4())
    qdrant.upsert(collection_name=collection, wait=True, points=[models.PointStruct(
        id=point_id, vector={"dense": [0.1] * dimensions},
        payload={"collection_id": workspace, "document_id": document_id, "revision_id": revision_id},
    )])
    neo4j = GraphDatabase.driver(settings.values["NEO4J_URI"], auth=(settings.values["NEO4J_USERNAME"], settings.values["NEO4J_PASSWORD"]))
    with neo4j.session(database=settings.values["NEO4J_DATABASE"]) as session:
        session.run("CREATE (a:IngestionEntity {id: $a})-[r:TEST {collection_id: $workspace, document_id: $document, revision_id: $revision}]->(b:IngestionEntity {id: $b})",
                    a=str(uuid4()), b=str(uuid4()), workspace=workspace, document=document_id, revision=revision_id).consume()
    original = vectors.delete_revision
    monkeypatch.setattr(vectors, "delete_revision", lambda *args: (_ for _ in ()).throw(RuntimeError("simulated outage")))
    assert client.delete(f"/workspaces/{workspace}", headers=headers).status_code == 503
    with psycopg.connect(dsn) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT deleting FROM workspaces WHERE collection_id = %s", (workspace,))
        assert cursor.fetchone() == (True,)
        cursor.execute("SELECT count(*) FROM ingestion_jobs WHERE collection_id = %s", (workspace,))
        assert cursor.fetchone() == (1,)
    assert client.post(f"/collections/{workspace}/ingestion-jobs", headers=headers,
                       files={"file": ("other.pdf", b"%PDF-1.7 other", "application/pdf")}).status_code != 202
    monkeypatch.setattr(vectors, "delete_revision", original)
    deleted = client.delete(f"/workspaces/{workspace}", headers=headers)
    assert deleted.status_code == 200, deleted.text
    assert qdrant.retrieve(collection_name=collection, ids=[point_id]) == []
    with neo4j.session(database=settings.values["NEO4J_DATABASE"]) as session:
        assert session.run("MATCH ()-[r]->() WHERE r.collection_id = $workspace RETURN count(r) AS count", workspace=workspace).single()["count"] == 0
    assert not Path(source_path).exists()
    with psycopg.connect(dsn) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM ingestion_jobs WHERE collection_id = %s", (workspace,))
        assert cursor.fetchone() == (0,)
        cursor.execute("SELECT count(*) FROM workspaces WHERE collection_id = %s", (workspace,))
        assert cursor.fetchone() == (0,)
    app.state.ingestion_resources.close()
    qdrant.close()
    neo4j.close()


def test_storage_guard_serializes_concurrent_registrations():
    import threading
    import psycopg
    from app.core.settings import Settings
    from app.services.job_repository import JobRepository

    dsn = Settings.load(env_file=Path(".env")).values["POSTGRES_DSN"]
    repository = JobRepository(lambda: psycopg.connect(dsn))
    entered = threading.Event()
    finished = threading.Event()

    def contender():
        entered.set()
        with repository.storage_guard():
            finished.set()

    with repository.storage_guard():
        thread = threading.Thread(target=contender)
        thread.start()
        assert entered.wait(5)
        assert not finished.wait(0.5)
    thread.join(timeout=5)
    assert finished.is_set()


def test_sample_spreadsheet_ingestion_and_retrieval(tmp_path):
    import time
    import psycopg
    from fastapi.testclient import TestClient
    from app.core.settings import Settings
    from app.services.environment_factory import create_app_from_environment
    from app.services.local_auth import LocalAuthenticator
    from app.services.local_user_store import PostgresLocalUserStore
    from app.services.retrieval_configuration_store import publish_configuration

    settings = Settings.load(env_file=Path(".env"))
    dsn = settings.values["POSTGRES_DSN"]
    auth = LocalAuthenticator.from_environment(settings.values)
    auth.bind_user_store(PostgresLocalUserStore(lambda: psycopg.connect(dsn)))
    admin = next(user for user in auth.list_users() if "Admin" in user["roles"] and "shared" in user["data_scopes"])
    token, _ = auth._issue(admin["user_id"], admin["role"], frozenset(admin["data_scopes"]), frozenset(admin["roles"]))
    headers = {"Authorization": f"Bearer {token}"}
    workspace = "e2e-test-" + uuid4().hex
    app = create_app_from_environment()
    from app.api.retrieval_configuration import REGISTERED_TOOLS, validate_configuration
    from openpyxl import Workbook
    config = {
        "system_prompt": "Use query_tables to answer table questions from evidence. Cite the returned evidence IDs.",
        "graph_planning_prompt": "Extract entity names relevant to the question.",
        "table_planning_prompt": "Select a catalog table and plan a bounded read-only query using its typed columns.",
        "tool_descriptions": {name: name.replace("_", " ") for name in REGISTERED_TOOLS},
        "enabled_tools": ["query_tables", "list_documents"],
        "domain_configuration": {"version": "test-1", "terms": []},
        "metadata_schema": {"version": 1, "fields": []},
        "filterable_fields": [],
    }
    validate_configuration(config)
    with TestClient(app) as client:
        response = client.post("/workspaces", headers=headers, json={"collection_id": workspace, "name": "Isolated ingestion test"})
        assert response.status_code == 201, response.text
        with psycopg.connect(dsn) as connection:
            publish_configuration(connection, workspace, config)
        sample = tmp_path / "clinic_operations.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Clinics"
        sheet.append(["Clinic", "Monthly patients", "Region"])
        sheet.append(["Clinic A", 120, "North"])
        sheet.append(["Clinic B", 80, "South"])
        workbook.save(sample)
        started = time.monotonic()
        response = client.post(f"/collections/{workspace}/ingestion-jobs", headers=headers,
                               files={"file": (sample.name, sample.read_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline:
            job = client.get(f"/collections/{workspace}/ingestion-jobs/{job_id}", headers=headers).json()
            if job["status"] in {"published", "failed", "rejected", "waiting_for_schema_review"}:
                break
            time.sleep(2)
        assert job["status"] == "published", f"Ingestion did not publish: {job}"
        print(f"Workbook ingestion and publication: {time.monotonic() - started:.2f}s", flush=True)
        catalog = client.get(f"/collections/{workspace}/ingestion-jobs/{job_id}/catalog", headers=headers)
        assert catalog.status_code == 200 and catalog.json()["tables"]
        started = time.monotonic()
        result = client.post("/retrieval/answer", headers=headers, json={"collection_id": workspace, "question": "What information is available in the clinic operations table?"})
        print(f"Workbook retrieval: {time.monotonic() - started:.2f}s", flush=True)
        assert result.status_code == 200, result.text
        assert result.json().get("status") == "complete", result.text
        assert "query_tables" in result.json().get("tools_called", [])
        assert result.json().get("citations")
        response = client.delete(f"/workspaces/{workspace}", headers=headers)
        assert response.status_code == 200, response.text
