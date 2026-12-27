"""Connect ingestion stages to the LangGraph workflow."""

from typing import Any, Callable

from app.indexing.vector_store.embedding_client import embed_chunks
from app.indexing.json.chunk_metadata import validate_metadata_schema
from app.indexing.json.metadata_extractor import extract_metadata
from app.indexing.json.postgres_table_store import (
    store_tables, update_narrative_section_metadata, update_table_descriptions,
)
from app.indexing.json.table_description import describe_tables
from app.indexing.vector_store.qdrant_store import create_hnsw_collection, upsert_vectors
from app.workflow.ingestion_pipeline import build_workflow
from app.core.settings import Settings


def build_connected_workflow(
    *,
    settings: Settings,
    metadata_schema: dict[str, Any] | None,
    parse: Callable[..., Any],
    postgres: Any,
    qdrant: Any,
    qdrant_collection: str,
    get_extraction_client: Callable[[], Any],
    get_embedding_client: Callable[[], Any],
    suggest_schema: Callable[..., Any],
    write_graph: Callable[..., Any],
    publish: Callable[..., Any],
    checkpointer: Any,
    get_sparse_embedding_client: Callable[[], Any] | None = None,
    point_factory: Callable[..., Any] | None = None,
) -> Any:
    """Wire existing stages while keeping graph and publication services explicit."""
    if metadata_schema is not None:
        validate_metadata_schema(metadata_schema)
    filterable = ({field["name"] for field in metadata_schema["fields"]
                   if field["filterable"]} if metadata_schema is not None else set())

    def write_tables(document, tables):
        store_tables(postgres, document, tables)
        if tables:
            try:
                descriptions = describe_tables(get_extraction_client(), settings.extraction_model, tables)
            except Exception:
                failed = {table.table_id: "" for table in tables if table.rows}
                if failed:
                    update_table_descriptions(postgres, failed, "failed")
            else:
                update_table_descriptions(postgres, descriptions, "complete")
        return [table.table_id for table in tables]

    def extract(chunks, schema):
        if schema != metadata_schema:
            raise ValueError("Workflow metadata schema differs from its pinned configuration")
        if schema is None:
            raise ValueError("A user-defined metadata schema is required for narrative documents")
        if not schema["fields"]:
            return {chunk.chunk_id: [] for chunk in chunks}
        client = get_extraction_client()
        import time
        total = len(chunks)
        print(f"[ingestion] metadata extraction start: {total} chunks using {settings.extraction_model}", flush=True)
        results = {}
        for index, chunk in enumerate(chunks, start=1):
            t0 = time.monotonic()
            results[chunk.chunk_id] = extract_metadata(client, settings.extraction_model, schema, chunk.text)
            if index == 1 or index % 10 == 0 or index == total:
                print(
                    f"[ingestion] metadata {index}/{total} ({time.monotonic() - t0:.2f}s)",
                    flush=True,
                )
        return results

    def write_vectors(document, chunks, metadata):
        if filterable:
            update_narrative_section_metadata(postgres, document, chunks, metadata, filterable)
        embeddings = embed_chunks(get_embedding_client(), chunks, settings.embedding_model,
                                  settings.embedding_dimensions, settings.embedding_batch_size)
        sparse_client = get_sparse_embedding_client() if get_sparse_embedding_client else None
        if sparse_client is None:
            from app.indexing.vector_store.lexical_client import Bm25Encoder
            sparse_client = Bm25Encoder(settings.lexical_model)
        sparse = sparse_client.encode_documents([chunk.text for chunk in chunks])
        sparse_by_id = {chunk.chunk_id: vector for chunk, vector in zip(chunks, sparse, strict=True)}
        create_hnsw_collection(qdrant, qdrant_collection, settings.embedding_dimensions,
                               settings.qdrant_hnsw_m, settings.qdrant_hnsw_ef_construct)
        return upsert_vectors(qdrant, qdrant_collection, document, embeddings, metadata,
                              filterable, settings.embedding_dimensions, point_factory, sparse_by_id)

    return build_workflow(
        parse=parse, write_tables=write_tables, extract_metadata=extract,
        write_vectors=write_vectors, suggest_schema=suggest_schema, write_graph=write_graph,
        publish=publish, chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap,
        checkpointer=checkpointer,
    )

