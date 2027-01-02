import json
from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException

from app.services import environment_factory
from app.services.local_auth import hash_password


class FakeConnection:
    def __init__(self):
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True


def test_environment_factory_composes_and_closes_application_resources(tmp_path):
    connection = FakeConnection()
    qdrant = SimpleNamespace(close=Mock())
    neo4j = SimpleNamespace(close=Mock())
    checkpointer = SimpleNamespace()
    checkpointer_closed = Mock()
    captured = {}

    @contextmanager
    def checkpointer_context(_dsn):
        try:
            yield checkpointer
        finally:
            checkpointer_closed()

    @asynccontextmanager
    async def api_lifespan(_application):
        yield

    api = SimpleNamespace(router=SimpleNamespace(lifespan_context=api_lifespan), state=SimpleNamespace())

    def fake_create_app(**kwargs):
        captured.update(kwargs)
        return api

    values = {
        "POSTGRES_DSN": "postgresql://test",
        "WORKSPACE_COLLECTION_ID": "collection",
        "QDRANT_URL": "http://localhost:6333",
        "QDRANT_COLLECTION": "local",
        "NEO4J_URI": "bolt://localhost:7687",
        "NEO4J_USERNAME": "neo4j",
        "NEO4J_PASSWORD": "test",
        "NEO4J_DATABASE": "neo4j",
        "EXTRACTION_MODEL": "test-model",
        "OPENAI_API_KEY": "secret-key",
        "UPLOAD_DIRECTORY": str(tmp_path / "uploads"),
    }

    with (
        patch("psycopg.connect", return_value=connection),
        patch("qdrant_client.QdrantClient", return_value=qdrant) as qdrant_factory,
        patch("neo4j.GraphDatabase.driver", return_value=neo4j) as neo4j_factory,
        patch.object(environment_factory, "postgres_checkpointer", checkpointer_context),
        patch.object(environment_factory, "create_app", side_effect=fake_create_app),
    ):
        result = environment_factory.create_app_from_environment(
            authorize_collection=lambda _collection, _auth: True,
            environ=values,
        )

    assert result is api
    assert captured["runtime_dependencies"].qdrant_collection == "local"
    assert captured["runtime_dependencies"].postgres is connection
    assert captured["runtime_dependencies"].checkpointer is checkpointer
    assert captured["cleanup_worker"] is not None
    assert "OPENAI_API_KEY" not in captured["settings_snapshot"]
    assert captured["upload_directory"] == tmp_path / "uploads"
    qdrant_factory.assert_not_called()
    neo4j_factory.assert_not_called()

    async def close_lifespan():
        async with api.router.lifespan_context(api):
            pass

    import asyncio
    asyncio.run(close_lifespan())

    assert connection.closed
    qdrant.close.assert_not_called()
    neo4j.close.assert_not_called()
    checkpointer_closed.assert_called_once()


def test_environment_factory_connects_to_local_qdrant_without_api_key():
    connection = FakeConnection()
    qdrant = SimpleNamespace(close=Mock(), get_collections=Mock(return_value=[]))
    neo4j = SimpleNamespace(close=Mock())
    checkpointer = SimpleNamespace()
    captured = {}

    @contextmanager
    def checkpointer_context(_dsn):
        yield checkpointer

    @asynccontextmanager
    async def api_lifespan(_application):
        yield

    api = SimpleNamespace(router=SimpleNamespace(lifespan_context=api_lifespan), state=SimpleNamespace())

    def fake_create_app(**kwargs):
        captured.update(kwargs)
        return api

    with (
        patch("psycopg.connect", return_value=connection),
        patch("qdrant_client.QdrantClient", return_value=qdrant) as qdrant_factory,
        patch("neo4j.GraphDatabase.driver", return_value=neo4j),
        patch.object(environment_factory, "postgres_checkpointer", checkpointer_context),
        patch.object(environment_factory, "create_app", side_effect=fake_create_app),
    ):
        result = environment_factory.create_app_from_environment(
            authorize_collection=lambda _collection, _auth: True,
            environ={
                "POSTGRES_DSN": "postgresql://test",
                "QDRANT_URL": "http://localhost:6333",
                "QDRANT_COLLECTION": "rag_foundry_chunks",
            },
        )
        captured["runtime_dependencies"].qdrant.get_collections()
        import asyncio

        async def close_lifespan():
            async with result.router.lifespan_context(result):
                pass

        asyncio.run(close_lifespan())

    qdrant_factory.assert_called_once_with(url="http://localhost:6333")
    qdrant.close.assert_called_once()


