from contextlib import contextmanager
from types import SimpleNamespace

from app.core.settings import Settings
from app.retrieval.scope import RequestScope, RevisionScope
from app.services import retrieval_runtime


def test_runtime_pins_host_scope_and_published_configuration(monkeypatch):
    captured = {}
    connection = object()

    @contextmanager
    def connection_factory():
        yield connection

    class Encoder:
        def __init__(self, model):
            captured["lexical_model"] = model

    class Graph:
        def invoke(self, state):
            captured["state"] = state
            return {"answer": "done", "status": "complete", "citations": []}

    def build_registry(**kwargs):
        captured["registry"] = kwargs
        return object()

    def build_graph(*args):
        captured["graph_args"] = args
        return Graph()

    monkeypatch.setattr("app.indexing.vector_store.lexical_client.Bm25Encoder", Encoder)
    monkeypatch.setattr(retrieval_runtime, "build_tool_registry", build_registry)
    monkeypatch.setattr(retrieval_runtime, "build_retrieval_graph", build_graph)
    settings = Settings.load(environ={"EXTRACTION_MODEL": "configured-model"})
    runtime = retrieval_runtime.RetrievalRuntime(
        settings=settings,
        postgres_connection_factory=connection_factory,
        qdrant=object(),
        qdrant_collection="chunks-v2",
        neo4j=object(),
        neo4j_database="knowledge",
        extraction_client_factory=lambda _settings: "responses-client",
        embedding_client_factory=lambda _settings: "embedding-client",
    )
    scope = RequestScope("principal", "workspace", (
        RevisionScope("collection", "document", "active-revision"),
    ))
    config = retrieval_runtime.PublishedRetrievalConfig(
        version="published-7",
        system_prompt="Answer with evidence.",
        graph_planning_prompt="Plan graph search.",
        table_planning_prompt="Plan one table query.",
        tool_descriptions={"search_graph": "Search the graph."},
        domain_configuration={"version": "domain-3", "terms": []},
        enabled_tools=frozenset({"search_graph"}),
        filterable_fields=frozenset({"category"}),
    )

    result = runtime.answer(question="Find the relationship.", scope=scope, configuration=config)

    assert result["answer"] == "done"
    assert captured["registry"]["postgres"] is connection
    assert captured["registry"]["enabled"] == frozenset({"search_graph"})
    assert captured["registry"]["graph_planning_prompt"] == config.graph_planning_prompt
    assert captured["state"]["scope"] is scope
    assert captured["state"]["messages"] == [{"role": "user", "content": "Find the relationship."}]
