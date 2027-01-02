import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from app.indexing.json.metadata_extractor import extract_metadata


class FakeResponses:
    def __init__(self, output, status="completed"):
        self.output = output
        self.status = status
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(status=self.status, output_text=self.output)


class MetadataExtractionTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[2]
        self.schema = json.loads((root / "config/chunk-metadata.example.json").read_text(encoding="utf-8"))

    def test_responses_call_and_source_validation(self):
        responses = FakeResponses(json.dumps({
            "reference_year": {"status": "present", "value": 2024, "evidence": ["2024"]},
            "geography_mentioned": {"status": "missing", "value": None, "evidence": []},
            "reporting_indicator": {"status": "present", "value": "cases", "evidence": ["invented"]},
        }))
        result = extract_metadata(SimpleNamespace(responses=responses), "model", self.schema, "2024 cases")
        self.assertEqual([item["status"] for item in result], ["present", "missing", "invalid"])
        self.assertEqual(responses.calls[0]["text"]["format"]["type"], "json_schema")
        self.assertIn("Calendar year", responses.calls[0]["instructions"])

    def test_incomplete_response_is_failure(self):
        responses = FakeResponses("{}", status="incomplete")
        with self.assertRaises(RuntimeError):
            extract_metadata(SimpleNamespace(responses=responses), "model", self.schema, "source")

    def test_empty_schema_skips_call(self):
        responses = FakeResponses("")
        self.assertEqual(extract_metadata(SimpleNamespace(responses=responses), "", {"version": 1, "fields": []}, ""), [])
        self.assertEqual(responses.calls, [])

