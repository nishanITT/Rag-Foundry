"""Build revision-scoped Qdrant points from validated narrative embeddings."""

from dataclasses import asdict
import math
from typing import Any, Callable
from uuid import UUID

from app.models.contracts import ParsedDocument
from app.indexing.vector_store.embedding_client import EmbeddedChunk


def create_hnsw_collection(client: Any, collection_name: str, dimensions: int,
                           hnsw_m: int = 16, hnsw_ef_construct: int = 100) -> None:
    """Create a named-vector collection with HNSW when it does not exist."""
    from qdrant_client.models import (
        Distance, HnswConfigDiff, Modifier, PayloadSchemaType, SparseVectorParams, VectorParams,
    )

    if not collection_name or dimensions <= 0 or hnsw_m <= 0 or hnsw_ef_construct <= 0:
        raise ValueError("Collection name and positive vector and HNSW settings are required")
    if client.collection_exists(collection_name):
        collection = client.get_collection(collection_name)
        vectors = collection.config.params.vectors
        sparse_vectors = collection.config.params.sparse_vectors
        if (not isinstance(vectors, dict) or "dense" not in vectors or vectors["dense"].size != dimensions
                or not isinstance(sparse_vectors, dict) or "lexical" not in sparse_vectors):
            raise ValueError("Qdrant collection must have compatible named dense and lexical vectors")
    else:
        client.create_collection(
            collection_name=collection_name,
            vectors_config={"dense": VectorParams(size=dimensions, distance=Distance.COSINE)},
            sparse_vectors_config={"lexical": SparseVectorParams(modifier=Modifier.IDF)},
            hnsw_config=HnswConfigDiff(m=hnsw_m, ef_construct=hnsw_ef_construct),
        )
    indexed_fields = client.get_collection(collection_name).payload_schema or {}
    for field_name in ("collection_id", "document_id", "revision_id"):
        existing = indexed_fields.get(field_name)
        if existing is not None and existing.data_type != PayloadSchemaType.KEYWORD:
            raise ValueError(f"Qdrant scope index {field_name} must use keyword type")
        if existing is None:
            client.create_payload_index(
                collection_name=collection_name,
                field_name=field_name,
                field_schema=PayloadSchemaType.KEYWORD,
                wait=True,
            )


def delete_revision(client: Any, collection_name: str, collection_id: str,
                    document_id: str, revision_id: str) -> None:
    """Idempotently delete points for one document revision only."""
    from qdrant_client.models import FieldCondition, Filter, MatchValue

    client.delete(
        collection_name=collection_name,
        points_selector=Filter(must=[
            FieldCondition(key="collection_id", match=MatchValue(value=collection_id)),
            FieldCondition(key="document_id", match=MatchValue(value=document_id)),
            FieldCondition(key="revision_id", match=MatchValue(value=revision_id)),
        ]),
        wait=True,
    )


def upsert_vectors(
    client: Any,
    collection_name: str,
    document: ParsedDocument,
    embedded: list[EmbeddedChunk],
    metadata: dict[str, list[dict[str, Any]]],
    filterable_fields: set[str],
    dimensions: int,
    point_factory: Callable[..., Any] | None = None,
    sparse_vectors: dict[str, Any] | None = None,
) -> list[str]:
    """Write validated narrative points and return their expected IDs."""
    if not collection_name or dimensions <= 0:
        raise ValueError("Collection name and positive dimensions are required")
    if not embedded:
        return []
    ids = [item.chunk.chunk_id for item in embedded]
    if (len(ids) != len(set(ids)) or set(metadata) != set(ids)
            or sparse_vectors is None or set(sparse_vectors) != set(ids)):
        raise ValueError("Every unique chunk requires metadata and a lexical vector")
    for item in embedded:
        try:
            UUID(item.chunk.chunk_id)
        except ValueError as exc:
            raise ValueError("Chunk ID must be a UUID") from exc
        if len(item.vector) != dimensions or any(not math.isfinite(value) for value in item.vector):
            raise ValueError("Invalid vector dimensions or values")
    collection = client.get_collection(collection_name=collection_name)
    vectors = collection.config.params.vectors
    if not isinstance(vectors, dict) or "dense" not in vectors or vectors["dense"].size != dimensions:
        raise ValueError("Qdrant collection dimensions do not match configured embeddings")
    if point_factory is None:
        from qdrant_client.models import PointStruct
        point_factory = PointStruct
    points = []
    for item in embedded:
        chunk = item.chunk
        values = {}
        for result in metadata[chunk.chunk_id]:
            name = result["field"]
            if name in filterable_fields and result["status"] == "present":
                if name in values:
                    raise ValueError("Duplicate metadata field")
                values[name] = result["value"]
        payload = {
            "collection_id": document.collection_id,
            "data_scope": document.data_scope,
            "document_id": document.document_id,
            "revision_id": document.revision_id,
            "chunk_id": chunk.chunk_id,
            "text": chunk.text,
            "source": asdict(chunk.location),
            "start": chunk.start,
            "end": chunk.end,
            "metadata": values,
        }
        from qdrant_client.models import SparseVector
        sparse = sparse_vectors[chunk.chunk_id]
        points.append(point_factory(
            id=chunk.chunk_id,
            vector={"dense": list(item.vector),
                    "lexical": SparseVector(indices=list(sparse.indices), values=list(sparse.values))},
            payload=payload,
        ))
    client.upsert(collection_name=collection_name, points=points, wait=True)
    stored = client.retrieve(collection_name=collection_name, ids=ids, with_payload=True, with_vectors=False)
    if {str(point.id) for point in stored} != set(ids):
        raise RuntimeError("Qdrant read-back did not return all expected chunks")
    for point in stored:
        payload = point.payload or {}
        if (payload.get("collection_id"), payload.get("document_id"), payload.get("revision_id")) != (
            document.collection_id, document.document_id, document.revision_id
        ):
            raise RuntimeError("Qdrant read-back returned an unexpected document scope")
    return ids



