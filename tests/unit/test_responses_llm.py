from types import SimpleNamespace

from app.core.responses_llm import ResponsesLLM


class FakeResponses:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(status="completed", output_text="extracted graph text")


class FakeClient:
    def __init__(self):
        self.responses = FakeResponses()


def test_llamaindex_completion_uses_responses_endpoint():
    client = FakeClient()
    llm = ResponsesLLM(client=client, model="groq-model")

    result = llm.complete("Extract the allowed relations")

    assert result.text == "extracted graph text"
    assert client.responses.calls == [{"model": "groq-model", "input": "Extract the allowed relations"}]
    assert llm.metadata.model_name == "groq-model"


def test_incomplete_responses_result_fails_closed():
    client = FakeClient()
    client.responses.create = lambda **kwargs: SimpleNamespace(status="incomplete", output_text="partial")
    llm = ResponsesLLM(client=client, model="groq-model")

    try:
        llm.complete("Extract")
    except RuntimeError as error:
        assert "incomplete Responses API" in str(error)
    else:
        raise AssertionError("Incomplete provider output must not be accepted")
