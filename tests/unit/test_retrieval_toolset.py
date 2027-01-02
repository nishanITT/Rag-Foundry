from types import SimpleNamespace

from app.retrieval.evidence import Evidence
from app.retrieval.scope import RequestScope, RevisionScope
from app.retrieval import toolset


def make_evidence(index):
    return Evidence(str(index), "narrative", "c", "d", "r", {}, f"chunk {index}", 1.0)


def test_narrative_tool_fuses_a_bounded_candidate_set_then_reranks(monkeypatch):
    captured = {}
    candidates = [make_evidence(index) for index in range(8)]

    def hybrid_search(*_args, **kwargs):
        captured.update(kwargs)
        captured["fusion_limit"] = _args[5]
        return candidates[:_args[5]]

    class Reranker:
        def rerank(self, query, evidence, limit):
            captured["reranker"] = (query, evidence, limit)
            return evidence[:limit]

    monkeypatch.setattr(toolset, "hybrid_search", hybrid_search)
    embeddings = SimpleNamespace(embeddings=SimpleNamespace(create=lambda **_kwargs: SimpleNamespace(
        data=[SimpleNamespace(embedding=[0.1])]
    )))
    encoder = SimpleNamespace(encode_query=lambda _query: SimpleNamespace(indices=[1], values=[1.0]))
    names = {"search_narrative", "search_graph", "domain_lookup", "query_tables", "narrow_documents", "list_documents"}
    registry = toolset.build_tool_registry(
        postgres=object(), responses_client=object(), extraction_model="model",
        qdrant=object(), qdrant_collection="chunks", neo4j=object(), neo4j_database="neo4j",
        embedding_client=embeddings, embedding_model="embed", embedding_dimensions=1,
        lexical_encoder=encoder, graph_planning_prompt="graph", table_planning_prompt="table",
        tool_descriptions={name: f"Use {name}." for name in names},
        domain_configuration={"version": "domain-1", "terms": []},
        enabled=frozenset({"search_narrative"}), filterable_fields=frozenset(),
        maximum_results=4, candidate_limit=8, reranker_candidate_limit=3,
        reranker=Reranker(),
    )

    result = registry.invoke("search_narrative", {
        "query": "find this", "limit": 2, "metadata_filters": [], "document_scope": None,
    }, RequestScope("p", "w", ()))

    assert captured["fusion_limit"] == 8
    assert captured["candidate_limit"] == 8
    assert captured["reranker"] == ("find this", candidates[:3], 2)
    assert result == candidates[:2]


def test_graph_tool_combines_scoped_graph_and_qdrant_results(monkeypatch):
    graph_results = [make_evidence("g1"), make_evidence("g2")]
    vector_results = [make_evidence("q1"), make_evidence("g1"), make_evidence("q2")]
    captured = {}

    def search_graph(*args):
        captured["graph_limit"] = args[-1]
        captured["scope"] = args[-2]
        return graph_results

    def hybrid_search(*args, **kwargs):
        captured["qdrant_limit"] = args[5]
        captured["qdrant_scope"] = args[4]
        return vector_results

    monkeypatch.setattr(toolset, "plan_graph_query", lambda *_args: (("pilot",), 1))
    monkeypatch.setattr(toolset, "search_graph", search_graph)
    monkeypatch.setattr(toolset, "hybrid_search", hybrid_search)
    embeddings = SimpleNamespace(embeddings=SimpleNamespace(create=lambda **_kwargs: SimpleNamespace(
        data=[SimpleNamespace(embedding=[0.1])]
    )))
    encoder = SimpleNamespace(encode_query=lambda _query: SimpleNamespace(indices=[1], values=[1.0]))
    names = {"search_narrative", "search_graph", "domain_lookup", "query_tables", "narrow_documents", "list_documents"}
    registry = toolset.build_tool_registry(
        postgres=object(), responses_client=object(), extraction_model="model",
        qdrant=object(), qdrant_collection="chunks", neo4j=object(), neo4j_database="neo4j",
        embedding_client=embeddings, embedding_model="embed", embedding_dimensions=1,
        lexical_encoder=encoder, graph_planning_prompt="graph", table_planning_prompt="table",
        tool_descriptions={name: f"Use {name}." for name in names},
        domain_configuration={"version": "domain-1", "terms": []},
        enabled=frozenset({"search_graph"}), filterable_fields=frozenset(),
        maximum_results=30, candidate_limit=40, reranker_candidate_limit=40,
    )
    scope = RequestScope("p", "w", (RevisionScope("c", "d", "r"),))

    result = registry.invoke("search_graph", {
        "query": "pilot", "limit": 30, "document_scope": None,
    }, scope)

    assert captured == {"graph_limit": 40, "scope": scope, "qdrant_limit": 40, "qdrant_scope": scope}
    assert [item.evidence_id for item in result] == ["g1", "q1", "g2", "q2"]


