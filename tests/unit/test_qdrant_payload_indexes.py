from types import SimpleNamespace

from qdrant_client.models import PayloadSchemaType

from app.indexing.vector_store.qdrant_store import create_hnsw_collection


class QdrantClient:
    def __init__(self):
        self.created = False
        self.indexes = {}
        self.index_calls = []

    def collection_exists(self, _name):
        return self.created

    def create_collection(self, **kwargs):
        self.created = True
        self.collection_kwargs = kwargs

    def get_collection(self, _name):
        return SimpleNamespace(
            config=SimpleNamespace(params=SimpleNamespace(
                vectors={"dense": SimpleNamespace(size=2)},
                sparse_vectors={"lexical": object()},
            )),
            payload_schema=self.indexes,
        )

    def create_payload_index(self, **kwargs):
        self.index_calls.append(kwargs)
        self.indexes[kwargs["field_name"]] = SimpleNamespace(data_type=kwargs["field_schema"])


def test_collection_provisions_idempotent_keyword_scope_indexes():
    client = QdrantClient()

    create_hnsw_collection(client, "chunks", 2)
    create_hnsw_collection(client, "chunks", 2)

    assert [call["field_name"] for call in client.index_calls] == [
        "collection_id", "document_id", "revision_id",
    ]
    assert all(call["field_schema"] == PayloadSchemaType.KEYWORD for call in client.index_calls)
    assert all(call["wait"] is True for call in client.index_calls)
