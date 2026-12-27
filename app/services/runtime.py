"""Coordinate the API and a single durable-job worker lifecycle."""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

from app.services.worker import IngestionWorker

logger = logging.getLogger(__name__)


class WorkerLoop:
    """Poll the existing worker until the application shuts down."""

    def __init__(self, worker: IngestionWorker, poll_interval: float = 1.0):
        if poll_interval <= 0:
            raise ValueError("Worker poll interval must be positive")
        self._worker = worker
        self._poll_interval = poll_interval
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        """Start one worker task; reject a second start on the same loop."""
        if self._task is not None:
            raise RuntimeError("Worker loop has already been started")
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="ingestion-worker")

    async def stop(self) -> None:
        """Stop polling and wait for any current job to finish."""
        task = self._task
        if task is None:
            return
        self._stop.set()
        await task
        self._task = None

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                processed = await asyncio.to_thread(self._worker.run_once)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.error("Ingestion worker poll failed: %s", type(error).__name__)
                processed = False
            if not processed:
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=self._poll_interval)
                except TimeoutError:
                    pass


def attach_worker_lifecycle(api: Any, worker: IngestionWorker, poll_interval: float = 1.0,
                            cleanup_worker: Any | None = None,
                            cleanup_poll_interval: float = 30.0) -> Any:
    """Run ingestion and optional revision-cleanup loops in the app lifespan."""
    loop = WorkerLoop(worker, poll_interval)
    cleanup_loop = (WorkerLoop(cleanup_worker, cleanup_poll_interval)
                    if cleanup_worker is not None else None)
    previous_lifespan = api.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application: Any):
        async with previous_lifespan(application):
            loop.start()
            if cleanup_loop is not None:
                cleanup_loop.start()
            try:
                yield
            finally:
                if cleanup_loop is not None:
                    await cleanup_loop.stop()
                await loop.stop()

    api.router.lifespan_context = lifespan
    api.state.ingestion_worker = worker
    api.state.worker_loop = loop
    api.state.revision_cleanup_worker = cleanup_worker
    api.state.revision_cleanup_loop = cleanup_loop
    return api
