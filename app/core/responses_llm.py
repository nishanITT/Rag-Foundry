"""Expose a Responses API client through LlamaIndex's LLM contract."""

from typing import Any, Generator

from llama_index.core.llms import CompletionResponse, CustomLLM, LLMMetadata
from llama_index.core.llms.callbacks import llm_completion_callback
from pydantic import PrivateAttr


class ResponsesLLM(CustomLLM):
    """LlamaIndex adapter that sends completions only through `client.responses`."""

    model: str
    context_window: int = 128000
    num_output: int = 4096
    _client: Any = PrivateAttr()

    def __init__(self, *, client: Any, model: str, **kwargs: Any) -> None:
        super().__init__(model=model, **kwargs)
        self._client = client

    @property
    def metadata(self) -> LLMMetadata:
        return LLMMetadata(
            context_window=self.context_window,
            num_output=self.num_output,
            is_chat_model=False,
            model_name=self.model,
        )

    def _complete(self, prompt: str, formatted: bool = False, **kwargs: Any) -> CompletionResponse:
        response = self._client.responses.create(model=self.model, input=prompt)
        if getattr(response, "status", None) != "completed" or not getattr(response, "output_text", None):
            raise RuntimeError("Graph extraction returned an incomplete Responses API result")
        return CompletionResponse(text=response.output_text, raw=response)

    @llm_completion_callback()
    def complete(self, prompt: str, formatted: bool = False, **kwargs: Any) -> CompletionResponse:
        return self._complete(prompt, formatted=formatted, **kwargs)

    def _stream_complete(
        self,
        prompt: str,
        formatted: bool = False,
        **kwargs: Any,
    ) -> Generator[CompletionResponse, None, None]:
        result = self._complete(prompt, formatted=formatted, **kwargs)
        yield CompletionResponse(text=result.text, delta=result.text, raw=result.raw)

    @llm_completion_callback()
    def stream_complete(
        self,
        prompt: str,
        formatted: bool = False,
        **kwargs: Any,
    ) -> Generator[CompletionResponse, None, None]:
        yield from self._stream_complete(prompt, formatted=formatted, **kwargs)
