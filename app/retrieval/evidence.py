"""Typed source evidence returned by retrieval tools."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    kind: str
    collection_id: str
    document_id: str
    revision_id: str
    source: dict[str, Any]
    content: str
    score: float | None = None
