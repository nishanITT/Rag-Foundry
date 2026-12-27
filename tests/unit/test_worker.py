import threading

from uuid import uuid4

from app.services.worker import IngestionWorker


class FakeRepository:
    def __init__(self):
        self.job = {"job_id": uuid4()}
        self.events = []

    def claim_next(self, worker_id):
        self.events.append(("claim", worker_id))
        return self.job

    def wait_for_schema_review(self, job_id, worker_id, proposal):
        self.events.append(("review", job_id, worker_id, proposal))

    def complete(self, job_id, worker_id, result):
        self.events.append(("complete", job_id, worker_id, result))

    def reject(self, job_id, worker_id):
        self.events.append(("reject", job_id, worker_id))

    def fail(self, job_id, worker_id, error_type):
        self.events.append(("fail", job_id, worker_id, error_type))


def test_worker_persists_published_outcome():
    repository = FakeRepository()
    result = {
        "status": "published",
        "table_result": ["table-1"],
        "vector_result": {"status": "empty", "count": 0},
        "graph_result": [],
    }
    worker = IngestionWorker(repository, lambda job: result, "worker-1")
    assert worker.run_once() is True
    assert repository.events[-1] == ("complete", repository.job["job_id"], "worker-1", result)


def test_worker_persists_graph_schema_interrupt():
    repository = FakeRepository()
    proposal = {"entity_types": ["Program"]}
    worker = IngestionWorker(
        repository,
        lambda job: {"__interrupt__": [object()], "proposal": proposal},
        "worker-2",
    )
    assert worker.run_once() is True
    assert repository.events[-1] == ("review", repository.job["job_id"], "worker-2", proposal)


def test_worker_does_not_publish_rejected_graph_review():
    repository = FakeRepository()
    worker = IngestionWorker(repository, lambda job: {"status": "rejected"}, "worker-reject")

    assert worker.run_once() is True
    assert repository.events[-1] == ("reject", repository.job["job_id"], "worker-reject")


def test_worker_records_failure_type_without_provider_error_text():
    repository = FakeRepository()

    def fail(job):
        raise RuntimeError("sensitive provider response")

    worker = IngestionWorker(repository, fail, "worker-3")
    assert worker.run_once() is True
    assert repository.events[-1] == ("fail", repository.job["job_id"], "worker-3", "RuntimeError")


def test_worker_returns_false_when_no_jobs_are_available():
    repository = FakeRepository()
    repository.claim_next = lambda worker_id: None
    worker = IngestionWorker(repository, lambda job: {}, "worker-4")
    assert worker.run_once() is False
    assert repository.events == []


def test_worker_renews_lease_during_long_running_job(monkeypatch):
    class HeartbeatRepository(FakeRepository):
        def renew_lease(self, job_id, worker_id):
            self.events.append(("renew", job_id, worker_id))
            return True

    monkeypatch.setattr("app.services.worker.LEASE_HEARTBEAT_SECONDS", 0.01)
    repository = HeartbeatRepository()
    finished = {"table_result": [], "vector_result": [], "graph_result": []}

    def run_long_job(job):
        threading.Event().wait(0.04)
        return finished

    worker = IngestionWorker(
        repository,
        run_long_job,
        "worker-long-job",
    )

    assert worker.run_once() is True

    assert sum(event[0] == "renew" for event in repository.events) >= 2
    assert repository.events[-1][0] == "complete"
