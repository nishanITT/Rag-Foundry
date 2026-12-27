"""Validate the collection's graph extraction contract."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class GraphSchema:
    entity_types: tuple[str, ...]
    relation_types: tuple[str, ...]
    descriptions: dict[str, str]
    paths: frozenset[tuple[str, str, str]]
    entity_properties: dict[str, tuple[dict[str, str], ...]]
    relation_properties: dict[str, tuple[dict[str, str], ...]]
    version: int


def _labels(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{field} must be a nonempty list")
    if any(not isinstance(label, str) or not label.strip() or label != label.strip() for label in value):
        raise ValueError(f"{field} must contain nonempty labels without surrounding whitespace")
    normalized = [label.replace(" ", "_").upper() for label in value]
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"{field} contains duplicate or conflicting labels")
    return tuple(value)


def _properties(value: Any, owners: tuple[str, ...]) -> dict[str, tuple[dict[str, str], ...]]:
    if not isinstance(value, dict) or not set(value).issubset(owners):
        raise ValueError("Property categories contain an unknown owner")
    result = {}
    for owner, properties in value.items():
        if not isinstance(properties, list):
            raise ValueError("Property categories must contain lists")
        names = set()
        for prop in properties:
            if not isinstance(prop, dict) or set(prop) != {"name", "type", "definition"}:
                raise ValueError("A property needs a name, type, and definition")
            if any(not isinstance(prop[key], str) or not prop[key].strip() for key in prop):
                raise ValueError("Property fields must be nonempty strings")
            if prop["type"] not in {"string", "integer", "number", "boolean", "date"}:
                raise ValueError("Unsupported property type")
            if prop["name"] in names:
                raise ValueError("Duplicate property name")
            names.add(prop["name"])
        result[owner] = tuple(dict(prop) for prop in properties)
    return result


def validate_graph_schema(data: dict[str, Any]) -> GraphSchema:
    required = {"version", "entity_types", "relation_types", "entity_descriptions", "validation_schema"}
    optional = {"property_categories", "relation_property_categories"}
    if not isinstance(data, dict) or not required <= data.keys() or data.keys() - required - optional:
        raise ValueError("Graph schema fields are missing or unknown")
    version = data["version"]
    if isinstance(version, bool) or not isinstance(version, int) or version <= 0:
        raise ValueError("Graph schema version must be positive")
    entities = _labels(data["entity_types"], "entity_types")
    relations = _labels(data["relation_types"], "relation_types")
    descriptions = data["entity_descriptions"]
    if not isinstance(descriptions, dict) or set(descriptions) != set(entities):
        raise ValueError("Every entity requires a definition")
    if any(not isinstance(value, str) or not value.strip() for value in descriptions.values()):
        raise ValueError("Entity definitions must be nonempty")
    mapping = data["validation_schema"]
    if not isinstance(mapping, dict):
        raise ValueError("Validation schema must be a mapping")
    paths = set()
    for source, edges in mapping.items():
        if source not in entities or not isinstance(edges, dict):
            raise ValueError("Invalid validation source")
        for relation, targets in edges.items():
            if relation not in relations or not isinstance(targets, list) or not targets:
                raise ValueError("Invalid validation relation or targets")
            if any(not isinstance(target, str) or target not in entities for target in targets):
                raise ValueError("Unknown validation target")
            paths.update((source, relation, target) for target in targets)
    if not paths:
        raise ValueError("Validation schema needs at least one directed path")
    return GraphSchema(entities, relations, dict(descriptions), frozenset(paths),
                       _properties(data.get("property_categories", {}), entities),
                       _properties(data.get("relation_property_categories", {}), relations), version)

