from types import SimpleNamespace

import numpy as np
from qdrant_client import QdrantClient, models

from app.models.contracts import NarrativeBlock, ParsedDocument, SourceLocation
from app.indexing.chunking.chunker import chunk_document
from app.indexing.vector_store.embedding_client import EmbeddedChunk
from app.indexing.vector_store.qdrant_store import create_hnsw_collection, upsert_vectors
from app.retrieval.qdrant_search import dense_search, hybrid_search, lexical_search
from app.retrieval.scope import RequestScope, RevisionScope


def test_actual_qdrant_client_upsert_and_readback():
    client = QdrantClient(":memory:")
    create_hnsw_collection(client, "vectors", 2)
    document = ParsedDocument("c", "d", "r", (NarrativeBlock("Source text", SourceLocation("b", page_number=1)),), ())
    chunk = chunk_document(document)[0]
    metadata = {chunk.chunk_id: [{"field": "year", "status": "present", "value": 2024}]}
    sparse = {chunk.chunk_id: models.SparseVector(indices=[1, 5], values=[0.3, 0.7])}
    ids = upsert_vectors(client, "vectors", document, [EmbeddedChunk(chunk, (0.2, 0.3))], metadata, {"year"}, 2, sparse_vectors=sparse)
    upsert_vectors(client, "vectors", document, [EmbeddedChunk(chunk, (0.2, 0.3))], metadata, {"year"}, 2, sparse_vectors=sparse)
    assert client.count("vectors", exact=True).count == 1
    point = client.retrieve("vectors", ids=ids, with_payload=True)[0]
    assert point.payload["metadata"]["year"] == 2024
    assert point.payload["source"]["page_number"] == 1


def test_hnsw_collection_uses_named_dense_vector():
    client = QdrantClient(":memory:")
    create_hnsw_collection(client, "vectors", 2)
    collection = client.get_collection("vectors")
    assert collection.config.params.vectors["dense"].size == 2
    create_hnsw_collection(client, "vectors", 2)
    try:
        create_hnsw_collection(client, "vectors", 3)
    except ValueError:
        pass
    else:
        raise AssertionError("Incompatible existing collection must be rejected")


def test_dense_and_rrf_search_preserve_exact_revision_scope():
    client = QdrantClient(":memory:")
    create_hnsw_collection(client, "vectors", 2)
    document = ParsedDocument("c", "d", "r", (NarrativeBlock("printer reliability", SourceLocation("b")),), ())
    chunk = chunk_document(document)[0]
    metadata = {chunk.chunk_id: []}
    sparse = {chunk.chunk_id: models.SparseVector(indices=[3, 8], values=[0.9, 0.2])}
    upsert_vectors(client, "vectors", document, [EmbeddedChunk(chunk, (1.0, 0.0))], metadata, set(), 2,
                   sparse_vectors=sparse)
    scope = RequestScope("user", "workspace", (RevisionScope("c", "d", "r"),))
    dense = dense_search(client, "vectors", [1.0, 0.0], scope, 3)
    hybrid = hybrid_search(client, "vectors", [1.0, 0.0], sparse[chunk.chunk_id], scope, 3)
    assert [item.evidence_id for item in dense] == [chunk.chunk_id]
    assert [item.evidence_id for item in hybrid] == [chunk.chunk_id]
    empty = RequestScope("user", "workspace", ())
    assert dense_search(client, "vectors", [1.0, 0.0], empty, 3) == []


def test_sparse_search_accepts_fastembed_numpy_vectors():
    class Client:
        def query_points(self, **_kwargs):
            return SimpleNamespace(points=[])

    sparse = SimpleNamespace(indices=np.array([2, 7]), values=np.array([0.6, 0.4]))
    scope = RequestScope("user", "workspace", (RevisionScope("c", "d", "r"),))

    assert lexical_search(Client(), "vectors", sparse, scope, 3) == []
    assert hybrid_search(Client(), "vectors", [1.0, 0.0], sparse, scope, 3) == []

