import json
from pathlib import Path

from app.indexing.graph_store.llamaindex_extractor import build_extractor
from llama_index.core.llms import MockLLM


def test_schema_compiles_to_directed_llamaindex_constraints():
    schema = json.loads((Path(__file__).resolve().parents[2] / "config/graph-schema.example.json").read_text())
    result = build_extractor(schema, "llm", extractor_factory=dict, prompt_factory=str)
    assert result["kg_validation_schema"] == [("INDICATOR", "REPORTED_IN", "PUBLICATION")]
    assert result["strict"] is False
    assert result["raise_on_error"] is True
    assert "A named measure" in result["extract_prompt"]
    assert result["possible_entity_props"][0][0] == "edition"


def test_properties_can_be_omitted():
    schema = json.loads((Path(__file__).resolve().parents[2] / "config/graph-schema.example.json").read_text())
    schema.pop("property_categories")
    schema.pop("relation_property_categories")
    result = build_extractor(schema, "llm", extractor_factory=dict, prompt_factory=str)
    assert result["possible_entity_props"] is None
    assert result["possible_relation_props"] is None


def test_real_llamaindex_extractor_accepts_schema():
    schema = json.loads((Path(__file__).resolve().parents[2] / "config/graph-schema.example.json").read_text())
    extractor = build_extractor(schema, MockLLM())
    assert extractor.kg_validation_schema["relationships"] == [("INDICATOR", "REPORTED_IN", "PUBLICATION")]
    assert extractor.strict is False

