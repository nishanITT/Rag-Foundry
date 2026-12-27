"""Validate the store outcomes required before activating an ingestion revision."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class StageManifest:
    stage: str
    outcome: str
    output_ids: tuple[str, ...]

    @property
    def output_count(self) -> int:
        return len(self.output_ids)


_REQUIRED_STAGES = ("tables", "vectors", "graph")


def _manifest(stage: str, result: Any) -> StageManifest:
    if isinstance(result, (list, tuple)):
        ids = _identifiers(stage, result)
        if len(ids) != len(set(ids)):
            raise ValueError(f"{stage} returned duplicate output identifiers")
        return StageManifest(stage, "complete" if ids else "empty", ids)
    if isinstance(result, dict) and result.get("status") == "empty" and result.get("count") == 0:
        return StageManifest(stage, "empty", ())
    if isinstance(result, dict) and result.get("status") == "complete":
        identifiers = result.get("ids")
        if not isinstance(identifiers, list):
            raise ValueError(f"{stage} complete result requires an ids list")
        ids = _identifiers(stage, identifiers)
        if result.get("count") != len(ids):
            raise ValueError(f"{stage} result count does not match its output IDs")
        if len(ids) != len(set(ids)):
            raise ValueError(f"{stage} returned duplicate output identifiers")
        return StageManifest(stage, "complete" if ids else "empty", ids)
    raise ValueError(f"{stage} has no valid complete or empty outcome")


def _identifiers(stage: str, values: list[Any] | tuple[Any, ...]) -> tuple[str, ...]:
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError(f"{stage} output identifiers must be nonempty strings")
    return tuple(values)


def manifests_from_state(state: dict[str, Any]) -> tuple[StageManifest, ...]:
    """Require table, vector, and graph outcomes before revision publication."""
    keys = {"tables": "table_result", "vectors": "vector_result", "graph": "graph_result"}
    manifests = tuple(_manifest(stage, state.get(keys[stage])) for stage in _REQUIRED_STAGES)
    return manifests
