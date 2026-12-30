"""Safe execution handlers for custom tools (SQL, HTTP, MCP, web search)."""

import json
import ipaddress
import re
import socket
from urllib.parse import urlsplit, urlunsplit
from typing import Any

import httpx

from app.retrieval.registry import ToolDefinition
from app.retrieval.scope import RequestScope
from app.services.custom_tool_store import validate_http_url, validate_sql_query

MAX_BODY_CHARS = 12_000


def _pinned_url(url: str) -> tuple[str, str, str]:
    cleaned = validate_http_url(url)
    parsed = urlsplit(cleaned)
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        addresses = [ipaddress.ip_address(record[4][0].split("%", 1)[0]) for record in records]
    except (OSError, ValueError) as error:
        raise ValueError("Custom tool URL host could not be resolved") from error
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("Custom tool URLs must resolve only to public IP addresses")
    address = addresses[0]
    netloc = f"[{address}]" if address.version == 6 else str(address)
    if parsed.port is not None:
        netloc += f":{parsed.port}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, "")), parsed.netloc, host


def _truncate_text(value: str, limit: int = MAX_BODY_CHARS) -> str:
    return value if len(value) <= limit else value[:limit] + "... [truncated]"


def execute_sql_tool(postgres: Any, config: dict[str, Any], arguments: dict[str, Any],
                     scope: RequestScope | None = None) -> dict[str, Any]:
    sql = validate_sql_query(str(config.get("sql", "")))
    max_rows = max(1, min(int(config.get("max_rows", 25)), 100))
    if scope is None:
        raise ValueError("Custom SQL requires an authorized workspace scope")
    params: dict[str, Any] = {}
    parameter_names = config.get("parameters", [])
    for key in parameter_names:
        if key not in arguments:
            raise ValueError(f"Missing required SQL parameter: {key}")
        params[key] = arguments[key]

    from app.retrieval.table_query import _read_catalog

    allowed_tables = {("public", table.postgres_name) for table in _read_catalog(postgres, scope)}
    wrapped = f"SELECT * FROM ({sql}) AS custom_tool_result LIMIT {max_rows}"
    if params and "%(" not in sql:
        bound_params: Any = tuple(params[name] for name in parameter_names)
    else:
        bound_params = params or None

    def plan_relations(node: Any) -> set[tuple[str, str]]:
        if isinstance(node, list):
            relations: set[tuple[str, str]] = set()
            for item in node:
                relations.update(plan_relations(item))
            return relations
        if not isinstance(node, dict):
            return set()
        relations = set()
        if isinstance(node.get("Relation Name"), str):
            relations.add((node.get("Schema") or "public", node["Relation Name"]))
        for value in node.values():
            if isinstance(value, (dict, list)):
                relations.update(plan_relations(value))
        return relations

    with postgres.transaction(), postgres.cursor() as cursor:
        cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute("SET LOCAL statement_timeout = '5000ms'")
        cursor.execute("EXPLAIN (FORMAT JSON) " + wrapped, bound_params)
        plan_result = cursor.fetchone()
        plan = plan_result[0] if plan_result else []
        if isinstance(plan, str):
            plan = json.loads(plan)
        if not plan_relations(plan) <= allowed_tables:
            raise ValueError("Custom SQL may read only authorized workspace catalog tables")
        cursor.execute(wrapped, bound_params)
        cols = [desc.name for desc in cursor.description] if cursor.description else []
        rows = [dict(zip(cols, row)) for row in cursor.fetchall()]
    return {"kind": "sql", "row_count": len(rows), "rows": rows}


