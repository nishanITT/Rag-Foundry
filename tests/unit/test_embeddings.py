from types import SimpleNamespace
import unittest

from app.models.contracts import SourceLocation
from app.indexing.chunking.chunker import NarrativeChunk
from app.indexing.vector_store.embedding_client import embed_chunks


class FakeEmbeddings:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        data = [SimpleNamespace(index=i, embedding=[float(i), 1.0]) for i in range(len(kwargs["input"]))]
        return SimpleNamespace(data=list(reversed(data)))


class EmbeddingTests(unittest.TestCase):
    def setUp(self):
        self.chunks = [NarrativeChunk(str(i), f"text {i}", SourceLocation(str(i)), 0, 6) for i in range(3)]
        self.embeddings = FakeEmbeddings()
        self.client = SimpleNamespace(embeddings=self.embeddings)

    def test_batches_preserve_input_order_and_configuration(self):
        result = embed_chunks(self.client, self.chunks, "text-embedding-3-large", 2, 2)
        self.assertEqual([item.chunk.chunk_id for item in result], ["0", "1", "2"])
        self.assertEqual(result[1].vector, (1.0, 1.0))
        self.assertEqual(len(self.embeddings.calls), 2)
        self.assertEqual(self.embeddings.calls[0]["model"], "text-embedding-3-large")
        self.assertEqual(self.embeddings.calls[0]["dimensions"], 2)

    def test_empty_input_does_not_call_provider(self):
        self.assertEqual(embed_chunks(self.client, [], "model", 2, 1), [])
        self.assertEqual(self.embeddings.calls, [])

    def test_bad_provider_result_fails(self):
        self.embeddings.create = lambda **kwargs: SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[float("nan")])])
        with self.assertRaises(RuntimeError):
            embed_chunks(self.client, self.chunks[:1], "model", 1, 1)
        self.embeddings.create = lambda **kwargs: SimpleNamespace(data=[])
        with self.assertRaises(RuntimeError):
            embed_chunks(self.client, self.chunks[:1], "model", 2, 1)

    def test_duplicate_chunks_fail_before_provider_call(self):
        with self.assertRaises(ValueError):
            embed_chunks(self.client, [self.chunks[0], self.chunks[0]], "model", 2, 2)
        self.assertEqual(self.embeddings.calls, [])

