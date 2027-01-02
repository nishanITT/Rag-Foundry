from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.services.job_repository import JobRepository
from app.services.revision_manifest import manifests_from_state


def test_manifest_requires_every_store_and_preserves_empty_outcomes():
    state = {
        "table_result": ["table-1"],
        "vector_result": {"status": "empty", "count": 0},
        "graph_result": [],
    }

    manifests = manifests_from_state(state)

    assert [(item.stage, item.outcome, item.output_count) for item in manifests] == [
        ("tables", "complete", 1),
        ("vectors", "empty", 0),
        ("graph", "empty", 0),
    ]
    with pytest.raises(ValueError, match="graph has no valid"):
        manifests_from_state({"table_result": [], "vector_result": []})


def test_manifest_rejects_duplicate_or_unverified_outputs():
    with pytest.raises(ValueError, match="duplicate"):
        manifests_from_state({
            "table_result": ["same", "same"], "vector_result": [], "graph_result": [],
        })
    with pytest.raises(ValueError, match="valid complete or empty"):
        manifests_from_state({"table_result": [], "vector_result": None, "graph_result": []})
    with pytest.raises(ValueError, match="nonempty strings"):
        manifests_from_state({"table_result": [None], "vector_result": [], "graph_result": []})
    with pytest.raises(ValueError, match="count does not match"):
        manifests_from_state({
            "table_result": [],
            "vector_result": {"status": "complete", "ids": ["v1"], "count": 2},
            "graph_result": [],
        })


class FakeCursor:
    def __init__(self):
        self.queries = []
        self.rowcount = 1
        self.active_job_id = None
        self.submitted_at = datetime(2026, 12, 20, tzinfo=timezone.utc)
        self.active_submitted_at = datetime(2026, 12, 20, tzinfo=timezone.utc)
        self.fetch_results = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=()):
        self.queries.append((query, params))

    def fetchone(self):
        query = self.queries[-1][0]
        if "SELECT collection_id" in query:
            return ("collection", "shared", uuid4(), uuid4(), "a" * 64, self.submitted_at)
        if "SELECT active_job_id" in query:
            return (self.active_job_id,) if self.active_job_id is not None else None
        if "SELECT created_at" in query:
            return (self.active_submitted_at,)
        return None


class FakeConnection:
    def __init__(self):
        self.cursor_value = FakeCursor()
        self.transaction_count = 0

    @contextmanager
    def transaction(self):
        self.transaction_count += 1
        yield

    def cursor(self):
        return self.cursor_value

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_completion_records_manifests_and_activates_revision_in_one_transaction():
    connection = FakeConnection()
    repository = JobRepository(lambda: connection)
    state = {
        "table_result": ["table-1"],
        "vector_result": ["vector-1"],
        "graph_result": [],
    }

    repository.complete(uuid4(), "worker", state)

    assert connection.transaction_count == 1
    statements = [query for query, _ in connection.cursor_value.queries]
    assert sum("INSERT INTO ingestion_stage_manifests" in query for query in statements) == 3
    assert any("pg_advisory_xact_lock" in query for query in statements)
    pointer_write = next(i for i, query in enumerate(statements) if "INSERT INTO ingestion_documents" in query)
    terminal_write = next(i for i, query in enumerate(statements) if "SET status='published'" in query)
    assert pointer_write < terminal_write


def test_older_revision_cannot_replace_a_newer_active_revision():
    connection = FakeConnection()
    connection.cursor_value.active_job_id = uuid4()
    connection.cursor_value.active_submitted_at = datetime(2026, 12, 21, tzinfo=timezone.utc)
    repository = JobRepository(lambda: connection)
    state = {"table_result": [], "vector_result": [], "graph_result": []}

    with pytest.raises(RuntimeError, match="newer document revision"):
        repository.complete(uuid4(), "worker", state)

    statements = [query for query, _ in connection.cursor_value.queries]
    assert not any("INSERT INTO ingestion_documents" in query for query in statements)
    assert not any("SET status='published'" in query for query in statements)


def test_worker_lease_renewal_is_fenced_to_the_running_owner():
    connection = FakeConnection()
    repository = JobRepository(lambda: connection)
    job_id = uuid4()

    assert repository.renew_lease(job_id, "worker-1") is True

    query, parameters = connection.cursor_value.queries[-1]
    assert "SET claimed_at=now()" in query
    assert "status='running' AND worker_id=%s" in query
    assert parameters == (job_id, "worker-1")

    connection.cursor_value.rowcount = 0
    assert repository.renew_lease(job_id, "worker-2") is False
