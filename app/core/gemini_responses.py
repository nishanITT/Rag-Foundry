"""Adapt an OpenAI-compatible Chat Completions API to the app contract."""

import json
import time
import uuid
from types import SimpleNamespace
from typing import Any


_RATE_LIMIT_MAX_ATTEMPTS = 5
_RATE_LIMIT_BASE_DELAY_SECONDS = 2.0
_RATE_LIMIT_MAX_DELAY_SECONDS = 30.0
_RETRYABLE_ERROR_NAMES = frozenset({
    "RateLimitError",
    "InternalServerError",
    "APIConnectionError",
    "APITimeoutError",
})
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def _retry_after_seconds(error: BaseException, attempt: int) -> float:
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    raw = headers.get("retry-after") if headers is not None else None
    if raw is not None:
        try:
            parsed = float(raw)
            if parsed > 0:
                return min(parsed, _RATE_LIMIT_MAX_DELAY_SECONDS)
        except (TypeError, ValueError):
            pass
    return min(_RATE_LIMIT_BASE_DELAY_SECONDS * (2 ** attempt), _RATE_LIMIT_MAX_DELAY_SECONDS)


def _is_retryable_error(error: BaseException) -> bool:
    return (
        type(error).__name__ in _RETRYABLE_ERROR_NAMES
        or getattr(error, "status_code", None) in _RETRYABLE_STATUS_CODES
    )


class GeminiResponsesClient:
    """Provide the Responses-shaped surface used by the application."""

    def __init__(self, client: Any, *, allow_response_format_with_tools: bool = True):
        self._client = client
        self._allow_response_format_with_tools = allow_response_format_with_tools
        self._history: dict[str, list[dict[str, Any]]] = {}
        self.responses = self

    def close(self) -> None:
        self._history.clear()
        close = getattr(self._client, "close", None)
        if close is not None:
            close()

    def create(self, *, model: str, input: Any, instructions: str = "",
               previous_response_id: str | None = None, tools: list[dict[str, Any]] | None = None,
               tool_choice: str = "auto", text: dict[str, Any] | None = None,
               max_output_tokens: int | None = None, **_: Any) -> Any:
        if previous_response_id:
            messages = self._history.pop(previous_response_id, None)
            if not messages:
                raise ValueError("Unknown Gemini conversation response id")
            messages = list(messages)
            messages.extend(_input_messages(input))
        else:
            messages = ([{"role": "system", "content": instructions}] if instructions else [])
            messages.extend(_input_messages(input))
        options: dict[str, Any] = {"model": model, "messages": messages}
        if tools:
            options["tools"] = [{"type": "function", "function": {
                "name": item["name"], "description": item.get("description", ""),
                "parameters": item["parameters"], "strict": item.get("strict", False),
            }} for item in tools]
            options["tool_choice"] = tool_choice
        if (text and isinstance(text.get("format"), dict)
                and (not tools or self._allow_response_format_with_tools)):
            fmt = text["format"]
            if fmt.get("type") == "json_schema":
                options["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": fmt["name"], "strict": fmt.get("strict", False), "schema": fmt["schema"],
                }}
            elif fmt.get("type") == "json_object":
                options["response_format"] = {"type": "json_object"}
        if max_output_tokens is not None:
            options["max_tokens"] = max_output_tokens
        for attempt in range(_RATE_LIMIT_MAX_ATTEMPTS):
            try:
                result = self._client.chat.completions.create(**options)
                break
            except Exception as error:
                if not _is_retryable_error(error) or attempt + 1 >= _RATE_LIMIT_MAX_ATTEMPTS:
                    raise
                delay = _retry_after_seconds(error, attempt)
                print(
                    f"[llm] retry {attempt + 1}/{_RATE_LIMIT_MAX_ATTEMPTS} for {model} "
                    f"after {type(error).__name__} (status={getattr(error, 'status_code', None)}), "
                    f"sleeping {delay:.1f}s",
                    flush=True,
                )
                time.sleep(delay)
        choice = result.choices[0]
        message = choice.message
        output = []
        content = message.content or ""
        if content:
            output.append(SimpleNamespace(type="message", content=content))
        tool_calls = getattr(message, "tool_calls", None) or []
        for call in tool_calls:
            output.append(SimpleNamespace(
                type="function_call", call_id=call.id, name=call.function.name,
                arguments=call.function.arguments,
            ))
        response_id = "gemini-" + uuid.uuid4().hex
        history = [*messages, _assistant_message(message)]
        if tool_calls:
            self._history[response_id] = history
        return SimpleNamespace(
            id=response_id, status="completed", output=output,
            output_text=content,
        )


def _input_messages(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, str):
        return [{"role": "user", "content": value}]
    if not isinstance(value, list):
        raise ValueError("Model input must be text or a message list")
    messages = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("Model input contains an invalid message")
        if item.get("type") == "function_call_output":
            messages.append({"role": "tool", "tool_call_id": item["call_id"], "content": item["output"]})
        elif item.get("role") in {"user", "assistant", "system", "developer"}:
            role = "system" if item["role"] == "developer" else item["role"]
            messages.append({"role": role, "content": item.get("content", "")})
        else:
            raise ValueError("Model input contains an unsupported message type")
    return messages


def _assistant_message(message: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"role": "assistant", "content": message.content}
    calls = getattr(message, "tool_calls", None) or []
    if calls:
        result["tool_calls"] = []
        for call in calls:
            item = {"id": call.id, "type": "function", "function": {
                "name": call.function.name, "arguments": call.function.arguments,
            }}
            extra_content = getattr(call, "extra_content", None)
            if extra_content is None:
                extra_content = getattr(call, "model_extra", None)
            if isinstance(extra_content, dict) and extra_content:
                item["extra_content"] = extra_content
            result["tool_calls"].append(item)
    return result
