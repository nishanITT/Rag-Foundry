from contextlib import contextmanager
from types import SimpleNamespace

from app.retrieval.scope import RequestScope, RevisionScope
from app.retrieval.section_search import legacy_vector_revisions, section_literal_search


class FakeConnection:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.sql = ""
        self.params = None

    @contextmanager
    def cursor(self):
        yield self

    def execute(self, sql, params):
        self.sql = sql
        self.params = params

    def fetchall(self):
        return self.rows


def test_section_search_escapes_like_wildcards_and_applies_exact_active_scope_and_metadata():
    connection = FakeConnection([("section-1", "c", "d", "r", "A 100%_ready! system", {"page_number": 2})])
    scope = RequestScope("p", "w", (RevisionScope("c", "d", "r"),))

    results, scanned, complete, count = section_literal_search(
        connection, "100%_ready!", scope, 4, 20,
        {"kind": ["manual", "guide"], "region": "na"},
    )

    assert len(results) == 1
    assert results[0].evidence_id == "section-1"
    assert results[0].source["location"]["page_number"] == 2
    assert results[0].source["location"]["match_start"] == 2
    assert "d.document_id::text=s.document_id" in connection.sql
    assert "d.active_revision_id::text=s.revision_id" in connection.sql
    assert "s.collection_id=%s AND s.document_id=%s AND s.revision_id=%s" in connection.sql
    assert "ESCAPE '!'" in connection.sql
    assert "jsonb_array_elements" in connection.sql
    assert connection.sql.count("entry.value @> %s::jsonb") == 6
    assert connection.params == ["c", "d", "r", "shared", "%100!%!_ready!!%",
                                 '{"kind": "manual"}', '{"kind": ["manual"]}',
                                 '{"kind": "guide"}', '{"kind": ["guide"]}',
                                 '{"region": "na"}', '{"region": ["na"]}', 21]
    assert "s.data_scope=%s" in connection.sql
    assert (scanned, complete, count) == (1, True, 1)


def test_section_search_marks_scan_cap_as_partial():
    rows = [(f"s-{index}", "c", "d", "r", "needle", {}) for index in range(3)]
    results, scanned, complete, count = section_literal_search(
        FakeConnection(rows), "needle", RequestScope("p", "w", (RevisionScope("c", "d", "r"),)), 2, 2,
    )
    assert len(results) == 2
    assert (scanned, complete, count) == (2, False, 3)


def test_legacy_revision_query_only_returns_active_published_vector_revisions_without_sections():
    connection = FakeConnection([("c", "d", "r")])
    scope = RequestScope("p", "w", (RevisionScope("c", "d", "r"),))

    result = legacy_vector_revisions(connection, scope)

    assert result == (RevisionScope("c", "d", "r"),)
    assert "j.status='published'" in connection.sql
    assert "m.stage='vectors' AND m.output_count>0" in connection.sql
    assert "d.data_scope" in connection.sql
    assert "NOT EXISTS (SELECT 1 FROM ingestion_narrative_sections" in connection.sql
    assert "s.document_id=d.document_id::text" in connection.sql
    assert "s.revision_id=d.active_revision_id::text" in connection.sql
