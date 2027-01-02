from types import SimpleNamespace

import pytest

from app.retrieval.scope import RevisionScope
from app.services.section_backfill import _section_rows


def point(identifier, text, start, end, metadata=None):
    return SimpleNamespace(id=identifier, payload={
        "collection_id": "c", "document_id": "d", "revision_id": "r", "chunk_id": identifier,
        "text": text, "start": start, "end": end,
        "source": {"block_id": "block-1", "page_number": 3}, "metadata": metadata or {},
    })


def test_section_backfill_reconstructs_overlapping_chunks_and_preserves_chunk_metadata_groups():
    rows = _section_rows(
        [point("first", "abcde", 0, 5, {"kind": "manual"}),
         point("second", "defgh", 3, 8, {"region": "na"})],
        RevisionScope("c", "d", "r"), ("first", "second"),
    )

    assert len(rows) == 1
    assert rows[0][5] == "abcdefgh"
    assert rows[0][7] == '{"chunks": [{"kind": "manual"}, {"region": "na"}]}'


def test_section_backfill_rejects_gaps_and_inconsistent_overlap():
    with pytest.raises(ValueError, match="complete narrative section"):
        _section_rows([point("first", "abc", 0, 3), point("second", "fgh", 5, 8)],
                      RevisionScope("c", "d", "r"), ("first", "second"))
    with pytest.raises(ValueError, match="disagree about source text"):
        _section_rows([point("first", "abcd", 0, 4), point("second", "ZZef", 2, 6)],
                      RevisionScope("c", "d", "r"), ("first", "second"))
