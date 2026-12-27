"""Claim and execute durable ingestion jobs."""

import logging
import threading
from typing import Any, Callable
from uuid import uuid4

logger = logging.getLogger(__name__)
LEASE_HEARTBEAT_SECONDS = 60


class IngestionWorker:
    """Run one claimed job and persist success, review, or failure state."""

    def __init__(self, repository: Any, run_job: Callable[[dict[str, Any]], dict[str, Any]], worker_id: str | None = None):
        self._repository = repository
        self._run_job = run_job
        self._worker_id = worker_id or str(uuid4())

    def run_once(self) -> bool:
        job = self._repository.claim_next(self._worker_id)
        if job is None:
            return False
        try:
            result = self._run_with_lease_heartbeat(job)
            if result.get("__interrupt__"):
                proposal = result.get("proposal")
                self._repository.wait_for_schema_review(job["job_id"], self._worker_id, proposal)
            elif result.get("status") == "rejected":
                self._repository.reject(job["job_id"], self._worker_id)
            else:
                self._repository.complete(job["job_id"], self._worker_id, result)
        except Exception as error:
            logger.error("Ingestion job failed: %s", type(error).__name__, extra={"job_id": str(job["job_id"])})
            self._repository.fail(job["job_id"], self._worker_id, type(error).__name__)
        return True

    def _run_with_lease_heartbeat(self, job: dict[str, Any]) -> dict[str, Any]:
        renew_lease = getattr(self._repository, "renew_lease", None)
        if not callable(renew_lease):
            return self._run_job(job)

        stopped = threading.Event()

        def maintain_lease() -> None:
            while not stopped.wait(LEASE_HEARTBEAT_SECONDS):
                try:
                    if not renew_lease(job["job_id"], self._worker_id):
                        logger.error("Ingestion worker lease was lost", extra={"job_id": str(job["job_id"])})
                        return
                except Exception as error:
                    logger.error("Ingestion worker lease renewal failed: %s", type(error).__name__,
                                 extra={"job_id": str(job["job_id"])})
                    continue

        heartbeat = threading.Thread(target=maintain_lease, name="ingestion-lease-heartbeat", daemon=True)
        heartbeat.start()
        try:
            return self._run_job(job)
        finally:
            stopped.set()
            heartbeat.join()
