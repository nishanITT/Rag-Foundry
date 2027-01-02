"""Split narrative text into reproducible character-based spans."""

from dataclasses import dataclass
import json
from uuid import NAMESPACE_URL, uuid5

from app.models.contracts import ParsedDocument, SourceLocation


@dataclass(frozen=True)
class TextSpan:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class NarrativeChunk:
    chunk_id: str
    text: str
    location: SourceLocation
    start: int
    end: int


def split_text(text: str, size: int = 512, overlap: int = 0) -> list[TextSpan]:
    """Split a narrative block while preserving offsets in the original text."""
    if size <= 0:
        raise ValueError("Chunk size must be positive")
    if overlap < 0 or overlap >= size:
        raise ValueError("Chunk overlap must be nonnegative and smaller than size")

    spans = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        spans.append(TextSpan(text=text[start:end], start=start, end=end))
        if end == len(text):
            break
        start = end - overlap
    return spans


def chunk_document(
    document: ParsedDocument,
    size: int = 512,
    overlap: int = 0,
    *,
    merge_blocks: bool = False,
) -> list[NarrativeChunk]:
    """Chunk narrative blocks in source order, optionally merging small adjacent same-page blocks."""
    if size <= 0:
        raise ValueError("Chunk size must be positive")
    if overlap < 0 or overlap >= size:
        raise ValueError("Chunk overlap must be nonnegative and smaller than size")

    def _make_chunk(block_id: str, location: SourceLocation, text: str, start: int, end: int) -> NarrativeChunk:
        identity = json.dumps(
            [document.collection_id, document.document_id, document.revision_id,
             block_id, start, end],
            ensure_ascii=False, separators=(",", ":"),
        )
        return NarrativeChunk(
            chunk_id=str(uuid5(NAMESPACE_URL, identity)), text=text,
            location=location, start=start, end=end,
        )

    chunks: list[NarrativeChunk] = []
    pending_text = ""
    pending_location: SourceLocation | None = None

    def _flush_pending() -> None:
        nonlocal pending_text, pending_location
        if pending_location is not None and pending_text:
            chunks.append(_make_chunk(
                pending_location.block_id, pending_location,
                pending_text, 0, len(pending_text),
            ))
        pending_text = ""
        pending_location = None

    for block in document.narrative:
        text = block.text
        if not text:
            continue
        if len(text) > size:
            _flush_pending()
            for span in split_text(text, size, overlap):
                chunks.append(_make_chunk(
                    block.location.block_id, block.location,
                    span.text, span.start, span.end,
                ))
            continue
        same_page = (
            merge_blocks
            and pending_location is not None
            and pending_location.page_number == block.location.page_number
            and pending_location.sheet == block.location.sheet
        )
        if same_page and len(pending_text) + 2 + len(text) <= size:
            pending_text = f"{pending_text}\n\n{text}"
        else:
            _flush_pending()
            pending_text = text
            pending_location = block.location
    _flush_pending()
    return chunks