def test_narrow_documents_exposes_literal_scan_coverage_and_revision_scope(monkeypatch):
    evidence = Evidence("chunk-1", "narrative", "c", "d", "r",
                        {"block_id": "block", "page_number": 2, "match_start": 15,
                         "match_end": 23}, "A target phrase appears here.", None)
    captured = {}

    def section_search(_postgres, _query, _scope, _limit, scan_limit, metadata_filter=None):
        captured.update({"scan_limit": scan_limit, "metadata_filter": metadata_filter})
        return [evidence], 4, True, 1

    monkeypatch.setattr(toolset, "section_literal_search", section_search)
    monkeypatch.setattr(toolset, "legacy_vector_revisions", lambda *_args: ())
    embeddings = SimpleNamespace(embeddings=SimpleNamespace(create=lambda **_kwargs: None))
    encoder = SimpleNamespace(encode_query=lambda _query: SimpleNamespace(indices=[1], values=[1.0]))
    names = {"search_narrative", "search_graph", "domain_lookup", "query_tables", "narrow_documents", "list_documents"}
    registry = toolset.build_tool_registry(
        postgres=object(), responses_client=object(), extraction_model="model",
        qdrant=object(), qdrant_collection="chunks", neo4j=object(), neo4j_database="neo4j",
        embedding_client=embeddings, embedding_model="embed", embedding_dimensions=1,
        lexical_encoder=encoder, graph_planning_prompt="graph", table_planning_prompt="table",
        tool_descriptions={name: f"Use {name}." for name in names},
        domain_configuration={"version": "domain-1", "terms": []},
        enabled=frozenset({"narrow_documents"}), filterable_fields=frozenset(),
        maximum_results=4, candidate_limit=8, document_narrow_scan_limit=50,
    )

    result = registry.invoke("narrow_documents", {
        "query": "target phrase", "limit": 2, "mode": "literal", "metadata_filters": [],
    }, RequestScope("p", "w", (RevisionScope("c", "d", "r"),)))

    assert captured == {"scan_limit": 50, "metadata_filter": {}}
    assert result["coverage"] == "complete"
    assert result["scanned_sections"] == 4
    assert result["scanned_chunks"] == 0
    assert result["results_truncated"] is False
    assert result["documents"][0]["scope"] == {
        "collection_id": "c", "document_id": "d", "revision_id": "r",
    }
    assert result["documents"][0]["matches"][0]["source"]["match_start"] == 15


def test_narrow_documents_uses_exact_legacy_revision_scope_and_reports_partial_fallback(monkeypatch):
    legacy = RevisionScope("c", "old-document", "old-revision")
    evidence = Evidence("old-chunk", "narrative", "c", "old-document", "old-revision", {},
                        "legacy phrase", None)
    captured = {}
    monkeypatch.setattr(toolset, "section_literal_search", lambda *_args, **_kwargs: ([], 1, True, 0))
    monkeypatch.setattr(toolset, "legacy_vector_revisions", lambda *_args: (legacy,))

    def literal_search(_client, _collection, _query, scope, _limit, scan_limit, metadata_filter=None):
        captured["scope"] = scope.revisions
        captured["scan_limit"] = scan_limit
        return [evidence], 1, True, 1

    monkeypatch.setattr(toolset, "literal_search", literal_search)
    names = {"search_narrative", "search_graph", "domain_lookup", "query_tables", "narrow_documents", "list_documents"}
    registry = toolset.build_tool_registry(
        postgres=object(), responses_client=object(), extraction_model="model",
        qdrant=object(), qdrant_collection="chunks", neo4j=object(), neo4j_database="neo4j",
        embedding_client=object(), embedding_model="embed", embedding_dimensions=1,
        lexical_encoder=object(), graph_planning_prompt="graph", table_planning_prompt="table",
        tool_descriptions={name: f"Use {name}." for name in names},
        domain_configuration={"version": "domain-1", "terms": []},
        enabled=frozenset({"narrow_documents"}), filterable_fields=frozenset(),
        maximum_results=4, candidate_limit=8, document_narrow_scan_limit=10,
    )

    result = registry.invoke("narrow_documents", {
        "query": "legacy phrase", "limit": 2, "mode": "literal", "metadata_filters": [],
    }, RequestScope("p", "w", (RevisionScope("c", "d", "r"),)))

    assert captured == {"scope": (legacy,), "scan_limit": 9}
    assert result["coverage"] == "partial"
    assert result["documents"][0]["scope"]["document_id"] == "old-document"


def test_list_documents_returns_authorized_revisions_and_tables():
    class FakeCursor:
        def __init__(self):
            self._call = 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, _query, _params):
            self._call += 1

        def fetchall(self):
            if self._call == 1:
                return [("w", "doc-1", "rev-1", "shared", "report.xlsx")]
            return [("w", "doc-1", "rev-1", "Summary", 12)]

    class FakePostgres:
        def cursor(self):
            return FakeCursor()

    names = {"search_narrative", "search_graph", "domain_lookup", "query_tables", "narrow_documents", "list_documents"}
    registry = toolset.build_tool_registry(
        postgres=FakePostgres(), responses_client=object(), extraction_model="model",
        qdrant=object(), qdrant_collection="chunks", neo4j=object(), neo4j_database="neo4j",
        embedding_client=object(), embedding_model="embed", embedding_dimensions=1,
        lexical_encoder=object(), graph_planning_prompt="graph", table_planning_prompt="table",
        tool_descriptions={name: f"Use {name}." for name in names},
        domain_configuration={"version": "domain-1", "terms": []},
        enabled=frozenset({"list_documents"}), filterable_fields=frozenset(),
        maximum_results=4, candidate_limit=8,
    )

    result = registry.invoke("list_documents", {}, RequestScope("p", "w", (RevisionScope("w", "doc-1", "rev-1"),)))

    assert result == {
        "count": 1,
        "documents": [
            {
                "collection_id": "w",
                "document_id": "doc-1",
                "revision_id": "rev-1",
                "data_scope": "shared",
                "filename": "report.xlsx",
                "tables": [{"title": "Summary", "row_count": 12}],
            }
        ],
    }
