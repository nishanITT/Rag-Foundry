"""Generate and validate embeddings for narrative chunks."""

from dataclasses import dataclass
import math
from typing import Any

from app.indexing.chunking.chunker import NarrativeChunk


@dataclass(frozen=True)
class EmbeddedChunk:
    chunk: NarrativeChunk
    vector: tuple[float, ...]


def embed_chunks(
    client: Any,
    chunks: list[NarrativeChunk],
    model: str,
    dimensions: int,
    batch_size: int,
) -> list[EmbeddedChunk]:
    """Return vectors in input order after verifying every provider response."""
    if not model or dimensions <= 0 or batch_size <= 0:
        raise ValueError("Embedding model, positive dimensions and batch size are required")
    if len({chunk.chunk_id for chunk in chunks}) != len(chunks):
        raise ValueError("Chunk IDs must be unique")
    if any(not chunk.text.strip() for chunk in chunks):
        raise ValueError("Embedding input cannot be empty")

    embedded = []
    for offset in range(0, len(chunks), batch_size):
        batch = chunks[offset:offset + batch_size]
        response = client.embeddings.create(
            model=model,
            input=[chunk.text for chunk in batch],
            dimensions=dimensions,
            encoding_format="float",
        )
        items = response.data
        indexes = [item.index for item in items]
        if len(items) != len(batch) or set(indexes) != set(range(len(batch))):
            raise RuntimeError("Embedding response indexes do not match the input batch")
        for item in sorted(items, key=lambda entry: entry.index):
            vector = item.embedding
            if len(vector) != dimensions or any(
                type(value) not in (int, float) or not math.isfinite(value) for value in vector
            ):
                raise RuntimeError("Embedding response has an invalid vector")
            embedded.append(EmbeddedChunk(batch[item.index], tuple(float(value) for value in vector)))
    return embedded

