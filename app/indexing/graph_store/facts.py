"""Validate extracted graph facts against a collection schema and source text."""

from dataclasses import dataclass
from datetime import date
import math
from typing import Any

from app.indexing.graph_store.schema import GraphSchema


@dataclass(frozen=True)
class GraphEntity:
    name: str
    entity_type: str
    properties: dict[str, Any]


@dataclass(frozen=True)
class GraphFact:
    source: GraphEntity
    relation: str
    target: GraphEntity
    properties: dict[str, Any]
    chunk_id: str
    evidence: str


def _valid_value(value: Any, kind: str) -> bool:
    if kind == "string":
        return isinstance(value, str) and bool(value.strip())
    if kind == "integer":
        return type(value) is int
    if kind == "number":
        return type(value) in (int, float) and math.isfinite(value)
    if kind == "boolean":
        return type(value) is bool
    if kind == "date" and isinstance(value, str):
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False
    return False


def _properties(values: dict[str, Any], allowed: tuple[dict[str, str], ...]) -> dict[str, Any]:
    definitions = {entry["name"]: entry["type"] for entry in allowed}
    return {name: value for name, value in values.items()
            if name in definitions and _valid_value(value, definitions[name])}


def validate_fact(fact: GraphFact, schema: GraphSchema, chunk_text: str) -> GraphFact:
    """Reject unsupported paths or evidence and retain permitted typed properties."""
    if (fact.source.entity_type, fact.relation, fact.target.entity_type) not in schema.paths:
        raise ValueError("Graph fact is outside the directed validation schema")
    if not fact.source.name.strip() or not fact.target.name.strip():
        raise ValueError("Graph entities require names")
    if not fact.chunk_id or not fact.evidence.strip() or fact.evidence not in chunk_text:
        raise ValueError("Graph fact requires evidence from its source chunk")
    source = GraphEntity(fact.source.name, fact.source.entity_type,
                         _properties(fact.source.properties, schema.entity_properties.get(fact.source.entity_type, ())))
    target = GraphEntity(fact.target.name, fact.target.entity_type,
                         _properties(fact.target.properties, schema.entity_properties.get(fact.target.entity_type, ())))
    return GraphFact(source, fact.relation, target,
                     _properties(fact.properties, schema.relation_properties.get(fact.relation, ())),
                     fact.chunk_id, fact.evidence)

