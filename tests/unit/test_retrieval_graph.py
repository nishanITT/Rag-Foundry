from types import SimpleNamespace

from app.retrieval.graph_search import plan_graph_query, search_graph
from app.retrieval.scope import RequestScope, RevisionScope


class Session:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def run(self, query, **parameters):
        assert parameters["revision_scopes"] == [{
            "collection_id": "collection", "document_id": "document",
            "revision_id": "active-revision", "data_scope": "shared",
        }]
        assert "UNWIND $revision_scopes" in query
        assert "type(relation)" in query
        assert "[facts*1..2]" in query
        return SimpleNamespace(data=lambda: [{
            "collection_id": "collection", "document_id": "document",
            "revision_id": "active-revision", "data_scope": "shared",
            "chunk_id": "chunk-id", "evidence": "printer installed",
            "source_type": "Customer", "source_name": "Example",
            "relation_type": "USES", "target_type": "Printer", "target_name": "Model X",
        }])


class Driver:
    def session(self, **_kwargs):
        return Session()


class VectorStore:
    def retrieve(self, **kwargs):
        assert kwargs["ids"] == ["chunk-id"]
        return [SimpleNamespace(id="chunk-id", payload={
            "collection_id": "collection", "document_id": "document",
            "revision_id": "active-revision", "text": "The customer installed Model X.",
            "source": {"page_number": 8},
        })]


def test_graph_results_include_matched_fact_and_scoped_source_chunk():
    scope = RequestScope("user", "workspace", (RevisionScope("collection", "document", "active-revision"),))
    result = search_graph(Driver(), "neo4j", VectorStore(), "chunks", ("Example",), 2, scope, 3)
    assert len(result) == 1
    assert "(Customer) Example -[USES]-> (Printer) Model X" in result[0].content
    assert "The customer installed Model X." in result[0].content
    assert result[0].source["graph_nodes"] == [
        {"entity_type": "Customer", "name": "Example"},
        {"entity_type": "Printer", "name": "Model X"},
    ]
    assert result[0].source["graph_fact"]["relation"] == "USES"
    assert result[0].source["source_chunk"]["text"] == "The customer installed Model X."
    assert result[0].source["location"]["page_number"] == 8
    assert result[0].revision_id == "active-revision"


def test_graph_query_plan_extracts_synonyms_and_clamps_depth():
    class Responses:
        def create(self, **_kwargs):
            return SimpleNamespace(status="completed", output_text='{"entities":["CPP","Canon"],"depth":5}')
    terms, depth = plan_graph_query(SimpleNamespace(responses=Responses()), "model",
                                    "What does CPP use?", "Extract search entities.")
    assert terms == ("CPP", "Canon")
    assert depth == 3


def test_graph_query_plan_falls_back_to_original_query_and_one_hop():
    class Responses:
        def create(self, **_kwargs):
            raise RuntimeError("planner unavailable")

    terms, depth = plan_graph_query(SimpleNamespace(responses=Responses()), "model",
                                    "What does CPP use?", "Extract search entities.")
    assert terms == ("What does CPP use?",)
    assert depth == 1


def test_multiple_authorized_revisions_use_one_graph_query():
    from unittest.mock import MagicMock

    driver = MagicMock()
    run = driver.session.return_value.__enter__.return_value.run
    run.return_value.data.return_value = []
    scope = RequestScope("user", "workspace", (
        RevisionScope("workspace", "primary", "first", "shared"),
        RevisionScope("workspace", "secondary", "second", "confidential"),
    ), "confidential")
    assert search_graph(driver, "neo4j", VectorStore(), "chunks", ("Example",), 2, scope, 3) == []
    run.assert_called_once()
    assert run.call_args.kwargs["revision_scopes"] == [
        {"collection_id": "workspace", "document_id": "primary", "revision_id": "first", "data_scope": "shared"},
        {"collection_id": "workspace", "document_id": "secondary", "revision_id": "second", "data_scope": "confidential"},
    ]
