import json
import unittest
from types import SimpleNamespace

from app.retrieval.scope import RequestScope, RevisionScope
from app.retrieval.table_query import CatalogTable, compile_select, query_tables


class RetrievalTableTests(unittest.TestCase):
    def setUp(self):
        self.table = CatalogTable("table-1", "ingested_table", "report.xlsx", "Revenue",
                                  4, ({"name": "region", "data_type": "TEXT"},
                                  {"name": "amount", "data_type": "BIGINT"}),
                                  {"values": {"region": "North", "amount": 10}}, "Revenue by region", "complete")

    def test_query_tool_uses_only_active_scoped_catalog_and_read_only_execution(self):
        class Cursor:
            description = [SimpleNamespace(name="region")]

            def __init__(self, calls):
                self.calls = calls

            def __enter__(self): return self
            def __exit__(self, *_args): return None
            def execute(self, statement, parameters=()): self.calls.append((statement, parameters))
            def fetchall(self):
                return [("table-1", "ingested_table", "report.xlsx", "Revenue", 4,
                         {"columns": [{"name": "region", "data_type": "TEXT"}], "location": {"page_number": 2}},
                         "Revenue by region", {"values": {"region": "North"}, "location": {"page_number": 2}}, "complete")]
            def fetchone(self): return None
            def fetchmany(self, count): return [("North",)]

        class Connection:
            def __init__(self): self.calls = []
            def transaction(self): return self
            def __enter__(self): return self
            def __exit__(self, *_args): return None
            def cursor(self):
                return Cursor(self.calls)

        class Responses:
            def create(self, **kwargs):
                schema = kwargs["text"]["format"]["schema"]
                assert "table_id" not in schema["properties"]
                assert "table_id" not in json.loads(kwargs["input"][1]["content"])[0]
                plan = {"columns": ["region"], "filters": [], "aggregate": None, "limit": 5}
                return SimpleNamespace(status="completed", output_text=json.dumps(plan))

        connection = Connection()
        result = query_tables(connection, SimpleNamespace(responses=Responses()), "model",
                              RequestScope("user", "workspace", (RevisionScope("c", "d", "r"),)),
                              "list regions", "Choose a typed query plan.", maximum_rows=5)
        self.assertEqual(result["rows"], [{"region": "North"}])
        self.assertEqual(result["tables"][0]["filename"], "report.xlsx")
        self.assertEqual(result["tables"][0]["table_id"], "table-1")
        self.assertTrue(any("ingestion_documents" in statement for statement, _ in connection.calls))
        catalog_query = next(statement for statement, _ in connection.calls if "ingestion_table_catalog AS catalog" in statement)
        self.assertIn("catalog.data_scope = %s", catalog_query)
        self.assertTrue(any(statement == "SET TRANSACTION READ ONLY" for statement, _ in connection.calls))
        self.assertTrue(any('SELECT "region" FROM "ingested_table" LIMIT 5' == statement
                            for statement, _ in connection.calls))

    def test_empty_scope_skips_catalog_query(self):
        class Connection:
            def transaction(self): raise AssertionError("Empty scope must not query PostgreSQL")
        result = query_tables(Connection(), object(), "model", RequestScope("user", "ws", ()),
                              "question", "Choose a typed query plan.")
        self.assertEqual(result, {"status": "empty", "rows": [], "tables": []})

    def test_compile_single_table_select_with_parameterized_values(self):
        sql, parameters = compile_select({"table_id": "table-1", "columns": ["region", "amount"],
                                          "filters": [{"column": "region", "operator": "contains", "value": "N_%"}],
                                          "aggregate": None, "limit": 10}, self.table, 20)
        self.assertEqual(sql, 'SELECT "region", "amount" FROM "ingested_table" WHERE "region" ILIKE %s ESCAPE \'!\' LIMIT 10')
        self.assertEqual(parameters, ("%N!_!%%",))

    def test_compile_aggregate_and_reject_unsafe_or_mistyped_plans(self):
        sql, values = compile_select({"table_id": "table-1", "columns": [], "filters": [],
                                      "aggregate": {"function": "sum", "column": "amount"},
                                      "limit": 1}, self.table, 20)
        self.assertEqual(sql, 'SELECT SUM("amount") AS result FROM "ingested_table" LIMIT 1')
        self.assertEqual(values, ())
        for plan in (
            {"table_id": "other", "columns": ["amount"], "filters": [], "aggregate": None, "limit": 5},
            {"table_id": "table-1", "columns": ["amount; DROP TABLE x"], "filters": [], "aggregate": None, "limit": 5},
            {"table_id": "table-1", "columns": ["amount"], "filters": [{"column": "amount", "operator": "eq", "value": "ten"}], "aggregate": None, "limit": 5},
            {"table_id": "table-1", "columns": ["amount"], "filters": [], "aggregate": {"function": "sum", "column": "region"}, "limit": 5},
            {"table_id": "table-1", "columns": ["amount"], "filters": [], "aggregate": None, "order_by": {"column": "missing", "direction": "desc"}, "limit": 1},
            {"table_id": "table-1", "columns": ["amount"], "filters": [], "aggregate": None, "order_by": {"column": "amount", "direction": "sideways"}, "limit": 1},
        ):
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                compile_select(plan, self.table, 20)

    def test_compile_order_by_returns_full_top_row(self):
        sql, values = compile_select({
            "table_id": "table-1",
            "columns": ["region", "amount"],
            "filters": [],
            "aggregate": None,
            "order_by": {"column": "amount", "direction": "desc"},
            "limit": 1,
        }, self.table, 20)
        self.assertEqual(sql, 'SELECT "region", "amount" FROM "ingested_table" ORDER BY "amount" DESC LIMIT 1')
        self.assertEqual(values, ())


if __name__ == "__main__":
    unittest.main()
