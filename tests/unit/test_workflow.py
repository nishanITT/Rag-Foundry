import json
from pathlib import Path
import unittest

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.models.contracts import NarrativeBlock, ParsedDocument, SourceLocation, StructuredTable
from app.workflow.ingestion_pipeline import build_workflow


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.schema = json.loads((Path(__file__).resolve().parents[2] / "config/graph-schema.example.json").read_text())
        self.document = ParsedDocument("c", "d", "r", (NarrativeBlock("content", SourceLocation("b")),), ())

    def workflow(self):
        def record(name, result=None):
            def call(*args):
                self.calls.append(name)
                return result
            return call
        return build_workflow(
            parse=lambda state: self.document,
            write_tables=record("tables"), extract_metadata=record("metadata", {}),
            write_vectors=record("vectors"), suggest_schema=record("suggest", {"candidate": True}),
            write_graph=record("graph"), publish=record("publish"), checkpointer=InMemorySaver(),
        )

    def test_configured_schema_bypasses_suggestion(self):
        result = self.workflow().invoke({"graph_schema": self.schema, "metadata_schema": {"version": 1, "fields": []}}, {"configurable": {"thread_id": "1"}})
        self.assertEqual(result["status"], "published")
        self.assertEqual(self.calls, ["tables", "metadata", "vectors", "graph", "publish"])

    def test_missing_schema_waits_and_resumes(self):
        graph = self.workflow()
        config = {"configurable": {"thread_id": "2"}}
        result = graph.invoke({"graph_schema": None, "metadata_schema": {"version": 1, "fields": []}}, config)
        self.assertIn("__interrupt__", result)
        self.assertEqual(self.calls, ["tables", "metadata", "vectors", "suggest"])
        result = graph.invoke(Command(resume={"approved": True, "schema": self.schema}), config)
        self.assertEqual(result["status"], "published")
        self.assertEqual(self.calls, ["tables", "metadata", "vectors", "suggest", "graph", "publish"])

    def test_table_only_skips_narrative_services(self):
        table = StructuredTable(SourceLocation("s", sheet="s"), (("name",), ("value",)), "worksheet")
        self.document = ParsedDocument("c", "d", "r", (), (table,))
        result = self.workflow().invoke({}, {"configurable": {"thread_id": "3"}})
        self.assertEqual(result["status"], "published")
        self.assertEqual(result["vector_result"], {"status": "empty", "count": 0})
        self.assertEqual(result["graph_result"], {"status": "empty", "count": 0})
        self.assertEqual(self.calls, ["tables", "publish"])

    def test_narrative_requires_user_defined_metadata_schema(self):
        graph = self.workflow()
        with self.assertRaisesRegex(ValueError, "user-defined metadata schema"):
            graph.invoke({"graph_schema": self.schema, "metadata_schema": None},
                         {"configurable": {"thread_id": "missing-metadata-schema"}})
        self.assertEqual(self.calls, ["tables"])

    def test_invalid_schemas_fail_before_any_write(self):
        graph = self.workflow()
        with self.assertRaises(ValueError):
            graph.invoke({"graph_schema": {}, "metadata_schema": {"version": 1, "fields": []}},
                         {"configurable": {"thread_id": "4"}})
        self.assertEqual(self.calls, [])
        with self.assertRaises(ValueError):
            graph.invoke({"graph_schema": self.schema, "metadata_schema": {}},
                         {"configurable": {"thread_id": "5"}})
        self.assertEqual(self.calls, [])

