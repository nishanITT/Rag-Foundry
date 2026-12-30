from types import SimpleNamespace

import pytest

from app.retrieval.custom_tools import execute_custom_tool
from app.retrieval.scope import RequestScope, RevisionScope
from app.services.custom_tool_store import validate_http_url


class _Cursor:
    def __init__(self, relation_name="approved_table"):
        self.relation_name = relation_name
        self.calls = []
        self.description = [SimpleNamespace(name="value")]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=None):
        self.calls.append((query, params))
        self.query = query

    def fetchone(self):
        if "ingestion_table_catalog AS catalog" in self.query:
            return ("id", "approved_table", "sample.docx", "table", 1,
                    {"columns": []}, "", {}, "complete", "doc", "rev")
        return ([{"Plan": {"Node Type": "Seq Scan", "Schema": "public",
                            "Relation Name": self.relation_name}}],)

    def fetchall(self):
        if "ingestion_table_catalog AS catalog" in self.query:
            return [("id", "approved_table", "sample.docx", "table", 1,
                     {"columns": []}, "", {}, "complete", "doc", "rev")]
        return [("ok",)]


class _Connection:
    def __init__(self, relation_name="approved_table"):
        self.cursor_instance = _Cursor(relation_name)

    def transaction(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def cursor(self):
        return self.cursor_instance


def _scope():
    return RequestScope("reader", "workspace", (RevisionScope("workspace", "doc", "rev"),))


def test_custom_sql_is_limited_to_active_catalog_relations():
    connection = _Connection("local_users")
    with pytest.raises(ValueError, match="authorized workspace catalog tables"):
        execute_custom_tool(connection, {
            "kind": "sql", "config": {"sql": "SELECT password_hash FROM local_users"},
        }, {}, _scope())
    assert len(connection.cursor_instance.calls) == 4
    assert not any(query.startswith("SELECT * FROM (SELECT password_hash")
                   for query, _ in connection.cursor_instance.calls)


def test_custom_sql_binds_positional_parameters_and_checks_the_plan():
    connection = _Connection()
    result = execute_custom_tool(connection, {
        "kind": "sql",
        "config": {"sql": "SELECT value FROM approved_table WHERE value = %s",
                   "parameters": ["value"], "max_rows": 7},
    }, {"value": "ok"}, _scope())
    assert result["rows"] == [{"value": "ok"}]
    assert connection.cursor_instance.calls[-2][1] == ("ok",)
    assert connection.cursor_instance.calls[-1][1] == ("ok",)
    assert "LIMIT 7" in connection.cursor_instance.calls[-1][0]


def test_custom_sql_requires_a_request_scope():
    with pytest.raises(ValueError, match="authorized workspace scope"):
        execute_custom_tool(None, {
            "kind": "sql", "config": {"sql": "SELECT 1"},
        }, {})


def test_url_validation_rejects_private_addresses_and_resolved_private_hosts():
    for url in ("http://127.0.0.1:6333", "http://[::1]/", "http://localhost/", "http://10.0.0.1/"):
        with pytest.raises(ValueError, match="local or private"):
            validate_http_url(url)

    def private_resolver(host, port, type):
        return [(None, None, None, None, ("169.254.169.254", port))]

    with pytest.raises(ValueError, match="public IP"):
        validate_http_url("https://example.test/tool", resolve=True, resolver=private_resolver)


def test_url_validation_accepts_public_dns_results():
    def public_resolver(host, port, type):
        return [(None, None, None, None, ("93.184.216.34", port))]

    assert validate_http_url("https://example.test/tool", resolve=True,
                             resolver=public_resolver) == "https://example.test/tool"


def test_http_tool_pins_resolved_address_and_preserves_tls_hostname(monkeypatch):
    from app.retrieval.custom_tools import execute_http_tool
    calls = []
    monkeypatch.setattr("app.retrieval.custom_tools.socket.getaddrinfo", lambda host, port, type: [
        (None, None, None, None, ("93.184.216.34", port))
    ])

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["trust_env"] is False
            assert kwargs["follow_redirects"] is False
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def get(self, url, **kwargs):
            calls.append((url, kwargs))
            return SimpleNamespace(headers={}, text="ok", status_code=200)

    monkeypatch.setattr("app.retrieval.custom_tools.httpx.Client", Client)
    execute_http_tool({"url": "https://example.test/path"}, {})
    assert calls[0][0] == "https://93.184.216.34/path"
    assert calls[0][1]["headers"]["Host"] == "example.test"
    assert calls[0][1]["extensions"]["sni_hostname"] == "example.test"


def test_http_tool_rejects_mixed_public_and_private_addresses(monkeypatch):
    from app.retrieval.custom_tools import execute_http_tool
    monkeypatch.setattr("app.retrieval.custom_tools.socket.getaddrinfo", lambda host, port, type: [
        (None, None, None, None, ("93.184.216.34", port)),
        (None, None, None, None, ("127.0.0.1", port)),
    ])
    with pytest.raises(ValueError, match="public IP"):
        execute_http_tool({"url": "https://example.test/path"}, {})
