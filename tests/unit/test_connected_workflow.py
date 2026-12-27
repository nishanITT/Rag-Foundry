import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from langgraph.checkpoint.memory import InMemorySaver

from app.models.contracts import NarrativeBlock, ParsedDocument, SourceLocation, StructuredTable
from app.workflow.connected_ingestion import build_connected_workflow
from app.core.settings import Settings


def test_connected_workflow_passes_real_chunk_to_stages():
    graph_schema = json.loads((Path(__file__).resolve().parents[2] / "config/graph-schema.example.json").read_text())
    document = ParsedDocument("c", "d", "r", (NarrativeBlock("hello", SourceLocation("block")),), ())
    settings = Settings.load(environ={"EMBEDDING_DIMENSIONS": "2"})
    responses = SimpleNamespace(create=lambda **kwargs: SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.1, 0.2])]))
    client = SimpleNamespace(embeddings=responses)
    calls = []

    def capture_vectors(client, collection, parsed, embeddings, metadata, fields, dimensions, point_factory, sparse_vectors):
        calls.append((embeddings[0].chunk.text, metadata, dimensions))
        return [embeddings[0].chunk.chunk_id]

    sparse_client = SimpleNamespace(encode_documents=lambda texts: [SimpleNamespace(indices=[1], values=[1.0]) for _ in texts])
    with patch("app.workflow.connected_ingestion.store_tables"), \
         patch("app.workflow.connected_ingestion.create_hnsw_collection"), \
         patch("app.workflow.connected_ingestion.upsert_vectors", side_effect=capture_vectors):
        graph = build_connected_workflow(
            settings=settings, metadata_schema={"version": 1, "fields": []}, parse=lambda state: document,
            postgres=object(), qdrant=object(), qdrant_collection="vectors",
            get_extraction_client=lambda: None, get_embedding_client=lambda: client,
            get_sparse_embedding_client=lambda: sparse_client,
            suggest_schema=lambda chunks: {}, write_graph=lambda *args: "graph",
            publish=lambda state: calls.append("published"), checkpointer=InMemorySaver(),
        )
        result = graph.invoke({"metadata_schema": {"version": 1, "fields": []}, "graph_schema": graph_schema},
                              {"configurable": {"thread_id": "connected"}})
    assert result["status"] == "published"
    assert calls[0][0] == "hello"
    assert calls[0][2] == 2
    assert calls[1] == "published"


def test_chart_only_document_routes_chart_rows_to_postgres_without_vector_or_graph():
    chart = ParsedDocument(
        "c", "d", "r", (),
        (StructuredTable(SourceLocation("chart-0", sheet="Results", cell_range="D2"),
                         (("Category", "Count"), ("North", 10)), "chart", "Bar chart"),),
    )
    stored = []
    settings = Settings.load(environ={})

    def no_narrative_service(*_args):
        raise AssertionError("Chart-only documents must skip narrative stores and model clients")

    description_updates = []
    with patch("app.workflow.connected_ingestion.store_tables",
               side_effect=lambda postgres, document, tables: stored.append((document, tables))), \
         patch("app.workflow.connected_ingestion.update_table_descriptions",
               side_effect=lambda postgres, descriptions, status: description_updates.append((descriptions, status))):
        graph = build_connected_workflow(
            settings=settings, metadata_schema=None, parse=lambda state: chart,
            postgres=object(), qdrant=None, qdrant_collection="",
            get_extraction_client=no_narrative_service, get_embedding_client=no_narrative_service,
            suggest_schema=no_narrative_service, write_graph=no_narrative_service,
            publish=lambda state: None, checkpointer=InMemorySaver(),
        )
        result = graph.invoke({"metadata_schema": None, "graph_schema": None},
                              {"configurable": {"thread_id": "chart-only"}})

    assert len(stored) == 1
    assert stored[0][0] is chart
    assert stored[0][1][0].origin == "chart"
    assert description_updates[0][1] == "failed"
    assert result["vector_result"] == {"status": "empty", "count": 0}
    assert result["graph_result"] == {"status": "empty", "count": 0}

