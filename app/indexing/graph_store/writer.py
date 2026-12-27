"""Connect schema constrained LlamaIndex extraction to revision scoped Neo4j writes."""

from typing import Any, Callable

from app.core.responses_llm import ResponsesLLM
from app.indexing.graph_store.llamaindex_extractor import build_extractor, extract_facts
from app.indexing.graph_store.neo4j_store import write_facts
from app.indexing.graph_store.schema import validate_graph_schema


def build_graph_writer(
    *,
    responses_client: Any,
    model: str,
    neo4j_driver: Any,
    neo4j_database: str,
    extractor_factory: Callable[..., Any] | None = None,
    prompt_factory: Callable[..., Any] | None = None,
) -> Callable[..., list[str]]:
    """Return a workflow graph-stage callback using the configured Responses client."""
    if not model or not neo4j_database:
        raise ValueError("Graph extraction model and Neo4j database are required")

    def write_graph(document, chunks, metadata, schema_data):
        schema = validate_graph_schema(schema_data)
        llm = ResponsesLLM(client=responses_client, model=model)
        extractor = build_extractor(schema_data, llm, extractor_factory, prompt_factory)
        facts = extract_facts(extractor, schema_data, chunks)
        source_chunks = {chunk.chunk_id: chunk.text for chunk in chunks}
        return write_facts(neo4j_driver, neo4j_database, document, schema, facts, source_chunks)

    return write_graph
