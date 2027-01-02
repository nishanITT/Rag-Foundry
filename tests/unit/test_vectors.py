from types import SimpleNamespace
from dataclasses import replace
import unittest

from app.models.contracts import NarrativeBlock, ParsedDocument, SourceLocation
from app.indexing.chunking.chunker import chunk_document
from app.indexing.vector_store.embedding_client import EmbeddedChunk
from app.indexing.vector_store.qdrant_store import upsert_vectors


class FakeQdrant:
    def __init__(self, size=2):
        self.size = size
        self.calls = []

    def get_collection(self, **kwargs):
        return SimpleNamespace(config=SimpleNamespace(params=SimpleNamespace(
            vectors={"dense": SimpleNamespace(size=self.size)}, sparse_vectors={"lexical": object()})))

    def upsert(self, **kwargs):
        self.calls.append(kwargs)

    def retrieve(self, **kwargs):
        return [SimpleNamespace(id=point["id"], payload=point["payload"]) for point in self.calls[-1]["points"]]


class VectorTests(unittest.TestCase):
    def setUp(self):
        self.document = ParsedDocument("c", "d", "r", (NarrativeBlock("Hello", SourceLocation("b", page_number=1)),), ())
        self.chunk = chunk_document(self.document)[0]
        self.embedded = [EmbeddedChunk(self.chunk, (0.1, 0.2))]
        self.metadata = {self.chunk.chunk_id: [
            {"field": "year", "status": "present", "value": 2024},
            {"field": "private", "status": "present", "value": "excluded"},
            {"field": "missing", "status": "missing", "value": None},
        ]}
        self.client = FakeQdrant()
        self.sparse_vectors = {self.chunk.chunk_id: SimpleNamespace(indices=[1], values=[0.5])}

    def test_upsert_scoped_narrative_and_filterable_metadata(self):
        ids = upsert_vectors(self.client, "vectors", self.document, self.embedded, self.metadata,
                             {"year", "missing"}, 2, dict, self.sparse_vectors)
        point = self.client.calls[0]["points"][0]
        self.assertEqual(ids, [self.chunk.chunk_id])
        self.assertEqual(point["payload"]["metadata"], {"year": 2024})
        self.assertEqual(point["payload"]["revision_id"], "r")
        self.assertEqual(point["payload"]["source"]["page_number"], 1)
        self.assertTrue(self.client.calls[0]["wait"])

    def test_mismatched_dimensions_prevent_write(self):
        self.client.size = 3
        with self.assertRaises(ValueError):
            upsert_vectors(self.client, "vectors", self.document, self.embedded, self.metadata,
                           set(), 2, dict, self.sparse_vectors)
        self.assertEqual(self.client.calls, [])

    def test_confidential_scope_is_stored_in_vector_payload(self):
        document = replace(self.document, data_scope="confidential")
        upsert_vectors(self.client, "vectors", document, self.embedded, self.metadata,
                       set(), 2, dict, self.sparse_vectors)
        self.assertEqual(self.client.calls[0]["points"][0]["payload"]["data_scope"], "confidential")

    def test_empty_document_skips_store(self):
        self.assertEqual(upsert_vectors(self.client, "vectors", self.document, [], {}, set(), 2, dict), [])
        self.assertEqual(self.client.calls, [])

    def test_missing_readback_fails(self):
        self.client.retrieve = lambda **kwargs: []
        with self.assertRaises(RuntimeError):
            upsert_vectors(self.client, "vectors", self.document, self.embedded, self.metadata,
                           set(), 2, dict, self.sparse_vectors)

