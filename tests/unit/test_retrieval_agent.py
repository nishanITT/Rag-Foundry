from types import SimpleNamespace

from app.retrieval.registry import ToolDefinition, ToolRegistry
from app.retrieval.scope import RequestScope
from app.retrieval.evidence import Evidence
from app.workflow.retrieval_pipeline import build_retrieval_graph


class FakeResponses:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if len(self.calls) == 1:
            function = SimpleNamespace(type="function_call", name="lookup", arguments='{"value":"x"}', call_id="call-1")
            return SimpleNamespace(status="completed", id="response-1", output=[function], output_text="")
        return SimpleNamespace(status="completed", id="response-2", output=[],
                               output_text='{"answer":"grounded answer","citations":["chunk-1"],"status":"complete"}')


def test_single_agent_dispatches_only_through_registry_and_finishes_after_budgeted_tool():
    responses = FakeResponses()
    client = SimpleNamespace(responses=responses)
    registry = ToolRegistry((ToolDefinition("lookup", "Look up test data.",
                                            {"type": "object", "properties": {"value": {"type": "string"}},
                                             "required": ["value"], "additionalProperties": False},
                                            lambda scope, args: {"principal": scope.principal_id,
                                                                 "evidence_id": "chunk-1", "document_id": "doc-1",
                                                                 "source": {"page_number": 3}, **args}),),
                            frozenset({"lookup"}))
    graph = build_retrieval_graph(client, "model", registry, "Use the configured tool.", max_tool_calls=1)
    result = graph.invoke({"question": "lookup", "scope": RequestScope("user", "ws", ()),
                           "messages": [{"role": "user", "content": "lookup"}]})
    assert result["answer"] == "grounded answer"
    assert result["citations"] == ["chunk-1"]
    assert result["status"] == "complete"
    assert result["retrieved_evidence"] == [{"evidence_id": "chunk-1", "document_id": "doc-1",
                                             "collection_id": None, "revision_id": None,
                                             "source": {"page_number": 3}}]
    assert len(responses.calls) == 2
    assert responses.calls[1]["previous_response_id"] == "response-1"
    assert responses.calls[1]["tool_choice"] == "none"
    assert '"principal": "user"' in responses.calls[1]["input"][0]["output"]


def test_agent_rejects_a_citation_outside_retrieved_evidence():
    class InvalidCitationResponses(FakeResponses):
        def create(self, **kwargs):
            response = super().create(**kwargs)
            if len(self.calls) == 2:
                response.output_text = '{"answer":"unsupported","citations":["fake"],"status":"complete"}'
            return response

    client = SimpleNamespace(responses=InvalidCitationResponses())
    tool = ToolDefinition("lookup", "Look up test data.", {"type": "object", "properties": {
        "value": {"type": "string"}}, "required": ["value"], "additionalProperties": False},
        lambda _scope, _args: {"evidence_id": "chunk-1"})
    graph = build_retrieval_graph(client, "model", ToolRegistry((tool,), frozenset({"lookup"})),
                                  "Use the configured tool.", max_tool_calls=1)
    result = graph.invoke({"scope": RequestScope("user", "ws", ()),
                           "messages": [{"role": "user", "content": "lookup"}]})
    assert result["status"] == "insufficient"
    assert result["citations"] == []


