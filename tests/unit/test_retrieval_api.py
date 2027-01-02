from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.retrieval import attach_retrieval_route
from app.retrieval.scope import RequestScope, RevisionScope
from app.services.retrieval_runtime import PublishedRetrievalConfig


def configuration():
    return PublishedRetrievalConfig(
        version="published-4",
        system_prompt="Answer with evidence.",
        graph_planning_prompt="Plan graph retrieval.",
        table_planning_prompt="Plan table retrieval.",
        tool_descriptions={"lookup": "Lookup."},
        domain_configuration={"version": "domain-1", "terms": []},
        enabled_tools=frozenset({"lookup"}),
        filterable_fields=frozenset(),
    )


class Runtime:
    def __init__(self):
        self.calls = []

    def answer(self, **kwargs):
        self.calls.append(kwargs)
        return {"answer": "grounded", "citations": ["chunk-1"], "status": "complete"}


def test_retrieval_endpoint_uses_host_resolved_scope_and_configuration():
    runtime = Runtime()
    scope = RequestScope("principal", "workspace", ())
    seen = {}

    def resolve_context(authorization, collection_id):
        seen["authorization"] = authorization
        seen["collection_id"] = collection_id
        return scope, configuration()

    app = FastAPI()
    attach_retrieval_route(app, runtime, resolve_context)
    response = TestClient(app).post("/retrieval/answer", json={
        "collection_id": "collection-1", "question": "What is this?",
    }, headers={"Authorization": "Bearer host-token"})

    assert response.status_code == 200
    assert response.json() == {
        "answer": "grounded", "citations": ["chunk-1"], "status": "complete",
        "tools_called": [],
        "configuration_version": "published-4",
    }
    assert seen == {"authorization": "Bearer host-token", "collection_id": "collection-1"}
    assert len(runtime.calls) == 1
    assert runtime.calls[0]["scope"] is scope
    assert runtime.calls[0]["configuration"].version == "published-4"


def test_retrieval_endpoint_rejects_client_supplied_scope():
    app = FastAPI()
    attach_retrieval_route(app, Runtime(), lambda *_: (RequestScope("p", "w", ()), configuration()))

    response = TestClient(app).post("/retrieval/answer", json={
        "collection_id": "collection-1", "question": "What is this?",
        "scope": {"principal_id": "attacker", "workspace_id": "other", "revisions": []},
    })

    assert response.status_code == 422


def test_confidential_data_scope_is_host_resolved_and_rechecked():
    runtime = Runtime()
    scope = RequestScope("principal", "workspace", (
        RevisionScope("workspace", "shared-doc", "revision-1", "shared"),
        RevisionScope("workspace", "private-doc", "revision-2", "confidential"),
    ), "confidential")
    requested = []

    def resolve_context(_authorization, _collection_id, data_scope="shared"):
        requested.append(data_scope)
        return scope, configuration()

    app = FastAPI()
    attach_retrieval_route(app, runtime, resolve_context)
    response = TestClient(app).post("/retrieval/answer", json={
        "collection_id": "workspace", "question": "What is present?", "data_scope": "confidential",
    })

    assert response.status_code == 200
    assert requested == ["confidential", "confidential"]
    assert runtime.calls[0]["scope"].data_scope == "confidential"


def test_retrieval_endpoint_returns_safe_error_for_unavailable_context():
    def resolve_context(*_args):
        raise RuntimeError("database password must not be exposed")

    app = FastAPI()
    attach_retrieval_route(app, Runtime(), resolve_context)
    response = TestClient(app).post("/retrieval/answer", json={
        "collection_id": "collection-1", "question": "What is this?",
    })

    assert response.status_code == 503
    assert response.json()["detail"] == "Retrieval context is unavailable"
    assert "password" not in response.text


def test_retrieval_endpoint_discards_answer_when_scope_changes_during_request():
    runtime = Runtime()
    calls = 0

    def resolve_context(_authorization, _collection_id):
        nonlocal calls
        calls += 1
        if calls == 2:
            return RequestScope("principal", "workspace", (
                RevisionScope("collection", "document", "new-revision"),
            )), configuration()
        return RequestScope("principal", "workspace", ()), configuration()

    app = FastAPI()
    attach_retrieval_route(app, runtime, resolve_context)
    response = TestClient(app).post("/retrieval/answer", json={
        "collection_id": "collection-1", "question": "What is this?",
    })

    assert response.status_code == 409
    assert response.json()["detail"] == "Retrieval access changed during the request"


def test_history_failure_stops_both_answer_routes():
    def unavailable():
        raise RuntimeError("private database detail")

    app = FastAPI()
    runtime = Runtime()
    attach_retrieval_route(app, runtime, lambda *_: (RequestScope("p", "w", ()), configuration()), unavailable)
    client = TestClient(app)
    for path in ("/retrieval/answer", "/retrieval/answer/stream"):
        response = client.post(path, json={"collection_id": "w", "question": "Details?", "conversation_id": "thread"})
        assert response.status_code == 503
        assert response.json() == {"detail": "Conversation history is unavailable"}
    assert not runtime.calls


def test_file_serving_enforces_configured_root_and_document_access(tmp_path):
    from unittest.mock import MagicMock

    root = tmp_path / "custom"
    root.mkdir()
    source = root / "report.pdf"
    source.write_bytes(b"sample")
    scope = RequestScope("p", "w", (RevisionScope("w", "report", "rev", "shared"),))
    runtime = Runtime()
    factory = runtime._postgres_connection_factory = MagicMock()
    cursor = factory.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = (str(source), source.name)
    app = FastAPI()
    attach_retrieval_route(app, runtime, lambda *_: (scope, configuration()), upload_directory=root)
    client = TestClient(app)
    url = "/retrieval/documents/report/file?collection_id=w"
    assert client.get(url).content == b"sample"
    assert client.get(url.replace("report", "private")).status_code == 403
    cursor.fetchone.return_value = (str(tmp_path / "outside.pdf"), source.name)
    assert client.get(url).status_code == 403
    cursor.fetchone.return_value = (str(root / "missing.pdf"), source.name)
    assert client.get(url).status_code == 404


def test_stream_failure_logs_without_exposing_provider_details(caplog, capsys):
    import json

    class FailingRuntime:
        def answer(self, **kwargs):
            raise RuntimeError("private provider detail")

    app = FastAPI()
    attach_retrieval_route(app, FailingRuntime(), lambda *_: (RequestScope("p", "w", ()), configuration()))
    response = TestClient(app).post("/retrieval/answer/stream", json={"collection_id": "w", "question": "Details?"})
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1] == {"type": "error", "detail": "Retrieval is temporarily unavailable"}
    assert any(record.message == "Streaming retrieval failed" and record.error_type == "RuntimeError"
               for record in caplog.records)
    assert "private provider detail" not in response.text + caplog.text + capsys.readouterr().out
