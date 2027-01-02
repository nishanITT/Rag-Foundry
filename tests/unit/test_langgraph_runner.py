from uuid import uuid4

from app.services.langgraph_runner import LangGraphJobRunner


def test_runner_passes_original_filename_to_ingestion_state():
    class Graph:
        state = None

        def invoke(self, state, config):
            self.state = state
            self.config = config
            return {"status": "published"}

    graph = Graph()
    job_id = uuid4()
    job = {
        "job_id": job_id,
        "collection_id": "workspace",
        "data_scope": "shared",
        "document_id": uuid4(),
        "revision_id": uuid4(),
        "source_path": "uploads/document-hash.docx",
        "original_filename": "report.docx",
        "metadata_schema": None,
        "graph_schema": None,
        "settings_snapshot": {},
    }

    assert LangGraphJobRunner(graph)(job) == {"status": "published"}
    assert graph.state["original_filename"] == "report.docx"
    assert graph.config["configurable"]["thread_id"] == str(job_id)
