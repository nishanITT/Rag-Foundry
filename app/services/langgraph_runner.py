"""Resume LangGraph ingestion runs from durable job records."""

from pathlib import Path
from typing import Any


class LangGraphJobRunner:
    """Invoke or resume one compiled ingestion graph using the job ID as thread ID."""

    def __init__(self, graph: Any):
        self._graph = graph

    def __call__(self, job: dict[str, Any]) -> dict[str, Any]:
        config = {"configurable": {"thread_id": str(job["job_id"])}}
        if job.get("graph_proposal") and job.get("graph_schema"):
            from langgraph.types import Command

            return self._graph.invoke(
                Command(resume={"approved": True, "schema": job["graph_schema"]}),
                config=config,
            )
        initial_state = {
            "collection_id": job["collection_id"],
            "data_scope": job.get("data_scope", "shared"),
            "document_id": str(job["document_id"]),
            "revision_id": str(job["revision_id"]),
            "source_path": str(Path(job["source_path"])),
            "original_filename": job["original_filename"],
            "metadata_schema": job.get("metadata_schema"),
            "graph_schema": job.get("graph_schema"),
            "settings_snapshot": job["settings_snapshot"],
        }
        return self._graph.invoke(initial_state, config=config)
