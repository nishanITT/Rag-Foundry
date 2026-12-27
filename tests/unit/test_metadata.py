import json
from pathlib import Path
import unittest

from app.indexing.json.chunk_metadata import validate_extracted_metadata, validate_metadata_schema


class MetadataTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[2]
        self.schema = json.loads((root / "config/chunk-metadata.example.json").read_text(encoding="utf-8"))

    def test_values_and_evidence(self):
        result = validate_extracted_metadata(self.schema, "India reported 12 cases in 2024.", {
            "reference_year": {"status": "present", "value": 2024, "evidence": ["in 2024"]},
            "geography_mentioned": {"status": "present", "value": ["India"], "evidence": ["India"]},
            "reporting_indicator": {"status": "ambiguous"},
        })
        self.assertEqual([item["status"] for item in result], ["present", "present", "ambiguous"])

    def test_invalid_evidence_and_type(self):
        result = validate_extracted_metadata(self.schema, "Year 2024", {
            "reference_year": {"status": "present", "value": True, "evidence": ["2024"]},
            "geography_mentioned": {"status": "present", "value": ["India"], "evidence": ["India"]},
        })
        self.assertEqual([item["status"] for item in result], ["invalid", "invalid", "missing"])

    def test_empty_and_duplicate_schema(self):
        self.assertEqual(validate_extracted_metadata({"version": 1, "fields": []}, "", {}), [])
        self.schema["fields"].append(self.schema["fields"][0])
        with self.assertRaises(ValueError):
            validate_metadata_schema(self.schema)

    def test_unconfigured_field_rejected(self):
        with self.assertRaises(ValueError):
            validate_extracted_metadata(self.schema, "", {"unexpected": {}})

