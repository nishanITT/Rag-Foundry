"""Use the Responses API for Graphiti's schema-discovery extraction calls."""

import asyncio
import json
from typing import Any

from graphiti_core.llm_client import LLMClient
from graphiti_core.llm_client.config import LLMConfig


class ResponsesGraphitiClient(LLMClient):
    """Implement Graphiti's model interface without its Chat Completions client."""

    def __init__(self, client: Any, model: str):
        if not model:
            raise ValueError("Graphiti requires a configured extraction model")
        super().__init__(LLMConfig(api_key="injected-responses-client", model=model, small_model=model))
        self._responses = client.responses
        self._model = model

    async def _generate_response(
        self,
        messages: list[Any],
        response_model: type[Any] | None = None,
        max_tokens: int | None = None,
        model_size: Any = None,
        *,
        model: str | None = None,
    ) -> tuple[dict[str, Any], int, int]:
        """Call Responses with the schema Graphiti requested and return parsed JSON."""
        input_messages = [
            {"role": _role(message.role), "content": message.content}
            for message in messages
        ]
        options: dict[str, Any] = {
            "model": model or self._model,
            "input": input_messages,
        }
        if max_tokens is not None:
            options["max_output_tokens"] = max_tokens
        if response_model is None:
            options["text"] = {"format": {"type": "json_object"}}
        else:
            options["text"] = {"format": {
                "type": "json_schema",
                "name": _schema_name(response_model.__name__),
                "strict": True,
                "schema": _strict_schema(response_model.model_json_schema()),
            }}
        response = await asyncio.to_thread(self._responses.create, **options)
        if getattr(response, "status", None) != "completed" or not getattr(response, "output_text", None):
            raise RuntimeError("Graphiti Responses API call did not complete")
        try:
            result = json.loads(response.output_text)
        except (ValueError, TypeError) as error:
            raise RuntimeError("Graphiti Responses API call returned invalid JSON") from error
        usage = getattr(response, "usage", None)
        return result, _token_count(usage, "input_tokens"), _token_count(usage, "output_tokens")

    async def generate_response(
        self,
        messages: list[Any],
        response_model: type[Any] | None = None,
        max_tokens: int | None = None,
        model_size: Any = None,
        group_id: str | None = None,
        prompt_name: str | None = None,
        *,
        model: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        result, _, _ = await self._generate_response(
            messages, response_model, max_tokens, model_size, model=model
        )
        return result


def _role(value: Any) -> str:
    role = getattr(value, "value", value)
    if role not in {"system", "developer", "user", "assistant"}:
        raise ValueError("Graphiti supplied an unsupported message role")
    return role


def _schema_name(value: str) -> str:
    name = "".join(char.lower() if char.isascii() and char.isalnum() else "_" for char in value)
    return name.strip("_") or "graphiti_response"


def _strict_schema(node: Any) -> Any:
    """Ensure strict JSON schema mode accepts Pydantic-generated object schemas."""
    if isinstance(node, list):
        return [_strict_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    result = {key: _strict_schema(value) for key, value in node.items()}
    if result.get("type") == "object" and "properties" in result:
        result["additionalProperties"] = False
        result["required"] = list(result["properties"])
    return result


def _token_count(usage: Any, field: str) -> int:
    if usage is None:
        return 0
    if isinstance(usage, dict):
        value = usage.get(field, 0)
    else:
        value = getattr(usage, field, 0)
    return value if type(value) is int and value >= 0 else 0
