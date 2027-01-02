from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import evaluation
from app.retrieval.scope import RequestScope
from app.services.retrieval_runtime import PublishedRetrievalConfig


class FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def build_client(monkeypatch, authorized=True):
    scope = RequestScope("admin-1", "workspace-1", ())
    configuration = PublishedRetrievalConfig(
        version="v1",
        system_prompt="Answer from authorized sources.",
        graph_planning_prompt="Plan graph search.",
        table_planning_prompt="Plan table search.",
        tool_descriptions={},
        domain_configuration={"version": "1", "terms": []},
        enabled_tools=frozenset(),
        filterable_fields=frozenset(),
    )
    captured = {}
    monkeypatch.setattr(
        evaluation,
        "run_items",
        lambda items, runtime, actual_scope, config, judge, model: [
            {"item_id": items[0].id, "correctness": 1.0}
        ],
    )
    monkeypatch.setattr(evaluation, "summarize", lambda results: {"items": len(results)})
    monkeypatch.setattr(
        evaluation,
        "save_run",
        lambda connection, **values: captured.update(values) or "run-1",
    )
    app = FastAPI()
    evaluation.attach_evaluation_routes(
        app,
        runtime=object(),
        resolve_context=lambda authorization, collection: (scope, configuration),
        authorize_evaluation=lambda authorization, collection: authorized and authorization == "Bearer admin",
        connection_factory=FakeConnection,
        judge_client_factory=lambda: object(),
        judge_model="judge-model",
    )
    return TestClient(app), captured


def test_evaluation_route_is_role_authorized(monkeypatch):
    client, _captured = build_client(monkeypatch, authorized=False)
    response = client.post(
        "/evaluation/runs",
        data={"collection_id": "policy"},
        files={"file": ("dataset.jsonl", b'{"id":"q1","question":"What?","answer_key_points":["answer"]}')},
    )
    assert response.status_code == 404


def test_evaluation_run_uses_published_context_and_scopes_saved_record(monkeypatch):
    client, captured = build_client(monkeypatch)
    response = client.post(
        "/evaluation/runs",
        headers={"Authorization": "Bearer admin"},
        data={"collection_id": "policy"},
        files={"file": ("dataset.jsonl", b'{"id":"q1","question":"What?","answer_key_points":["answer"]}')},
    )
    assert response.status_code == 200
    assert response.json() == {"run_id": "run-1", "item_count": 1, "summary": {"items": 1}}
    assert captured["collection_id"] == "policy"
    assert captured["config_version"] == "v1"
    assert captured["model"] == "judge-model"


def test_evaluation_rejects_unsupported_dataset_format(monkeypatch):
    client, _captured = build_client(monkeypatch)
    response = client.post(
        "/evaluation/runs",
        headers={"Authorization": "Bearer admin"},
        data={"collection_id": "policy"},
        files={"file": ("dataset.csv", b"id,question")},
    )
    assert response.status_code == 415


def test_evaluation_compare_returns_paired_metrics_for_compatible_runs(monkeypatch):
    client, _captured = build_client(monkeypatch)
    created = datetime.now(timezone.utc)
    headers = {
        run_id: (run_id, created, "dataset", "v1", "corpus", "index", "judge-model", {"items": 1})
        for run_id in ("baseline", "candidate")
    }
    items = {
        "baseline": [{"item_id": "q1", "correctness": 0.5, "doc_recall": 0.0,
                      "page_recall": 0.0, "has_citation": False, "latency_seconds": 2.0}],
        "candidate": [{"item_id": "q1", "correctness": 1.0, "doc_recall": 1.0,
                       "page_recall": 0.5, "has_citation": True, "latency_seconds": 1.0}],
    }
    monkeypatch.setattr(evaluation, "get_run", lambda _connection, run_id, _collection: headers.get(run_id))
    monkeypatch.setattr(evaluation, "load_run_items", lambda _connection, run_id: items[run_id])

    response = client.post(
        "/evaluation/compare?collection_id=policy",
        headers={"Authorization": "Bearer admin"},
        json={"baseline_run_id": "baseline", "candidate_run_id": "candidate"},
    )

    assert response.status_code == 200
    assert response.json()["metrics"]["correctness"]["mean_delta"] == 0.5
    assert response.json()["metrics"]["doc_recall"]["mean_delta"] == 1.0
    assert response.json()["metrics"]["latency_seconds"]["latency_median_pct_change"] == -50.0


def test_evaluation_compare_rejects_incompatible_runs(monkeypatch):
    client, _captured = build_client(monkeypatch)
    created = datetime.now(timezone.utc)
    monkeypatch.setattr(
        evaluation,
        "get_run",
        lambda _connection, run_id, _collection: (
            run_id, created, "dataset", "v1", "corpus", "index-a" if run_id == "baseline" else "index-b",
            "judge-model", {"items": 1},
        ),
    )
    response = client.post(
        "/evaluation/compare?collection_id=policy",
        headers={"Authorization": "Bearer admin"},
        json={"baseline_run_id": "baseline", "candidate_run_id": "candidate"},
    )
    assert response.status_code == 422
