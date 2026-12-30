"""PostgreSQL store and validation for custom tools (SQL, HTTP, MCP, web search)."""

import json
import ipaddress
import re
import socket
from urllib.parse import urlsplit
import uuid
from typing import Any

CUSTOM_TOOL_KINDS = frozenset({"sql", "http", "mcp", "web_search"})
RESERVED_TOOL_NAMES = frozenset({
    "search_narrative",
    "search_graph",
    "query_tables",
    "narrow_documents",
    "domain_lookup",
    "list_documents",
})
TOOL_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
_FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|execute|call|do|vacuum|analyze|set|reset|pg_sleep|pg_read_file)\b",
    re.IGNORECASE,
)


def validate_sql_query(sql: str) -> str:
    cleaned = sql.strip()
    if not cleaned:
        raise ValueError("SQL query must not be blank")
    if ";" in cleaned or "--" in cleaned or "/*" in cleaned or "*/" in cleaned:
        raise ValueError("Custom SQL must be a single SELECT statement without comments or semicolons")
    if not cleaned.lower().startswith(("select ", "with ")):
        raise ValueError("Custom SQL must start with SELECT or WITH")
    if _FORBIDDEN_SQL.search(cleaned):
        raise ValueError("Custom SQL contains a disallowed keyword; only read-only SELECT queries are permitted")
    return cleaned


def validate_http_url(
    url: str,
    *,
    resolve: bool = False,
    resolver: Any = socket.getaddrinfo,
) -> str:
    cleaned = url.strip()
    parsed = urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("URL must start with http:// or https://")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as error:
        raise ValueError("URL contains an invalid port") from error
    host = parsed.hostname.rstrip(".").casefold()
    if host == "localhost" or host.endswith(".localhost"):
        raise ValueError("Custom tool URLs must not target local or private hosts")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ValueError("Custom tool URLs must not target local or private hosts")
    if resolve:
        try:
            records = resolver(host, port, type=socket.SOCK_STREAM)
        except OSError as error:
            raise ValueError("Custom tool URL host could not be resolved") from error
        addresses = {ipaddress.ip_address(record[4][0].split("%", 1)[0]) for record in records}
        if not addresses or any(not address.is_global for address in addresses):
            raise ValueError("Custom tool URLs must resolve only to public IP addresses")
    return cleaned


def validate_custom_tool(
    *,
    name: str,
    kind: str,
    description: str,
    config: dict[str, Any],
    input_schema: dict[str, Any] | None = None,
) -> tuple[str, str, str, dict[str, Any], dict[str, Any]]:
    clean_name = name.strip().lower()
    if not TOOL_NAME_PATTERN.match(clean_name):
        raise ValueError("Tool name must be 2-63 lowercase letters, digits, or underscores starting with a letter")
    if clean_name in RESERVED_TOOL_NAMES:
        raise ValueError(f"Tool name '{clean_name}' is reserved by a built-in tool")
    if kind not in CUSTOM_TOOL_KINDS:
        raise ValueError(f"Unsupported custom tool kind: {kind}")
    clean_desc = description.strip()
    if not clean_desc:
        raise ValueError("Tool description must not be blank")
    if not isinstance(config, dict):
        raise ValueError("Tool config must be a JSON object")

    if kind == "sql":
        sql = validate_sql_query(str(config.get("sql", "")))
        max_rows = int(config.get("max_rows", 25))
        max_rows = max(1, min(max_rows, 100))
        params = config.get("parameters", [])
        if not isinstance(params, list) or any(not isinstance(p, str) or not p.strip() for p in params):
            raise ValueError("SQL parameters must be a list of parameter names")
        clean_params = [p.strip() for p in params]
        normalized_config: dict[str, Any] = {
            "sql": sql,
            "max_rows": max_rows,
            "parameters": clean_params,
        }
        schema = input_schema or {
            "type": "object",
            "properties": {p: {"type": "string"} for p in clean_params},
            "required": clean_params,
            "additionalProperties": False,
        }
    elif kind == "http":
        url = validate_http_url(str(config.get("url", "")))
        method = str(config.get("method", "GET")).upper()
        if method not in {"GET", "POST"}:
            raise ValueError("HTTP tool method must be GET or POST")
        timeout = max(1.0, min(float(config.get("timeout_seconds", 10)), 15.0))
        headers = config.get("headers", {})
        if not isinstance(headers, dict):
            raise ValueError("HTTP headers must be an object")
        normalized_config = {
            "url": url,
            "method": method,
            "timeout_seconds": timeout,
            "headers": {str(k): str(v) for k, v in headers.items()},
        }
        schema = input_schema or {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional query or payload value."},
            },
            "required": ["query"],
            "additionalProperties": False,
        }
    elif kind == "mcp":
        endpoint = validate_http_url(str(config.get("endpoint", "")))
        mcp_tool_name = str(config.get("tool_name", clean_name)).strip()
        if not mcp_tool_name:
            raise ValueError("MCP tool_name must not be blank")
        timeout = max(1.0, min(float(config.get("timeout_seconds", 10)), 15.0))
        headers = config.get("headers", {})
        if not isinstance(headers, dict):
            raise ValueError("MCP headers must be an object")
        normalized_config = {
            "endpoint": endpoint,
            "tool_name": mcp_tool_name,
            "timeout_seconds": timeout,
            "headers": {str(k): str(v) for k, v in headers.items()},
        }
        schema = input_schema or {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Input text passed to the MCP tool."},
            },
            "required": ["query"],
            "additionalProperties": False,
        }
    else:  # web_search
        max_results = max(1, min(int(config.get("max_results", 5)), 10))
        timeout = max(1.0, min(float(config.get("timeout_seconds", 10)), 15.0))
        normalized_config = {
            "max_results": max_results,
            "timeout_seconds": timeout,
        }
        schema = input_schema or {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query text."},
            },
            "required": ["query"],
            "additionalProperties": False,
        }

    return clean_name, kind, clean_desc, normalized_config, schema


