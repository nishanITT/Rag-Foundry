from unittest.mock import MagicMock, patch

import pytest

from app.services.checkpointer import postgres_checkpointer
from app.indexing.chunking.chunker import NarrativeChunk
from app.indexing.json.table_normalizer import NormalizedTable, TableColumn
from app.models.contracts import DocumentDiagnostic, NarrativeBlock, ParsedDocument, SourceLocation, StructuredTable
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer


def test_checkpoint_serializer_round_trips_workflow_types():
    serializer = JsonPlusSerializer(
        allowed_msgpack_modules=(
            NarrativeBlock,
            NarrativeChunk,
            DocumentDiagnostic,
            NormalizedTable,
            ParsedDocument,
            SourceLocation,
            StructuredTable,
            TableColumn,
        )
    )
    value = ParsedDocument(
        "collection",
        "document",
        "revision",
        (NarrativeBlock("policy text", SourceLocation("block-1", page_number=1)),),
        (),
    )
    type_tag, payload = serializer.dumps_typed(value)
    restored = serializer.loads_typed((type_tag, payload))
    assert restored.collection_id == value.collection_id
    assert restored.narrative[0].text == value.narrative[0].text
    assert restored.narrative[0].location == value.narrative[0].location


def test_postgres_checkpointer_constructs_saver_with_allowlisted_serializer():
    connection = MagicMock()
    checkpointer = MagicMock()
    with patch("psycopg.connect", return_value=connection) as connect, \
            patch("langgraph.checkpoint.postgres.PostgresSaver", return_value=checkpointer):
        with postgres_checkpointer("postgresql://test") as actual:
            assert actual is checkpointer
        connect.assert_called_once()
        assert connect.call_args.args == ("postgresql://test",)
        assert connect.call_args.kwargs["autocommit"] is True
        checkpointer.setup.assert_called_once()
        connection.close.assert_called_once()
