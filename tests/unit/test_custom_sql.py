import pytest

from app.retrieval.custom_sql import compile_select


@pytest.mark.parametrize("sql", [
    "SELECT password_hash FROM local_users",
    "SELECT * FROM ingestion_narrative_sections",
    "SELECT (SELECT password_hash FROM local_users LIMIT 1) FROM approved",
    "WITH hidden AS (SELECT * FROM local_users) SELECT 1",
    "WITH x AS (DELETE FROM approved RETURNING *) SELECT * FROM x",
    "SELECT * FROM approved UNION SELECT * FROM local_users",
    "SELECT * FROM pg_catalog.pg_authid",
    "SELECT * FROM approved WHERE false OR EXISTS(SELECT 1 FROM local_users)",
    "SELECT query_to_xml('SELECT * FROM local_users',true,false,'')",
    "SELECT public.lower(value) FROM approved",
    "SELECT value::public.secret_type FROM approved",
    "SELECT * FROM approved FOR UPDATE",
    "SELECT * INTO exported FROM approved",
    "SELECT * FROM approved; SELECT * FROM local_users",
    "SELECT * FROM approved WHERE value OPERATOR(public.=) 'x'",
    "SELECT * FROM (WITH local_users AS (SELECT 1) SELECT 1) q, local_users",
])
def test_rejects_unscoped_relations_and_unsafe_expressions(sql):
    with pytest.raises(ValueError):
        compile_select(sql, None, {"approved"})


@pytest.mark.parametrize("sql,params,expected", [
    ("SELECT * FROM approved WHERE value=%s", ("value",), ("value",)),
    ("SELECT * FROM approved WHERE value=%(v)s OR value=%(v)s", {"v": "value"}, ("value", "value")),
    ("SELECT 'é', * FROM approved WHERE value=%s", ("é",), ("é",)),
    ("SELECT * FROM approved WHERE value LIKE %s", ("%value%",), ("%value%",)),
])
def test_compiles_parameters_without_interpolating_values(sql, params, expected):
    statement, bound = compile_select(sql, params, {"approved"})
    assert "public.approved" in statement
    assert bound == expected
    assert statement.count("%s") == len(expected)


def test_supports_ctes_aggregates_and_builtin_types():
    statement, bound = compile_select(
        "WITH x AS (SELECT value::text FROM approved) SELECT count(*), max(value) FROM x",
        None, {"approved"},
    )
    assert "public.approved" in statement
    assert "pg_catalog.count" in statement
    assert bound is None


@pytest.mark.parametrize("sql", ["SELECT '%s'", "SELECT %s, $1", "SELECT %5s, %s"])
def test_rejects_quoted_or_ambiguous_placeholders(sql):
    with pytest.raises(ValueError):
        compile_select(sql, ("x",), set())
