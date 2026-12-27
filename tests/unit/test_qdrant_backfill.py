from contextlib import contextmanager
from uuid import uuid4

from qdrant_client import QdrantClient, models

from app.core.settings import Settings
from app.indexing.vector_store.qdrant_store import create_hnsw_collection
from app.services.qdrant_backfill import backfill_named_collection


class Cursor:
    def __init__(self, rows):
        self.rows = rows
        self.query = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def execute(self, query):
        self.query = query

    def fetchall(self):
        assert "manifest.stage = 'vectors'" in self.query
        assert "job.status = 'published'" in self.query
        return self.rows


class Connection:
    def __init__(self, rows):
        self.rows = rows

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def cursor(self):
        return Cursor(self.rows)


class Encoder:
    def encode_documents(self, texts):
        return [models.SparseVector(indices=[1], values=[float(len(text))]) for text in texts]


def add_source_point(client, identifier, revision, text):
    client.upsert(collection_name="legacy", points=[models.PointStruct(
        id=identifier,
        vector=[0.2, 0.4],
        payload={"collection_id": "collection", "document_id": "document",
                 "revision_id": revision, "chunk_id": identifier, "text": text,
                 "source": {"block_id": "block"}, "start": 0, "end": len(text),
                 "metadata": {}},
    )], wait=True)


def test_backfill_copies_only_active_manifest_ids_and_verifies_named_vectors():
    client = QdrantClient(":memory:")
    client.create_collection("legacy", vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE))
    active_id, stale_id = str(uuid4()), str(uuid4())
    add_source_point(client, active_id, "active-revision", "active narrative")
    add_source_point(client, stale_id, "old-revision", "stale narrative")
    rows = [("collection", "document", "active-revision", [active_id], 1)]
    settings = Settings.load(environ={"EMBEDDING_DIMENSIONS": "2"})

    result = backfill_named_collection(
        connection_factory=lambda: Connection(rows), qdrant=client,
        source_collection="legacy", target_collection="staging-v2",
        settings=settings, batch_size=1, lexical_encoder=Encoder(),
    )

    assert result == {"active_revisions": 1, "active_chunks": 1, "copied_chunks": 1}
    points = client.retrieve("staging-v2", ids=[active_id, stale_id], with_payload=True, with_vectors=True)
    assert [point.id for point in points] == [active_id]
    assert set(points[0].vector) == {"dense", "lexical"}
    assert points[0].payload["revision_id"] == "active-revision"


def test_backfill_refuses_to_report_success_when_active_manifest_chunk_is_missing():
    client = QdrantClient(":memory:")
    client.create_collection("legacy", vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE))
    missing_id = str(uuid4())
    rows = [("collection", "document", "active-revision", [missing_id], 1)]
    settings = Settings.load(environ={"EMBEDDING_DIMENSIONS": "2"})

    try:
        backfill_named_collection(
            connection_factory=lambda: Connection(rows), qdrant=client,
            source_collection="legacy", target_collection="staging-v2",
            settings=settings, batch_size=2, lexical_encoder=Encoder(),
        )
    except RuntimeError as error:
        assert "missing 1 active manifest chunks" in str(error)
    else:
        raise AssertionError("Missing active vectors must block staging verification")


def test_backfill_rechecks_resumed_target_points_for_both_vectors():
    client = QdrantClient(":memory:")
    client.create_collection("legacy", vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE))
    active_id = str(uuid4())
    add_source_point(client, active_id, "active-revision", "active narrative")
    create_hnsw_collection(client, "staging-v2", 2)
    client.upsert(collection_name="staging-v2", points=[models.PointStruct(
        id=active_id,
        vector={"dense": [0.2, 0.4]},
        payload={"collection_id": "collection", "document_id": "document",
                 "revision_id": "active-revision", "chunk_id": active_id, "text": "active narrative"},
    )], wait=True)
    rows = [("collection", "document", "active-revision", [active_id], 1)]
    settings = Settings.load(environ={"EMBEDDING_DIMENSIONS": "2"})

    try:
        backfill_named_collection(
            connection_factory=lambda: Connection(rows), qdrant=client,
            source_collection="legacy", target_collection="staging-v2",
            settings=settings, batch_size=2, lexical_encoder=Encoder(),
        )
    except RuntimeError as error:
        assert "failed vector or active revision validation" in str(error)
    else:
        raise AssertionError("Existing staging points need both verified vectors")


def test_backfill_refuses_cutover_certification_if_active_manifest_changes():
    client = QdrantClient(":memory:")
    client.create_collection("legacy", vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE))
    active_id = str(uuid4())
    add_source_point(client, active_id, "active-revision", "active narrative")
    settings = Settings.load(environ={"EMBEDDING_DIMENSIONS": "2"})
    calls = 0

    def connection_factory():
        nonlocal calls
        calls += 1
        revision = "active-revision" if calls == 1 else "new-revision"
        return Connection([("collection", "document", revision, [active_id], 1)])

    try:
        backfill_named_collection(
            connection_factory=connection_factory, qdrant=client,
            source_collection="legacy", target_collection="staging-v2",
            settings=settings, batch_size=2, lexical_encoder=Encoder(),
        )
    except RuntimeError as error:
        assert "Active revisions changed" in str(error)
    else:
        raise AssertionError("Manifest changes must prevent a successful cutover report")
