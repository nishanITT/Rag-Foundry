from types import SimpleNamespace

from app.core.gemini_responses import GeminiResponsesClient


class FakeCompletions:
    def __init__(self, messages):
        self.messages = messages
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        message = self.messages.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def test_gemini_adapter_maps_structured_output_and_tool_followup():
    function_call = SimpleNamespace(id="call-1", function=SimpleNamespace(
        name="search", arguments='{"query":"x"}'), extra_content={
            "google": {"thought_signature": "opaque-signature"}})
    completions = FakeCompletions([
        SimpleNamespace(content=None, tool_calls=[function_call]),
        SimpleNamespace(content='{"answer":"ok"}', tool_calls=[]),
    ])
    client = GeminiResponsesClient(SimpleNamespace(chat=SimpleNamespace(
        completions=completions)))
    first = client.responses.create(
        model="gemini-2.5-flash", instructions="system", input="question",
        tools=[{"type": "function", "name": "search", "parameters": {"type": "object"}}],
    )
    assert first.output[0].type == "function_call"
    assert completions.calls[0]["messages"] == [
        {"role": "system", "content": "system"}, {"role": "user", "content": "question"},
    ]
    second = client.responses.create(
        model="gemini-2.5-flash", input=[{"type": "function_call_output", "call_id": "call-1", "output": "{}"}],
        previous_response_id=first.id,
    )
    assert second.output_text == '{"answer":"ok"}'
    assert completions.calls[1]["messages"][-2]["tool_calls"][0]["extra_content"] == {
        "google": {"thought_signature": "opaque-signature"},
    }
    assert completions.calls[1]["messages"][-1] == {
        "role": "tool", "tool_call_id": "call-1", "content": "{}",
    }


def test_gemini_adapter_maps_json_schema_response_format():
    completions = FakeCompletions([SimpleNamespace(content="{}", tool_calls=[])])
    client = GeminiResponsesClient(SimpleNamespace(chat=SimpleNamespace(
        completions=completions)))
    client.responses.create(model="gemini-2.5-flash", input="prompt", text={
        "format": {"type": "json_schema", "name": "answer", "strict": True,
                   "schema": {"type": "object"}},
    })
    assert completions.calls[0]["response_format"] == {
        "type": "json_schema", "json_schema": {
            "name": "answer", "strict": True, "schema": {"type": "object"},
        },
    }


def test_local_chat_server_gets_tools_without_schema_and_schema_on_final_turn():
    function_call = SimpleNamespace(id="call-local", function=SimpleNamespace(
        name="search", arguments='{"query":"x"}'))
    completions = FakeCompletions([
        SimpleNamespace(content=None, tool_calls=[function_call]),
        SimpleNamespace(content='{"answer":"ok"}', tool_calls=[]),
    ])
    client = GeminiResponsesClient(SimpleNamespace(chat=SimpleNamespace(
        completions=completions)), allow_response_format_with_tools=False)
    schema = {"format": {"type": "json_schema", "name": "answer", "strict": True,
                         "schema": {"type": "object"}}}

    first = client.responses.create(
        model="local", input="question", tools=[{
            "type": "function", "name": "search", "parameters": {"type": "object"},
        }], text=schema,
    )
    client.responses.create(
        model="local", input=[{
            "type": "function_call_output", "call_id": "call-local", "output": "{}",
        }], previous_response_id=first.id, text=schema,
    )

    assert "tools" in completions.calls[0]
    assert "response_format" not in completions.calls[0]
    assert "tools" not in completions.calls[1]
    assert completions.calls[1]["response_format"]["type"] == "json_schema"


def test_gemini_adapter_cleans_up_consumed_history():
    function_call = SimpleNamespace(id="call-1", function=SimpleNamespace(
        name="search", arguments='{"query":"x"}'))
    completions = FakeCompletions([
        SimpleNamespace(content=None, tool_calls=[function_call]),
        SimpleNamespace(content='{"answer":"ok"}', tool_calls=[]),
    ])
    client = GeminiResponsesClient(SimpleNamespace(chat=SimpleNamespace(
        completions=completions)))
    first = client.responses.create(
        model="gemini-2.5-flash", instructions="system", input="question",
        tools=[{"type": "function", "name": "search", "parameters": {"type": "object"}}],
    )
    assert first.id in client._history
    client.responses.create(
        model="gemini-2.5-flash",
        input=[{"type": "function_call_output", "call_id": "call-1", "output": "{}"}],
        previous_response_id=first.id,
    )
    assert first.id not in client._history


def test_gemini_adapter_retries_rate_limit_errors(monkeypatch):
    import app.core.gemini_responses as mod

    sleeps = []
    monkeypatch.setattr(mod.time, "sleep", sleeps.append)

    class RateLimitError(Exception):
        status_code = 429

    class FlakyCompletions:
        def __init__(self):
            self.attempts = 0

        def create(self, **_kwargs):
            self.attempts += 1
            if self.attempts == 1:
                raise RateLimitError("quota")
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok", tool_calls=[]))])

    completions = FlakyCompletions()
    client = GeminiResponsesClient(SimpleNamespace(chat=SimpleNamespace(completions=completions)))
    result = client.responses.create(model="gemini-2.5-flash", input="prompt")
    assert result.output_text == "ok"
    assert completions.attempts == 2
    assert len(sleeps) == 1


def test_gemini_adapter_retries_transient_server_and_connection_errors(monkeypatch):
    import app.core.gemini_responses as mod

    sleeps = []
    monkeypatch.setattr(mod.time, "sleep", sleeps.append)

    class InternalServerError(Exception):
        status_code = 503

    class APIConnectionError(Exception):
        pass

    class FlakyCompletions:
        def __init__(self):
            self.attempts = 0

        def create(self, **_kwargs):
            self.attempts += 1
            if self.attempts == 1:
                raise InternalServerError("transient 503")
            if self.attempts == 2:
                raise APIConnectionError("connection reset")
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="recovered", tool_calls=[]))])

    completions = FlakyCompletions()
    client = GeminiResponsesClient(SimpleNamespace(chat=SimpleNamespace(completions=completions)))
    result = client.responses.create(model="gemini-2.5-flash", input="prompt")
    assert result.output_text == "recovered"
    assert completions.attempts == 3
    assert len(sleeps) == 2
