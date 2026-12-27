"""Validate user-defined metadata and evidence returned by an extractor."""

from datetime import date
import math
from typing import Any


RESERVED_NAMES = frozenset({
    "collection_id", "document_id", "revision_id", "chunk_id", "source_hash",
    "page_number", "source_file", "table_id", "embedding", "text",
})
FIELD_TYPES = frozenset({"string", "integer", "number", "boolean", "date", "enum"})


def validate_metadata_schema(schema: Any) -> dict[str, Any]:
    if not isinstance(schema, dict) or set(schema) != {"version", "fields"}:
        raise ValueError("Metadata schema needs version and fields")
    if type(schema["version"]) is not int or schema["version"] < 1:
        raise ValueError("Metadata version must be a positive integer")
    if not isinstance(schema["fields"], list):
        raise ValueError("Metadata fields must be a list")
    names = set()
    for field in schema["fields"]:
        required = {"name", "type", "cardinality", "definition", "extraction_rule", "required", "filterable"}
        if not isinstance(field, dict) or not required <= field.keys() or field.keys() - required - {"values"}:
            raise ValueError("Invalid metadata field definition")
        name = field["name"]
        if not isinstance(name, str) or not name or not name.isidentifier() or name in RESERVED_NAMES or name in names:
            raise ValueError("Metadata field name is invalid, reserved, or duplicated")
        names.add(name)
        if field["type"] not in FIELD_TYPES or field["cardinality"] not in {"one", "many"}:
            raise ValueError("Invalid metadata type or cardinality")
        if any(not isinstance(field[key], str) or not field[key].strip() for key in ("definition", "extraction_rule")):
            raise ValueError("Metadata fields require a definition and extraction rule")
        if any(type(field[key]) is not bool for key in ("required", "filterable")):
            raise ValueError("Metadata flags must be booleans")
        if field["type"] == "enum":
            options = field.get("values")
            if not isinstance(options, list) or not options or any(not isinstance(option, str) or not option for option in options):
                raise ValueError("Enum fields require string values")
            if len(set(options)) != len(options):
                raise ValueError("Enum values must be unique")
        elif "values" in field:
            raise ValueError("Values are only supported for enum fields")
    return schema


def _valid_scalar(value: Any, field: dict[str, Any]) -> bool:
    kind = field["type"]
    if kind == "string":
        return isinstance(value, str) and bool(value.strip())
    if kind == "integer":
        return type(value) is int
    if kind == "number":
        return type(value) in (int, float) and math.isfinite(value)
    if kind == "boolean":
        return type(value) is bool
    if kind == "enum":
        return isinstance(value, str) and value in field["values"]
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def validate_extracted_metadata(schema: dict[str, Any], text: str, extracted: Any) -> list[dict[str, Any]]:
    """Return a result for each configured field with source-checked evidence."""
    validate_metadata_schema(schema)
    if not isinstance(extracted, dict):
        raise ValueError("Extracted metadata must be an object")
    fields = {field["name"]: field for field in schema["fields"]}
    if set(extracted) - fields.keys():
        raise ValueError("Extraction returned an unconfigured field")
    results = []
    for name, field in fields.items():
        item = extracted.get(name)
        if item is None:
            results.append({"field": name, "status": "missing", "value": None, "evidence": []})
            continue
        if not isinstance(item, dict) or item.get("status") not in {"present", "missing", "ambiguous"}:
            results.append({"field": name, "status": "invalid", "value": None, "evidence": []})
            continue
        if item["status"] != "present":
            results.append({"field": name, "status": item["status"], "value": None, "evidence": []})
            continue
        evidence = item.get("evidence")
        value = item.get("value")
        values = value if field["cardinality"] == "many" and isinstance(value, list) else [value]
        valid_cardinality = field["cardinality"] == "one" or isinstance(value, list) and bool(value)
        valid_evidence = isinstance(evidence, list) and bool(evidence) and all(
            isinstance(quote, str) and bool(quote.strip()) and quote in text for quote in evidence
        )
        valid = valid_cardinality and valid_evidence and all(_valid_scalar(entry, field) for entry in values)
        results.append({"field": name, "status": "present" if valid else "invalid",
                        "value": value if valid else None, "evidence": evidence if valid else []})
    return results

