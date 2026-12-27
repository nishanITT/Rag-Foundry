import json
from pathlib import Path
import pytest

from app.indexing.graph_store.facts import GraphEntity, GraphFact, validate_fact
from app.indexing.graph_store.schema import validate_graph_schema


def test_fact_checks_direction_evidence_and_property_owner():
    data = json.loads((Path(__file__).resolve().parents[2] / "config/graph-schema.example.json").read_text())
    schema = validate_graph_schema(data)
    source = GraphEntity("Mortality", "Indicator", {"edition": "incorrect owner"})
    target = GraphEntity("Report", "Publication", {"edition": "2024", "other": "x"})
    fact = GraphFact(source, "REPORTED_IN", target, {"reporting_note": "provisional", "bad": 2}, "chunk", "Mortality in Report")
    result = validate_fact(fact, schema, "Mortality in Report is provisional")
    assert result.source.properties == {}
    assert result.target.properties == {"edition": "2024"}
    assert result.properties == {"reporting_note": "provisional"}
    with pytest.raises(ValueError):
        validate_fact(GraphFact(target, fact.relation, source, {}, "chunk", fact.evidence), schema, fact.evidence)
    with pytest.raises(ValueError):
        validate_fact(fact, schema, "another source")

