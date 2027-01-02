"""Allowlisted retrieval tool dispatch with server-owned request scope."""

from dataclasses import dataclass
from typing import Any, Callable

from app.retrieval.scope import RequestScope


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[RequestScope, dict[str, Any]], Any]


class ToolRegistry:
    """Resolve configured tool names and dispatch validated arguments."""

    def __init__(self, tools: tuple[ToolDefinition, ...], enabled: frozenset[str]):
        by_name = {tool.name: tool for tool in tools}
        if len(by_name) != len(tools) or not enabled.issubset(by_name):
            raise ValueError("Tool registry has duplicate or unknown enabled tools")
        self._tools = {name: by_name[name] for name in enabled}

    def definitions(self) -> tuple[ToolDefinition, ...]:
        return tuple(self._tools.values())

    def invoke(self, name: str, arguments: dict[str, Any], scope: RequestScope) -> Any:
        if name not in self._tools:
            raise ValueError("Tool is not enabled")
        if not isinstance(arguments, dict):
            raise ValueError("Tool arguments must be an object")
        return self._tools[name].handler(scope, arguments)
