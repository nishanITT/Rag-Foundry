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
