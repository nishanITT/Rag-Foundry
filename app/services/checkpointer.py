"""PostgreSQL checkpointer setup for durable, safe graph state."""

from contextlib import contextmanager
from typing import Iterator

from app.indexing.chunking.chunker import NarrativeChunk
from app.indexing.json.table_normalizer import NormalizedTable, TableColumn
from app.models.contracts import DocumentDiagnostic, NarrativeBlock, ParsedDocument, SourceLocation, StructuredTable


@contextmanager
def postgres_checkpointer(dsn: str) -> Iterator[object]:
    """Open and initialize a PostgresSaver with an explicit state type allowlist."""
    if not dsn:
        raise ValueError("POSTGRES_DSN is required for durable LangGraph execution")
    from langgraph.checkpoint.postgres import PostgresSaver
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    allowed_state_types = (
        NarrativeBlock,
        NarrativeChunk,
        DocumentDiagnostic,
        NormalizedTable,
        ParsedDocument,
        SourceLocation,
        StructuredTable,
        TableColumn,
    )
    import psycopg
    from psycopg.rows import dict_row

    connection = psycopg.connect(dsn, autocommit=True, prepare_threshold=0, row_factory=dict_row)
    try:
        checkpointer = PostgresSaver(
            connection,
            serde=JsonPlusSerializer(allowed_msgpack_modules=allowed_state_types),
        )
        checkpointer.setup()
        yield checkpointer
    finally:
        connection.close()
