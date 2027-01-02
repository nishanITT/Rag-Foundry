import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.workspaces import attach_workspace_routes
from app.services.custom_tool_store import validate_custom_tool, validate_sql_query
from app.services.workspace_store import validate_collection_id


def test_validate_collection_id():
    assert validate_collection_id("hr-assistant") == "hr-assistant"
    assert validate_collection_id("Sales_2026") == "sales_2026"
    with pytest.raises(ValueError):
        validate_collection_id("-invalid")
    with pytest.raises(ValueError):
        validate_collection_id("bad space")


def test_validate_sql_query_allows_only_single_readonly_select():
    assert validate_sql_query("SELECT state FROM state_indicators") == "SELECT state FROM state_indicators"
    assert validate_sql_query("WITH x AS (SELECT 1) SELECT * FROM x").startswith("WITH ")
    for bad in (
        "DELETE FROM users",
        "SELECT 1; DROP TABLE users",
        "SELECT * FROM users -- comment",
        "SELECT pg_sleep(5)",
        "INSERT INTO t VALUES (1)",
        "",
    ):
        with pytest.raises(ValueError):
            validate_sql_query(bad)


def test_validate_custom_tool_all_kinds_and_reserved_names():
    name, kind, desc, cfg, schema = validate_custom_tool(
        name="top_states",
        kind="sql",
        description="Return top states",
        config={"sql": "SELECT state FROM indicators", "max_rows": 10},
    )
    assert (name, kind, desc) == ("top_states", "sql", "Return top states")
    assert cfg["max_rows"] == 10
    assert schema["type"] == "object"

    _, kind, _, cfg, _ = validate_custom_tool(
        name="policy_api",
        kind="http",
        description="Call policy API",
        config={"url": "https://example.com/api", "method": "POST"},
    )
    assert kind == "http" and cfg["method"] == "POST"

    _, kind, _, cfg, _ = validate_custom_tool(
        name="mcp_lookup",
        kind="mcp",
        description="Call MCP server",
        config={"endpoint": "https://mcp.example.com/rpc", "tool_name": "lookup"},
    )
    assert kind == "mcp" and cfg["tool_name"] == "lookup"

    _, kind, _, cfg, _ = validate_custom_tool(
        name="web_lookup",
        kind="web_search",
        description="Search the web",
        config={"max_results": 3},
    )
    assert kind == "web_search" and cfg["max_results"] == 3

    with pytest.raises(ValueError, match="reserved"):
        validate_custom_tool(
            name="search_narrative",
            kind="web_search",
            description="Override built-in",
            config={},
        )


def test_workspace_routes_enforce_auth():
    class Principal:
        def __init__(self, roles):
            self.user_id = "tester"
            self._roles = set(roles)

        def has_role(self, role):
            return role in self._roles

    app = FastAPI()
    attach_workspace_routes(
        app,
        connection_factory=lambda: None,
        authenticate=lambda header: (
            Principal({"End User"}) if header == "Bearer user" else None
        ),
    )
    client = TestClient(app)
    assert client.get("/workspaces").status_code == 401
    resp = client.post(
        "/workspaces",
        headers={"Authorization": "Bearer user"},
        json={"collection_id": "hr", "name": "HR"},
    )
    assert resp.status_code == 403
