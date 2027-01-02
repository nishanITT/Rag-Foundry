from types import SimpleNamespace

from app.retrieval.qdrant_search import literal_search
from app.retrieval.scope import RequestScope, RevisionScope


def point(identifier, revision, text, metadata=None, start=0):
    return SimpleNamespace(id=identifier, payload={
        "chunk_id": identifier,
        "collection_id": "collection",
        "document_id": "document",
        "revision_id": revision,
        "text": text,
        "start": start,
        "source": {"block_id": "block", "page_number": 3},
        "metadata": metadata or {},
    })


class ScrollClient:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []

    def scroll(self, **kwargs):
        self.calls.append(kwargs)
        return self.pages.pop(0)


def test_literal_search_matches_case_insensitively_and_preserves_source_offset():
    scope = RequestScope("principal", "workspace", (
        RevisionScope("collection", "document", "active"),
    ))
    client = ScrollClient([([point("chunk", "active", "prefix Canon Printer suffix", {"kind": "guide"}, 20)], None)])

    results, scanned, complete, match_count = literal_search(
        client, "chunks", "canon printer", scope, 5, 20, {"kind": "guide"},
    )

    assert scanned == 1
    assert complete is True
    assert match_count == 1
    assert results[0].evidence_id == "chunk"
    assert results[0].source["match_start"] == 27
    assert results[0].source["match_end"] == 40
    assert client.calls[0]["limit"] == 20


def test_literal_search_maps_unicode_casefold_match_back_to_original_offsets():
    scope = RequestScope("principal", "workspace", (
        RevisionScope("collection", "document", "active"),
    ))
    client = ScrollClient([([point("chunk", "active", "Die Straße bleibt." , start=8)], None)])

    results, _scanned, _complete, match_count = literal_search(
        client, "chunks", "STRASSE", scope, 5, 20,
    )

    assert match_count == 1
    assert results[0].source["match_start"] == 12
    assert results[0].source["match_end"] == 18


def test_literal_search_postchecks_scope_metadata_and_reports_scan_truncation():
    scope = RequestScope("principal", "workspace", (
        RevisionScope("collection", "document", "active"),
    ))
    client = ScrollClient([
        ([point("active", "active", "target phrase", {"kind": "guide"}),
          point("stale", "old", "target phrase", {"kind": "guide"})], "next"),
    ])

    results, scanned, complete, match_count = literal_search(
        client, "chunks", "target phrase", scope, 5, 2, {"kind": "guide"},
    )

    assert [item.evidence_id for item in results] == ["active"]
    assert scanned == 2
    assert complete is False
    assert match_count == 1


def test_literal_search_returns_complete_empty_result_for_empty_scope():
    client = ScrollClient([])
    results, scanned, complete, match_count = literal_search(
        client, "chunks", "phrase", RequestScope("principal", "workspace", ()), 5, 20,
    )
    assert (results, scanned, complete, match_count) == ([], 0, True, 0)
    assert client.calls == []
