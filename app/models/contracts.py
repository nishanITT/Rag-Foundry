"""Parser-independent document representations for ingestion."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SourceLocation:
    block_id: str
    page_number: int | None = None
    section: str | None = None
    sheet: str | None = None
    cell_range: str | None = None

    def __post_init__(self):
        if not self.block_id:
            raise ValueError("A source block identifier is required")
        if self.page_number is not None and self.page_number < 1:
            raise ValueError("Page numbers are one-based")


@dataclass(frozen=True)
class NarrativeBlock:
    text: str
    location: SourceLocation


@dataclass(frozen=True)
class StructuredTable:
    location: SourceLocation
    rows: tuple[tuple[Any, ...], ...]
    origin: str
    title: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if self.origin not in {"document_table", "worksheet", "chart"}:
            raise ValueError("Unsupported structured data origin")


@dataclass(frozen=True)
class DocumentDiagnostic:
    code: str
    message: str
    location: SourceLocation | None = None


@dataclass(frozen=True)
class ParsedDocument:
    collection_id: str
    document_id: str
    revision_id: str
    narrative: tuple[NarrativeBlock, ...]
    tables: tuple[StructuredTable, ...]
    diagnostics: tuple[DocumentDiagnostic, ...] = ()
    data_scope: str = "shared"

    def __post_init__(self):
        if not all((self.collection_id, self.document_id, self.revision_id)):
            raise ValueError("Collection, document, and revision identities are required")
        if not isinstance(self.data_scope, str) or self.data_scope not in {"shared", "confidential"}:
            raise ValueError("Document data scope must be shared or confidential")
        block_ids = [block.location.block_id for block in self.narrative]
        if len(block_ids) != len(set(block_ids)):
            raise ValueError("Narrative block identifiers must be unique")