def test_lazy_client_initializes_on_first_branch_use_and_closes():
    store = SimpleNamespace(read=Mock(return_value="ok"), close=Mock())
    factory = Mock(return_value=store)
    client = environment_factory._LazyClient(factory)

    factory.assert_not_called()
    assert client.read() == "ok"
    assert client.read() == "ok"
    factory.assert_called_once()
    client.close()
    store.close.assert_called_once()


def test_environment_factory_requires_store_configuration_before_connecting(tmp_path):
    with patch("psycopg.connect") as connect:
        with pytest.raises(ValueError, match="POSTGRES_DSN"):
            environment_factory.create_app_from_environment(
                authorize_collection=lambda _collection, _auth: True,
                env_file=tmp_path / "missing.env",
                environ={},
            )
    connect.assert_not_called()


def test_environment_factory_rejects_non_positive_worker_settings():
    with pytest.raises(ValueError, match="INGESTION_WORKER_POLL_SECONDS"):
        environment_factory._positive_float({"INGESTION_WORKER_POLL_SECONDS": "nan"},
                                            "INGESTION_WORKER_POLL_SECONDS", 1.0)
    with pytest.raises(ValueError, match="MAXIMUM_UPLOAD_BYTES"):
        environment_factory._positive_int({"MAXIMUM_UPLOAD_BYTES": "0"}, "MAXIMUM_UPLOAD_BYTES", 1)


def test_environment_factory_enforces_local_roles_without_exposing_user_settings():
    connection = FakeConnection()
    checkpointer = SimpleNamespace()

    @contextmanager
    def checkpointer_context(_dsn):
        yield checkpointer

    @asynccontextmanager
    async def api_lifespan(_application):
        yield

    api = SimpleNamespace(router=SimpleNamespace(lifespan_context=api_lifespan), state=SimpleNamespace())
    captured = {}

    def fake_create_app(**kwargs):
        captured.update(kwargs)
        return api

    values = {
        "POSTGRES_DSN": "postgresql://test",
        "QDRANT_URL": "http://localhost:6333",
        "QDRANT_COLLECTION": "local",
        "NEO4J_URI": "bolt://localhost:7687",
        "NEO4J_USERNAME": "neo4j",
        "NEO4J_PASSWORD": "test",
        "NEO4J_DATABASE": "neo4j",
        "EXTRACTION_MODEL": "test-model",
        "WORKSPACE_COLLECTION_ID": "collection",
        "LOCAL_AUTH_SECRET": "local-test-secret-with-at-least-32-chars",
        "LOCAL_AUTH_USERS_JSON": json.dumps({
            "manager": {"password_hash": hash_password("manager-pass"), "role": "Platform Manager"},
            "admin": {"password_hash": hash_password("admin-pass"), "role": "Admin"},
            "reader": {"password_hash": hash_password("reader-pass"), "role": "End User"},
        }),
    }
    with (
        patch("psycopg.connect", return_value=connection),
        patch("neo4j.GraphDatabase.driver"),
        patch.object(environment_factory, "postgres_checkpointer", checkpointer_context),
        patch.object(environment_factory, "create_app", side_effect=fake_create_app),
    ):
        result = environment_factory.create_app_from_environment(environ=values)
        auth = captured["local_auth"]
        manager = auth.sign_in("manager", "manager-pass")[0]
        admin = auth.sign_in("admin", "admin-pass")[0]
        reader = auth.sign_in("reader", "reader-pass")[0]

        assert captured["authorize_collection"]("collection", f"Bearer {admin}")
        assert not captured["authorize_collection"]("other-workspace", f"Bearer {admin}")
        assert not captured["authorize_collection"]("collection", f"Bearer {manager}")
        assert not captured["authorize_collection"]("collection", f"Bearer {reader}")
        assert captured["authorize_configuration"](f"Bearer {manager}", "collection", "publish")
        assert not captured["authorize_configuration"](f"Bearer {manager}", "other-workspace", "publish")
        assert captured["authorize_configuration"](f"Bearer {admin}", "collection", "read")
        assert not captured["authorize_configuration"](f"Bearer {admin}", "collection", "publish")
        assert captured["authorize_evaluation"](f"Bearer {admin}", "collection")
        assert not captured["authorize_evaluation"](f"Bearer {manager}", "collection")
        assert not captured["authorize_evaluation"](f"Bearer {reader}", "collection")
        assert "LOCAL_AUTH_USERS_JSON" not in captured["settings_snapshot"]
        with pytest.raises(HTTPException) as denied_scope:
            captured["resolve_retrieval_context"](f"Bearer {reader}", "collection", "confidential")
        assert denied_scope.value.status_code == 403

        import asyncio

        async def close_lifespan():
            async with result.router.lifespan_context(result):
                pass

        asyncio.run(close_lifespan())