def _sanitize_config_for_api(config: dict[str, Any]) -> dict[str, Any]:
    out = dict(config)
    if "headers" in out and isinstance(out["headers"], dict):
        out["headers"] = {
            k: ("***" if any(m in k.lower() for m in ("auth", "key", "token", "secret")) else v)
            for k, v in out["headers"].items()
        }
    return out


def _row_to_dict(row: tuple[Any, ...], *, sanitize: bool = True) -> dict[str, Any]:
    tool_id, collection_id, name, kind, description, config, input_schema, enabled, created_by, created_at, updated_at = row
    cfg = config if isinstance(config, dict) else {}
    return {
        "tool_id": tool_id,
        "collection_id": collection_id,
        "name": name,
        "kind": kind,
        "description": description,
        "config": _sanitize_config_for_api(cfg) if sanitize else cfg,
        "input_schema": input_schema if isinstance(input_schema, dict) else {},
        "enabled": bool(enabled),
        "created_by": created_by,
        "created_at": created_at.isoformat() if created_at is not None else None,
        "updated_at": updated_at.isoformat() if updated_at is not None else None,
    }


def list_custom_tools(
    connection: Any,
    collection_id: str,
    *,
    only_enabled: bool = False,
    sanitize: bool = True,
) -> list[dict[str, Any]]:
    where = "WHERE collection_id = %s"
    if only_enabled:
        where += " AND enabled = TRUE"
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tool_id, collection_id, name, kind, description, config, input_schema, "
            "enabled, created_by, created_at, updated_at "
            f"FROM custom_tools {where} ORDER BY name ASC",
            (collection_id,),
        )
        return [_row_to_dict(row, sanitize=sanitize) for row in cursor.fetchall()]


def get_custom_tool(
    connection: Any,
    collection_id: str,
    tool_id: str,
    *,
    sanitize: bool = True,
) -> dict[str, Any] | None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tool_id, collection_id, name, kind, description, config, input_schema, "
            "enabled, created_by, created_at, updated_at "
            "FROM custom_tools WHERE collection_id = %s AND tool_id = %s",
            (collection_id, tool_id),
        )
        row = cursor.fetchone()
        return _row_to_dict(row, sanitize=sanitize) if row is not None else None


def create_custom_tool(
    connection: Any,
    *,
    collection_id: str,
    name: str,
    kind: str,
    description: str,
    config: dict[str, Any],
    input_schema: dict[str, Any] | None = None,
    enabled: bool = True,
    created_by: str | None = None,
) -> dict[str, Any] | None:
    clean_name, clean_kind, clean_desc, clean_cfg, clean_schema = validate_custom_tool(
        name=name,
        kind=kind,
        description=description,
        config=config,
        input_schema=input_schema,
    )
    tool_id = str(uuid.uuid4())
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO custom_tools "
            "(tool_id, collection_id, name, kind, description, config, input_schema, enabled, created_by) "
            "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s) "
            "ON CONFLICT (collection_id, name) DO NOTHING "
            "RETURNING tool_id, collection_id, name, kind, description, config, input_schema, "
            "enabled, created_by, created_at, updated_at",
            (
                tool_id,
                collection_id,
                clean_name,
                clean_kind,
                clean_desc,
                json.dumps(clean_cfg),
                json.dumps(clean_schema),
                enabled,
                created_by,
            ),
        )
        row = cursor.fetchone()
        connection.commit()
        return _row_to_dict(row, sanitize=True) if row is not None else None


def update_custom_tool(
    connection: Any,
    collection_id: str,
    tool_id: str,
    *,
    description: str | None = None,
    config: dict[str, Any] | None = None,
    enabled: bool | None = None,
) -> dict[str, Any] | None:
    existing = get_custom_tool(connection, collection_id, tool_id, sanitize=False)
    if existing is None:
        return None
    next_desc = existing["description"] if description is None else description
    next_cfg = existing["config"] if config is None else config
    next_enabled = existing["enabled"] if enabled is None else enabled
    _, _, clean_desc, clean_cfg, clean_schema = validate_custom_tool(
        name=existing["name"],
        kind=existing["kind"],
        description=next_desc,
        config=next_cfg,
    )
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE custom_tools SET description = %s, config = %s::jsonb, input_schema = %s::jsonb, "
            "enabled = %s, updated_at = now() "
            "WHERE collection_id = %s AND tool_id = %s "
            "RETURNING tool_id, collection_id, name, kind, description, config, input_schema, "
            "enabled, created_by, created_at, updated_at",
            (
                clean_desc,
                json.dumps(clean_cfg),
                json.dumps(clean_schema),
                next_enabled,
                collection_id,
                tool_id,
            ),
        )
        row = cursor.fetchone()
        connection.commit()
        return _row_to_dict(row, sanitize=True) if row is not None else None


def delete_custom_tool(connection: Any, collection_id: str, tool_id: str) -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM custom_tools WHERE collection_id = %s AND tool_id = %s",
            (collection_id, tool_id),
        )
        deleted = cursor.rowcount > 0
        connection.commit()
        return deleted
