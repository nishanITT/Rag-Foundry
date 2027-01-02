from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import retrieval_configuration


def configuration():
    tools = {
        "search_narrative": "Search authorized narrative chunks.",
        "search_graph": "Search authorized graph facts.",
        "query_tables": "Query authorized structured tables.",
        "narrow_documents": "Narrow search to authorized documents.",
        "domain_lookup": "Look up a term in the glossary.",
        "list_documents": "List authorized published documents and tables.",
    }
    return {
        "system_prompt": "Answer from authorized evidence.",
        "graph_planning_prompt": "Plan graph search.",
        "table_planning_prompt": "Plan table search.",
        "tool_descriptions": tools,
        "enabled_tools": list(tools),
        "domain_configuration": {"version": "1", "terms": []},
        "metadata_schema": {"version": 1, "fields": []},
        "filterable_fields": [],
    }


class FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def build_client(monkeypatch, authorized=True, refine=None):
    calls = []
    monkeypatch.setattr(retrieval_configuration.store, "get_draft", lambda *_: None)
    monkeypatch.setattr(retrieval_configuration.store, "save_draft", lambda *args: calls.append(("save", args[-1])))
    monkeypatch.setattr(retrieval_configuration.store, "publish_configuration", lambda *args: calls.append(("publish", args[-1])) or 4)
    monkeypatch.setattr(
        retrieval_configuration.store,
        "list_versions",
        lambda *_: [(4, datetime(2026, 1, 1, tzinfo=timezone.utc), configuration())],
    )
    app = FastAPI()
    retrieval_configuration.attach_retrieval_configuration_routes(
        app,
        connection_factory=FakeConnection,
        refine_configuration=refine,
        authorize_configuration=lambda _authorization, _collection, _action: authorized,
    )
    return TestClient(app), calls


def test_draft_save_publish_and_version_history(monkeypatch):
    client, calls = build_client(monkeypatch)
    path = "/collections/demo/retrieval-configuration"
    assert client.get(path + "/draft").json() == {"configuration": None}
    payload = {"configuration": configuration()}
    assert client.put(path + "/draft", json=payload).json() == {"status": "saved"}
    assert client.post(path + "/publish", json=payload).json()["version"] == 4
    versions = client.get(path + "/versions").json()["versions"]
    assert versions[0]["version"] == 4
    assert [event for event, _value in calls] == ["save", "publish"]


def test_configuration_routes_require_host_authorization(monkeypatch):
    client, _calls = build_client(monkeypatch, authorized=False)
    response = client.post(
        "/collections/demo/retrieval-configuration/publish",
        json={"configuration": configuration()},
    )
    assert response.status_code == 404


def test_configuration_publish_rejects_unregistered_tool(monkeypatch):
    client, _calls = build_client(monkeypatch)
    invalid = configuration()
    invalid["enabled_tools"].append("unknown")
    response = client.post(
        "/collections/demo/retrieval-configuration/publish",
        json={"configuration": invalid},
    )
    assert response.status_code == 422


def test_publish_logs_refinement_failure_and_preserves_submitted_config(monkeypatch, caplog):
    def fail(*args):
        raise RuntimeError("private provider detail")

    client, calls = build_client(monkeypatch, refine=fail)
    response = client.post("/collections/demo/retrieval-configuration/publish",
                           json={"configuration": configuration(), "refine": True})
    assert response.status_code == 200
    assert "private provider detail" not in response.text
    assert "Configuration refinement failed" in caplog.text
    assert calls[0][0] == "publish"
    assert calls[0][1]["system_prompt"] == configuration()["system_prompt"]
