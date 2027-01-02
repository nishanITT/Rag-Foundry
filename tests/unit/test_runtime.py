import asyncio
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.runtime import WorkerLoop
from app.services.local_auth import LocalAuthenticator, hash_password
from unittest.mock import patch


class Repository:
    def __init__(self):
        self.claims = 0

    def claim_next(self, worker_id):
        self.claims += 1
        return None

    def get(self, collection_id, job_id):
        return None


def test_worker_loop_starts_polls_and_stops_cleanly():
    repository = Repository()
    from app.services.worker import IngestionWorker

    loop = WorkerLoop(IngestionWorker(repository, lambda job: {}), poll_interval=0.01)

    async def exercise():
        loop.start()
        await asyncio.sleep(0.03)
        await loop.stop()
        claims_after_stop = repository.claims
        await asyncio.sleep(0.02)
        return claims_after_stop

    claims_after_stop = asyncio.run(exercise())
    assert claims_after_stop >= 1
    assert repository.claims == claims_after_stop


def test_worker_loop_requires_positive_poll_interval():
    from app.services.worker import IngestionWorker

    with pytest.raises(ValueError, match="poll interval"):
        WorkerLoop(IngestionWorker(Repository(), lambda job: {}), poll_interval=0)


def test_application_wires_api_and_worker_lifecycle(tmp_path: Path):
    repository = Repository()
    app = create_app(
        repository=repository,
        run_job=lambda job: {"status": "published"},
        upload_directory=tmp_path,
        settings_snapshot={"CHUNK_SIZE_CHARACTERS": 512},
        authorize_collection=lambda collection_id, authorization: authorization == "Bearer test",
        worker_poll_seconds=0.01,
    )

    with TestClient(app) as client:
        assert client.get("/workspace").status_code == 401
        workspace = client.get("/workspace", headers={"Authorization": "Bearer test"})
        assert workspace.status_code == 200
        assert workspace.json() == {"collection_id": "workspace"}
        response = client.get(
            f"/collections/test/ingestion-jobs/{uuid4()}",
            headers={"Authorization": "Bearer test"},
        )
        assert response.status_code == 404

    assert repository.claims >= 1
    assert app.state.ingestion_worker is not None


def test_admin_schema_status_reports_published_schema_and_denies_manager(tmp_path: Path):
    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, query, _parameters=None):
            self.query = query

        def fetchone(self):
            return ("shared", {"version": 1, "entities": []})

    class Connection:
        def cursor(self):
            return Cursor()

    @contextmanager
    def connection_factory():
        yield Connection()

    auth = LocalAuthenticator({
        "admin": {"password_hash": hash_password("admin-password"), "role": "Admin"},
        "manager": {"password_hash": hash_password("manager-password"), "role": "Platform Manager"},
    }, "local-test-secret-with-at-least-32-chars")
    app = create_app(
        repository=Repository(), run_job=lambda job: {}, upload_directory=tmp_path,
        settings_snapshot={}, authorize_collection=lambda *_args: True,
        local_auth=auth, configuration_connection_factory=connection_factory,
    )
    published = (3, {"metadata_schema": {"version": 1, "fields": [
        {"name": "department"},
    ]}})
    with patch("app.services.retrieval_configuration_store.get_latest_published", return_value=published):
        with TestClient(app) as client:
            admin = client.post("/auth/login", json={"user_id": "admin", "password": "admin-password"}).json()
            status = client.get("/admin/schema-status", headers={"Authorization": f"Bearer {admin['access_token']}"})
            assert status.status_code == 200
            assert status.json()["metadata_schema"] == {"configured": True, "fields": ["department"]}
            manager = client.post("/auth/login", json={"user_id": "manager", "password": "manager-password"}).json()
            denied = client.get("/admin/schema-status", headers={"Authorization": f"Bearer {manager['access_token']}"})
            assert denied.status_code == 403


