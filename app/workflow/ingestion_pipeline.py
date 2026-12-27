"""LangGraph orchestration for a single document revision."""

from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.models.contracts import ParsedDocument
from app.indexing.chunking.chunker import chunk_document
from app.indexing.graph_store.schema import validate_graph_schema
from app.indexing.json.chunk_metadata import validate_metadata_schema
from app.indexing.json.table_normalizer import normalize_table


class IngestionState(TypedDict, total=False):
    collection_id: str
    data_scope: str
    document_id: str
    revision_id: str
    source_path: str
    original_filename: str
    settings_snapshot: dict[str, Any]
    document: ParsedDocument
    metadata_schema: dict[str, Any]
    graph_schema: dict[str, Any] | None
    proposal: dict[str, Any]
    chunks: list[Any]
    normalized_tables: list[Any]
    metadata: dict[str, Any]
    table_result: Any
    vector_result: Any
    graph_result: Any
    status: str


def build_workflow(
    *,
    parse: Callable[[IngestionState], ParsedDocument],
    write_tables: Callable[[ParsedDocument, list[Any]], Any],
    extract_metadata: Callable[[list[Any], dict[str, Any]], dict[str, Any]],
    write_vectors: Callable[[ParsedDocument, list[Any], dict[str, Any]], Any],
    suggest_schema: Callable[[list[Any]], dict[str, Any]],
    write_graph: Callable[[ParsedDocument, list[Any], dict[str, Any], dict[str, Any]], Any],
    publish: Callable[[IngestionState], Any],
    chunk_size: int = 512,
    chunk_overlap: int = 0,
    checkpointer: Any = None,
) -> Any:
    """Compile the workflow with service adapters supplied by the worker."""
    def parse_document(state: IngestionState) -> dict[str, Any]:
        return {"document": parse(state)}

    def prepare(state: IngestionState) -> dict[str, Any]:
        document = state["document"]
        chunks = chunk_document(document, chunk_size, chunk_overlap, merge_blocks=True)
        metadata_schema = state.get("metadata_schema")
        if chunks:
            if metadata_schema is not None:
                validate_metadata_schema(metadata_schema)
            if state.get("graph_schema") is not None:
                validate_graph_schema(state["graph_schema"])
        return {
            "normalized_tables": [normalize_table(document, table) for table in document.tables],
            "chunks": chunks,
            "metadata_schema": metadata_schema,
        }

    def tables(state: IngestionState) -> dict[str, Any]:
        return {"table_result": write_tables(state["document"], state["normalized_tables"])}

    def has_narrative(state: IngestionState) -> str:
        return "metadata" if state["chunks"] else "empty"

    def empty_outcomes(state: IngestionState) -> dict[str, Any]:
        return {
            "metadata": {},
            "vector_result": {"status": "empty", "count": 0},
            "graph_result": {"status": "empty", "count": 0},
        }

    def metadata(state: IngestionState) -> dict[str, Any]:
        if state.get("metadata_schema") is None:
            raise ValueError("A user-defined metadata schema is required for narrative documents")
        return {"metadata": extract_metadata(state["chunks"], state["metadata_schema"])}

    def vectors(state: IngestionState) -> dict[str, Any]:
        return {"vector_result": write_vectors(state["document"], state["chunks"], state["metadata"])}

    def schema_route(state: IngestionState) -> str:
        if state.get("graph_schema") is None:
            return "suggest"
        validate_graph_schema(state["graph_schema"])
        return "graph"

    def suggest(state: IngestionState) -> dict[str, Any]:
        return {"proposal": suggest_schema(state["chunks"])}

    def review(state: IngestionState) -> dict[str, Any]:
        decision = interrupt({"proposal": state["proposal"]})
        if not isinstance(decision, dict) or decision.get("approved") is not True:
            return {"status": "rejected"}
        schema = decision.get("schema")
        validate_graph_schema(schema)
        return {"graph_schema": schema}

    def after_review(state: IngestionState) -> str:
        return "end" if state.get("status") == "rejected" else "graph"

    def graph(state: IngestionState) -> dict[str, Any]:
        return {"graph_result": write_graph(state["document"], state["chunks"], state["metadata"], state["graph_schema"])}

    def finalize(state: IngestionState) -> dict[str, Any]:
        publish(state)
        return {"status": "published"}

    workflow = StateGraph(IngestionState)
    for name, node in (("parse", parse_document), ("prepare", prepare), ("tables", tables),
                       ("empty", empty_outcomes), ("metadata", metadata), ("vectors", vectors), ("suggest", suggest),
                       ("review", review), ("graph", graph), ("publish", finalize)):
        workflow.add_node(name, node)
    workflow.add_edge(START, "parse")
    workflow.add_edge("parse", "prepare")
    workflow.add_edge("prepare", "tables")
    workflow.add_conditional_edges("tables", has_narrative, {"metadata": "metadata", "empty": "empty"})
    workflow.add_edge("empty", "publish")
    workflow.add_edge("metadata", "vectors")
    workflow.add_conditional_edges("vectors", schema_route, {"suggest": "suggest", "graph": "graph"})
    workflow.add_edge("suggest", "review")
    workflow.add_conditional_edges("review", after_review, {"end": END, "graph": "graph"})
    workflow.add_edge("graph", "publish")
    workflow.add_edge("publish", END)
    return workflow.compile(checkpointer=checkpointer)

