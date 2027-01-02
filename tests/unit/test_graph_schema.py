import copy
import json
from pathlib import Path
import unittest

from app.indexing.graph_store.schema import validate_graph_schema


class GraphSchemaTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[2]
        self.example = json.loads((root / "config/graph-schema.example.json").read_text(encoding="utf-8"))

    def test_valid_schema_and_optional_properties(self):
        schema = validate_graph_schema(self.example)
        self.assertIn(("Indicator", "REPORTED_IN", "Publication"), schema.paths)
        self.assertNotIn(("Publication", "REPORTED_IN", "Indicator"), schema.paths)
        self.example.pop("property_categories")
        self.example.pop("relation_property_categories")
        self.assertEqual(validate_graph_schema(self.example).entity_properties, {})

    def test_invalid_contracts(self):
        invalid = []
        for field in ("validation_schema", "entity_descriptions"):
            item = copy.deepcopy(self.example)
            del item[field]
            invalid.append(item)
        item = copy.deepcopy(self.example)
        item["validation_schema"]["Indicator"]["REPORTED_IN"] = ["Unknown"]
        invalid.append(item)
        item = copy.deepcopy(self.example)
        item["entity_types"].append("publication")
        invalid.append(item)
        item = copy.deepcopy(self.example)
        item["property_categories"]["Publication"][0]["type"] = "unknown"
        invalid.append(item)
        for item in invalid:
            with self.subTest(item=item):
                with self.assertRaises(ValueError):
                    validate_graph_schema(item)

