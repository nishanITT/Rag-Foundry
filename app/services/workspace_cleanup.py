"""Coordinate retryable workspace deletion across document stores."""

from pathlib import Path
from uuid import UUID

from app.services import workspace_store


def delete_workspace(
    collection_id, *, workspace_collection_id, connection_factory, repository,
    values, qdrant, neo4j_driver, upload_directory: Path,
) -> bool:
    """Keep the deletion marker until cleanup succeeds across all stores."""
    if collection_id == workspace_collection_id:
        raise ValueError("The default workspace cannot be deleted")
    from app.indexing.graph_store.neo4j_store import delete_revision as delete_graph_revision
    from app.indexing.vector_store.qdrant_store import delete_revision as delete_vector_revision

    with repository.storage_guard():
        with connection_factory() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SELECT deleting FROM workspaces WHERE collection_id = %s FOR UPDATE", (collection_id,))
            if cursor.fetchone() is None:
                return False
            cursor.execute(
                "SELECT 1 FROM ingestion_jobs WHERE collection_id = %s "
                "AND status IN ('queued', 'running', 'waiting_for_schema_review') LIMIT 1",
                (collection_id,),
            )
            if cursor.fetchone() is not None:
                raise RuntimeError("Workspace has active ingestion jobs")
            cursor.execute("UPDATE workspaces SET deleting = TRUE WHERE collection_id = %s", (collection_id,))
            cursor.execute("SELECT DISTINCT document_id::text, revision_id::text, source_path FROM ingestion_jobs WHERE collection_id = %s", (collection_id,))
            revisions = cursor.fetchall()

        if revisions and not (values.get("QDRANT_URL") and values.get("QDRANT_COLLECTION") and all(
            values.get(name) for name in ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD", "NEO4J_DATABASE")
        )):
            raise RuntimeError("Both vector and graph stores must be configured for cleanup")
        for document_id, revision_id, _ in revisions:
            delete_vector_revision(qdrant, values["QDRANT_COLLECTION"], collection_id, document_id, revision_id)
            delete_graph_revision(neo4j_driver, values["NEO4J_DATABASE"], collection_id, document_id, revision_id)

        uploads_root = Path(upload_directory).resolve()
        source_paths = {Path(row[2]).resolve() for row in revisions if row[2]}
        if source_paths:
            with connection_factory() as connection, connection.cursor() as cursor:
                cursor.execute("SELECT DISTINCT source_path FROM ingestion_jobs WHERE collection_id <> %s", (collection_id,))
                retained_paths = {Path(row[0]).resolve() for row in cursor.fetchall() if row[0]}
            for source_path in source_paths:
                if not source_path.is_relative_to(uploads_root):
                    raise RuntimeError("Workspace source path is outside the upload directory")
            for source_path in source_paths - retained_paths:
                source_path.unlink(missing_ok=True)

        for document_id in {row[0] for row in revisions}:
            repository.delete_document_records(collection_id, UUID(document_id))
        with connection_factory() as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM eval_runs WHERE collection_id = %s", (collection_id,))
            cursor.execute("DELETE FROM retrieval_config_drafts WHERE collection_id = %s", (collection_id,))
            cursor.execute("DELETE FROM retrieval_config_versions WHERE collection_id = %s", (collection_id,))
            cursor.execute("DELETE FROM workspace_graph_schemas WHERE collection_id = %s", (collection_id,))
            return workspace_store.delete_workspace(connection, collection_id)