def test_graph_tool_output_gives_nodes_relationship_and_source_chunk_to_model():
    class GraphResponses(FakeResponses):
        def create(self, **kwargs):
            if not self.calls:
                self.calls.append(kwargs)
                function = SimpleNamespace(type="function_call", name="search_graph", arguments="{}",
                                           call_id="call-graph")
                return SimpleNamespace(status="completed", id="response-1", output=[function], output_text="")
            return super().create(**kwargs)

    responses = GraphResponses()
    evidence = Evidence(
        evidence_id="chunk-1", kind="graph", collection_id="c", document_id="d", revision_id="r",
        source={"graph_nodes": [{"entity_type": "Product", "name": "CPP"}],
                "graph_fact": {"relation": "USES"},
                "source_chunk": {"chunk_id": "chunk-1", "text": "CPP uses printer Model X."}},
        content="Graph fact: CPP USES Model X. Supporting source chunk: CPP uses printer Model X.",
    )
    tool = ToolDefinition("search_graph", "Search the graph and source chunks.", {
        "type": "object", "properties": {}, "required": [], "additionalProperties": False,
    }, lambda _scope, _args: [evidence])
    graph = build_retrieval_graph(SimpleNamespace(responses=responses), "model",
                                  ToolRegistry((tool,), frozenset({"search_graph"})),
                                  "Use graph and chunk evidence.", max_tool_calls=1)

    result = graph.invoke({"scope": RequestScope("user", "ws", ()),
                           "messages": [{"role": "user", "content": "What does CPP use?"}]})

    tool_output = responses.calls[1]["input"][0]["output"]
    assert '"graph_nodes"' in tool_output
    assert '"graph_fact"' in tool_output
    assert '"source_chunk"' in tool_output
    assert "CPP uses printer Model X." in tool_output
    assert result["citations"] == ["chunk-1"]


def test_agent_returns_safe_tool_failure_to_model():
    class FailureResponses(FakeResponses):
        def create(self, **kwargs):
            response = super().create(**kwargs)
            if len(self.calls) == 2:
                response.output_text = '{"answer":"The source is unavailable.","citations":[],"status":"unavailable"}'
            return response

    responses = FailureResponses()
    tool = ToolDefinition("lookup", "Look up test data.", {"type": "object", "properties": {
        "value": {"type": "string"}}, "required": ["value"], "additionalProperties": False},
        lambda _scope, _args: (_ for _ in ()).throw(RuntimeError("secret connection detail")))
    graph = build_retrieval_graph(SimpleNamespace(responses=responses), "model",
                                  ToolRegistry((tool,), frozenset({"lookup"})),
                                  "Use the configured tool.", max_tool_calls=1)
    result = graph.invoke({"scope": RequestScope("user", "ws", ()),
                           "messages": [{"role": "user", "content": "lookup"}]})
    assert result["status"] == "unavailable"
    assert "source is unavailable" in responses.calls[1]["input"][0]["output"]
    assert "secret connection detail" not in responses.calls[1]["input"][0]["output"]


def test_evidence_records_inherit_parent_scope_and_skip_nested_source():
    from app.workflow.retrieval_pipeline import _evidence_records

    narrow_output = {
        "documents": [
            {
                "scope": {"collection_id": "ws", "document_id": "doc-1", "revision_id": "rev-1"},
                "matches": [
                    {
                        "evidence_id": "sec-1",
                        "section_id": "sec-1",
                        "source": {"section_id": "sec-1", "location": {"page_number": 2}},
                        "excerpt": "example",
                    }
                ],
            }
        ]
    }
    records = _evidence_records(narrow_output)
    assert records == [
        {
            "evidence_id": "sec-1",
            "document_id": "doc-1",
            "collection_id": "ws",
            "revision_id": "rev-1",
            "source": {"section_id": "sec-1", "location": {"page_number": 2}},
        }
    ]


def test_structured_answer_with_tools_still_available_skips_formatting_call():
    responses = FakeResponses()
    tool = ToolDefinition("lookup", "Look up evidence.", {
        "type": "object", "properties": {"value": {"type": "string"}},
        "required": ["value"], "additionalProperties": False,
    }, lambda _scope, _args: {"evidence_id": "chunk-1"})
    graph = build_retrieval_graph(
        SimpleNamespace(responses=responses), "model",
        ToolRegistry((tool,), frozenset({"lookup"})), "Answer from evidence.",
    )
    result = graph.invoke({"scope": RequestScope("user", "ws", ()),
                           "messages": [{"role": "user", "content": "lookup"}]})
    assert result["status"] == "complete"
    assert result["citations"] == ["chunk-1"]
    assert len(responses.calls) == 2
    assert responses.calls[1]["tools"]
    assert "Call tools as needed" in responses.calls[0]["instructions"]
    assert '"citations" (array of exact evidence IDs)' in responses.calls[0]["instructions"]