def test_application_schedules_revision_cleanup_worker(tmp_path: Path):
    class CleanupWorker:
        def __init__(self):
            self.calls = 0

        def run_once(self):
            self.calls += 1
            return False

    cleanup_worker = CleanupWorker()
    app = create_app(
        repository=Repository(), run_job=lambda job: {"status": "published"},
        upload_directory=tmp_path, settings_snapshot={},
        authorize_collection=lambda _collection_id, _authorization: True,
        worker_poll_seconds=0.01, cleanup_worker=cleanup_worker, cleanup_poll_seconds=0.01,
    )

    with TestClient(app):
        import time
        time.sleep(0.04)

    assert cleanup_worker.calls >= 1
    assert app.state.revision_cleanup_worker is cleanup_worker
    assert app.state.revision_cleanup_loop is not None


def test_application_mounts_retrieval_only_with_runtime_and_host_context(tmp_path: Path):
    from app.retrieval.scope import RequestScope
    from app.services.retrieval_runtime import PublishedRetrievalConfig

    class RetrievalRuntime:
        def answer(self, **_kwargs):
            return {"answer": "grounded", "citations": [], "status": "insufficient"}

    configuration = PublishedRetrievalConfig(
        version="published-1", system_prompt="Ground answers.",
        graph_planning_prompt="Plan graph.", table_planning_prompt="Plan table.",
        tool_descriptions={"lookup": "Lookup."},
        domain_configuration={"version": "domain-1", "terms": []},
        enabled_tools=frozenset({"lookup"}), filterable_fields=frozenset(),
    )
    app = create_app(
        repository=Repository(), run_job=lambda job: {}, upload_directory=tmp_path,
        settings_snapshot={}, authorize_collection=lambda _collection, _authorization: True,
        worker_poll_seconds=0.01, retrieval_runtime=RetrievalRuntime(),
        resolve_retrieval_context=lambda _authorization, _collection: (
            RequestScope("principal", "workspace", ()), configuration,
        ),
    )

    with TestClient(app) as client:
        response = client.post("/retrieval/answer", json={
            "collection_id": "collection", "question": "Explain this.",
        })

    assert response.status_code == 200
    assert response.json()["configuration_version"] == "published-1"


def test_application_requires_one_runtime_source(tmp_path: Path):
    with pytest.raises(ValueError, match="exactly one"):
        create_app(
            repository=Repository(), upload_directory=tmp_path, settings_snapshot={},
            authorize_collection=lambda collection_id, authorization: True,
        )


def test_table_only_job_does_not_require_graphiti_configuration(tmp_path: Path):
    from openpyxl import Workbook

    from app.core.settings import Settings
    from app.services.runtime_factory import RuntimeDependencies, build_runtime_runner

    source = tmp_path / "empty.xlsx"
    workbook = Workbook()
    workbook.active.append(("value",))
    workbook.active.append(("table-only",))
    workbook.save(source)
    workbook.close()

    class Postgres:
        def transaction(self):
            return self

        def cursor(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, *args):
            return None

        def executemany(self, *args):
            return None

        def fetchone(self):
            return None

    settings = Settings.load(environ={"EXTRACTION_PROVIDER": "groq"})
    runner = build_runtime_runner(
        RuntimeDependencies(
            settings=settings, postgres=Postgres(), qdrant=None, qdrant_collection="",
            neo4j_driver=object(), checkpointer=None, parsers={},
        ),
        extraction_client_factory=lambda **kwargs: pytest.fail("table-only jobs must not create an LLM client"),
        embedding_client_factory=lambda **kwargs: pytest.fail("table-only jobs must not create an embedding client"),
    )

    result = runner({
        "job_id": str(uuid4()), "collection_id": "collection", "document_id": str(uuid4()),
        "revision_id": str(uuid4()), "source_path": str(source), "original_filename": source.name,
        "settings_snapshot": {},
        "metadata_schema": None, "graph_schema": None,
    })

    assert result["status"] == "published"
    assert result["graph_result"] == {"status": "empty", "count": 0}