def execute_http_tool(config: dict[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
    url, host_header, tls_host = _pinned_url(str(config.get("url", "")))
    method = str(config.get("method", "GET")).upper()
    timeout = max(1.0, min(float(config.get("timeout_seconds", 10)), 15.0))
    headers = dict(config.get("headers") or {})
    headers = {key: value for key, value in headers.items() if key.lower() != "host"}
    headers["Host"] = host_header
    query = str(arguments.get("query", "")).strip()

    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        if method == "GET":
            response = client.get(url, params={"q": query} if query else None, headers=headers, extensions={"sni_hostname": tls_host})
        else:
            response = client.post(url, json=arguments or {"query": query}, headers=headers, extensions={"sni_hostname": tls_host})
    content_type = response.headers.get("content-type", "")
    body: Any
    if "application/json" in content_type.lower():
        try:
            body = response.json()
        except ValueError:
            body = _truncate_text(response.text)
    else:
        body = _truncate_text(response.text)
    return {
        "kind": "http",
        "status_code": response.status_code,
        "data": body,
    }


def execute_mcp_tool(config: dict[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
    endpoint, host_header, tls_host = _pinned_url(str(config.get("endpoint", "")))
    tool_name = str(config.get("tool_name", "")).strip()
    if not tool_name:
        raise ValueError("MCP tool_name is missing")
    timeout = max(1.0, min(float(config.get("timeout_seconds", 10)), 15.0))
    headers = {"Content-Type": "application/json", **dict(config.get("headers") or {})}
    headers = {key: value for key, value in headers.items() if key.lower() != "host"}
    headers["Host"] = host_header
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": tool_name,
            "arguments": arguments,
        },
    }
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        response = client.post(endpoint, json=payload, headers=headers, extensions={"sni_hostname": tls_host})
    response.raise_for_status()
    data = response.json()
    if isinstance(data, dict) and "error" in data:
        raise ValueError(f"MCP error: {data['error']}")
    return {
        "kind": "mcp",
        "tool_name": tool_name,
        "result": data.get("result") if isinstance(data, dict) else data,
    }


def execute_web_search_tool(config: dict[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
    query = str(arguments.get("query", "")).strip()
    if not query:
        raise ValueError("Search query must not be blank")
    max_results = max(1, min(int(config.get("max_results", 5)), 10))
    timeout = max(1.0, min(float(config.get("timeout_seconds", 10)), 15.0))

    with httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": "RAGFoundry/1.0"}) as client:
        response = client.get(
            "https://api.duckduckgo.com/",
            params={"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"},
        )
        response.raise_for_status()
        data = response.json()

    results: list[dict[str, str]] = []
    if isinstance(data, dict):
        abstract = str(data.get("AbstractText") or "").strip()
        if abstract:
            results.append({
                "title": str(data.get("Heading") or query),
                "snippet": abstract,
                "url": str(data.get("AbstractURL") or ""),
            })
        for topic in data.get("RelatedTopics") or []:
            if len(results) >= max_results:
                break
            if isinstance(topic, dict) and topic.get("Text"):
                results.append({
                    "title": str(topic.get("Text", ""))[:90],
                    "snippet": re.sub(r"\s+", " ", str(topic.get("Text", ""))).strip(),
                    "url": str(topic.get("FirstURL") or ""),
                })
    return {"kind": "web_search", "query": query, "results": results[:max_results]}


def execute_custom_tool(
    postgres: Any,
    tool_record: dict[str, Any],
    arguments: dict[str, Any],
    scope: RequestScope | None = None,
) -> dict[str, Any]:
    kind = tool_record["kind"]
    config = tool_record.get("config") or {}
    if kind == "sql":
        return execute_sql_tool(postgres, config, arguments, scope)
    if kind == "http":
        return execute_http_tool(config, arguments)
    if kind == "mcp":
        return execute_mcp_tool(config, arguments)
    if kind == "web_search":
        return execute_web_search_tool(config, arguments)
    raise ValueError(f"Unsupported custom tool kind: {kind}")


def build_custom_tool_definitions(
    postgres: Any,
    records: list[dict[str, Any]],
) -> tuple[ToolDefinition, ...]:
    definitions: list[ToolDefinition] = []
    for record in records:
        if not record.get("enabled"):
            continue
        rec = dict(record)

        def _make_handler(item: dict[str, Any]):
            def _handler(scope: RequestScope, arguments: dict[str, Any]) -> Any:
                return execute_custom_tool(postgres, item, arguments, scope)
            return _handler

        schema = rec.get("input_schema") or {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        }
        definitions.append(
            ToolDefinition(
                name=rec["name"],
                description=rec["description"],
                input_schema=schema,
                handler=_make_handler(rec),
            )
        )
    return tuple(definitions)
