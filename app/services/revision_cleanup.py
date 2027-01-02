"""Host-driven, durable cleanup for failed inactive document revisions."""

from typing import Any, Callable
from uuid import uuid4


class RevisionCleanupRunner:
    """Process one queued cleanup using explicitly supplied store adapters."""

    def __init__(self, repository: Any, cleanup_revision: Callable[[dict[str, Any]], None],
                 worker_id: str | None = None):
        self._repository = repository
        self._cleanup_revision = cleanup_revision
        self._worker_id = worker_id or str(uuid4())

    def run_once(self) -> bool:
        cleanup = self._repository.claim_cleanup(self._worker_id)
        if cleanup is None:
            return False
        try:
            self._cleanup_revision(cleanup)
        except Exception as error:
            self._repository.fail_cleanup(cleanup, self._worker_id, type(error).__name__)
        else:
            self._repository.complete_cleanup(cleanup, self._worker_id)
        return True


def build_store_cleanup(postgres: Any, qdrant: Any | None, qdrant_collection: str,
                        neo4j_driver: Any | None, neo4j_database: str) -> Callable[[dict[str, Any]], None]:
    """Compose idempotent revision-filtered cleanup for the three data stores."""
    from app.indexing.graph_store.neo4j_store import delete_revision as delete_graph_revision
    from app.indexing.json.postgres_table_store import delete_revision_tables
    from app.indexing.vector_store.qdrant_store import delete_revision as delete_vector_revision

    def cleanup(revision: dict[str, Any]) -> None:
        collection_id = revision["collection_id"]
        document_id = str(revision["document_id"])
        revision_id = str(revision["revision_id"])
        # PostgreSQL performs the active-revision check before any external-store delete.
        delete_revision_tables(postgres, collection_id, document_id, revision_id)
        if qdrant is not None:
            delete_vector_revision(qdrant, qdrant_collection, collection_id, document_id, revision_id)
        if neo4j_driver is not None:
            delete_graph_revision(neo4j_driver, neo4j_database, collection_id, document_id, revision_id)

    return cleanup
