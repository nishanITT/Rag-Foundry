"""PostgreSQL persistence for submitted ingestion jobs."""

import json
import hashlib
from contextlib import contextmanager
from typing import Any, Callable
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL

from app.services.revision_manifest import manifests_from_state


class JobRepository:
    """Store job state and return active duplicate submissions idempotently."""

    def __init__(self, connection_factory: Callable[[], Any]):
        self._connection_factory = connection_factory

    @contextmanager
    def storage_guard(self):
        """Serialize source-file registration and workspace cleanup across processes."""
        with self._connection_factory() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", ("rag-foundry-source-storage",))
                try:
                    yield
                finally:
                    cursor.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", ("rag-foundry-source-storage",))

    def submit(
        self,
        *,
        collection_id: str,
        data_scope: str = "shared",
        source_hash: str,
        original_filename: str,
        source_path: str,
        settings_snapshot: dict[str, Any],
        metadata_schema: dict[str, Any] | None,
        graph_schema: dict[str, Any] | None,
    ) -> tuple[UUID, bool]:
        job_id = uuid4()
        if data_scope not in {"shared", "confidential"}:
            raise ValueError("Data scope must be shared or confidential")
        document_key = json.dumps([collection_id, data_scope, original_filename.strip().casefold()], ensure_ascii=False)
        document_id = uuid5(NAMESPACE_URL, "rag-foundry:" + document_key)
        revision_id = uuid4()
        fingerprint_input = json.dumps(
            [collection_id, data_scope, str(document_id), source_hash, settings_snapshot, metadata_schema, graph_schema],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        job_fingerprint = hashlib.sha256(fingerprint_input.encode("utf-8")).hexdigest()
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute("SELECT 1 FROM workspaces WHERE collection_id = %s AND NOT deleting FOR SHARE", (collection_id,))
                if cursor.fetchone() is None:
                    raise ValueError("Workspace is unavailable or being deleted")
                cursor.execute(
                    "INSERT INTO ingestion_jobs "
                    "(job_id, collection_id, data_scope, document_id, revision_id, source_hash, job_fingerprint, original_filename, source_path, "
                    "status, metadata_schema, graph_schema, settings_snapshot) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'queued', %s::jsonb, %s::jsonb, %s::jsonb) "
                    "ON CONFLICT (collection_id, document_id, job_fingerprint) WHERE status IN "
                    "('queued', 'running', 'waiting_for_schema_review', 'published') DO NOTHING RETURNING job_id",
                    (job_id, collection_id, data_scope, document_id, revision_id, source_hash, job_fingerprint,
                     original_filename, source_path,
                     json.dumps(metadata_schema), json.dumps(graph_schema), json.dumps(settings_snapshot)),
                )
                inserted = cursor.fetchone()
                if inserted:
                    return inserted[0], True
                cursor.execute(
                    "SELECT job_id FROM ingestion_jobs WHERE collection_id = %s AND source_hash = %s "
                    "AND document_id = %s AND job_fingerprint = %s "
                    "AND status IN ('queued', 'running', 'waiting_for_schema_review', 'published')",
                    (collection_id, source_hash, document_id, job_fingerprint),
                )
                existing = cursor.fetchone()
                if existing is None:
                    raise RuntimeError("Concurrent job submission did not resolve to an active job")
                return existing[0], False

    def get(self, collection_id: str, job_id: UUID) -> dict[str, Any] | None:
        with self._connection_factory() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT job_id, data_scope, document_id, revision_id, source_hash, original_filename, status, "
                "graph_proposal, error, created_at, updated_at FROM ingestion_jobs "
                "WHERE collection_id = %s AND job_id = %s",
                (collection_id, job_id),
            )
            row = cursor.fetchone()
        if row is None:
            return None
        return dict(zip(("job_id", "data_scope", "document_id", "revision_id", "source_hash", "original_filename", "status",
                         "graph_proposal", "error", "created_at", "updated_at"), row))

    def list_jobs(self, collection_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """Return persisted ingestion jobs for a collection, newest first."""
        bounded_limit = max(1, min(int(limit), 500))
        with self._connection_factory() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT job_id, data_scope, document_id, revision_id, source_hash, original_filename, status, "
                "graph_proposal, error, created_at, updated_at FROM ingestion_jobs "
                "WHERE collection_id = %s ORDER BY created_at DESC LIMIT %s",
                (collection_id, bounded_limit),
            )
            rows = cursor.fetchall()
        columns = ("job_id", "data_scope", "document_id", "revision_id", "source_hash", "original_filename", "status",
                   "graph_proposal", "error", "created_at", "updated_at")
        return [dict(zip(columns, row)) for row in rows]

    def list_document_revisions(self, collection_id: str, document_id: UUID) -> list[str]:
        """Return every revision ID associated with one document in a collection."""
        with self._connection_factory() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT DISTINCT revision_id::text FROM ingestion_jobs "
                "WHERE collection_id = %s AND document_id = %s",
                (collection_id, document_id),
            )
            revisions = {row[0] for row in cursor.fetchall()}
            cursor.execute(
                "SELECT active_revision_id::text FROM ingestion_documents "
                "WHERE collection_id = %s AND document_id = %s",
                (collection_id, document_id),
            )
            revisions.update(row[0] for row in cursor.fetchall())
        return sorted(revisions)

    def delete_document_records(self, collection_id: str, document_id: UUID) -> bool:
        """Delete a document's catalog tables, sections, diagnostics, and job history."""
        from app.indexing.json.postgres_table_store import _identifier

        doc_text = str(document_id)
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "SELECT postgres_name FROM ingestion_table_catalog "
                    "WHERE collection_id = %s AND document_id = %s FOR UPDATE",
                    (collection_id, doc_text),
                )
                table_names = [row[0] for row in cursor.fetchall()]
                for name in table_names:
                    cursor.execute("DROP TABLE IF EXISTS " + _identifier(name))
                cursor.execute(
                    "DELETE FROM ingestion_table_catalog WHERE collection_id = %s AND document_id = %s",
                    (collection_id, doc_text),
                )
                cursor.execute(
                    "DELETE FROM ingestion_diagnostic_catalog WHERE collection_id = %s AND document_id = %s",
                    (collection_id, doc_text),
                )
                cursor.execute(
                    "DELETE FROM ingestion_narrative_sections WHERE collection_id = %s AND document_id = %s",
                    (collection_id, doc_text),
                )
                cursor.execute(
                    "DELETE FROM ingestion_revision_cleanup WHERE collection_id = %s AND document_id = %s",
                    (collection_id, document_id),
                )
                cursor.execute(
                    "DELETE FROM ingestion_stage_manifests WHERE collection_id = %s AND document_id = %s",
                    (collection_id, document_id),
                )
                cursor.execute(
                    "DELETE FROM ingestion_documents WHERE collection_id = %s AND document_id = %s",
                    (collection_id, document_id),
                )
                deleted_docs = cursor.rowcount
                cursor.execute(
                    "DELETE FROM ingestion_jobs WHERE collection_id = %s AND document_id = %s",
                    (collection_id, document_id),
                )
                deleted_jobs = cursor.rowcount
        return bool(deleted_docs or deleted_jobs)

    def get_for_worker(self, job_id: UUID) -> dict[str, Any] | None:
        with self._connection_factory() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT job_id, collection_id, data_scope, document_id, revision_id, source_hash, original_filename, "
                "source_path, status, metadata_schema, graph_schema, graph_proposal, settings_snapshot, attempt_count, worker_id "
                "FROM ingestion_jobs WHERE job_id = %s",
                (job_id,),
            )
            row = cursor.fetchone()
        if row is None:
            return None
        return dict(zip(("job_id", "collection_id", "data_scope", "document_id", "revision_id", "source_hash", "original_filename",
                         "source_path", "status", "metadata_schema", "graph_schema", "graph_proposal",
                         "settings_snapshot", "attempt_count", "worker_id"), row))

    def get_parser_job(self, job_id: UUID, parser: str, worker_id: str) -> str | None:
        with self._connection_factory() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT parser_job.remote_job_id FROM ingestion_parser_jobs AS parser_job "
                "JOIN ingestion_jobs AS job ON job.job_id = parser_job.ingestion_job_id "
                "WHERE parser_job.ingestion_job_id=%s AND parser_job.parser=%s "
                "AND job.status='running' AND job.worker_id=%s",
                (job_id, parser, worker_id),
            )
            row = cursor.fetchone()
        return row[0] if row else None

    def save_parser_job(self, job_id: UUID, parser: str, remote_job_id: str, worker_id: str) -> None:
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO ingestion_parser_jobs (ingestion_job_id, parser, remote_job_id) "
                    "SELECT job_id, %s, %s FROM ingestion_jobs WHERE job_id=%s "
                    "AND status='running' AND worker_id=%s "
                    "ON CONFLICT (ingestion_job_id, parser) DO UPDATE SET remote_job_id=EXCLUDED.remote_job_id, updated_at=now()",
                    (parser, remote_job_id, job_id, worker_id),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError("Worker no longer owns ingestion job")

    def get_catalog(self, collection_id: str, job_id: UUID) -> dict[str, list[dict[str, Any]]] | None:
        job = self.get(collection_id, job_id)
        if job is None:
            return None
        document_id = str(job["document_id"])
        revision_id = str(job["revision_id"])
        with self._connection_factory() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT table_id, postgres_name, origin, title, row_count, metadata "
                "FROM ingestion_table_catalog WHERE collection_id = %s AND document_id = %s AND revision_id = %s "
                "ORDER BY postgres_name",
                (collection_id, document_id, revision_id),
            )
            tables = cursor.fetchall()
            cursor.execute(
                "SELECT diagnostic_id, code, message, metadata FROM ingestion_diagnostic_catalog "
                "WHERE collection_id = %s AND document_id = %s AND revision_id = %s ORDER BY diagnostic_id",
                (collection_id, document_id, revision_id),
            )
            diagnostics = cursor.fetchall()
        return {
            "tables": [dict(zip(("table_id", "postgres_name", "origin", "title", "row_count", "metadata"), row))
                       for row in tables],
            "diagnostics": [dict(zip(("diagnostic_id", "code", "message", "metadata"), row))
                            for row in diagnostics],
        }

    def claim_next(self, worker_id: str) -> dict[str, Any] | None:
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE ingestion_jobs SET status = 'queued', worker_id = NULL, claimed_at = NULL, updated_at = now() "
                    "WHERE status = 'running' AND claimed_at < now() - interval '10 minutes'"
                )
                cursor.execute(
                    "WITH next_job AS (SELECT job_id FROM ingestion_jobs WHERE status = 'queued' "
                    "ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) "
                    "UPDATE ingestion_jobs AS jobs SET status = 'running', worker_id = %s, claimed_at = now(), "
                    "attempt_count = attempt_count + 1, updated_at = now() FROM next_job "
                    "WHERE jobs.job_id = next_job.job_id RETURNING jobs.job_id",
                    (worker_id,),
                )
                row = cursor.fetchone()
                if row is None:
                    return None
                job_id = row[0]
        return self.get_for_worker(job_id)

    def renew_lease(self, job_id: UUID, worker_id: str) -> bool:
        """Keep a long-running job owned by its active worker."""
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE ingestion_jobs SET claimed_at=now(), updated_at=now() "
                    "WHERE job_id=%s AND status='running' AND worker_id=%s",
                    (job_id, worker_id),
                )
                return cursor.rowcount == 1

    def claim_cleanup(self, worker_id: str) -> dict[str, Any] | None:
        """Claim one inactive revision cleanup, recovering abandoned leases."""
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE ingestion_revision_cleanup SET status='queued', worker_id=NULL, claimed_at=NULL, "
                    "updated_at=now() WHERE status='running' AND claimed_at < now() - interval '10 minutes'"
                )
                cursor.execute(
                    "WITH candidate AS (SELECT cleanup.collection_id, cleanup.document_id, cleanup.revision_id "
                    "FROM ingestion_revision_cleanup AS cleanup WHERE cleanup.status='queued' "
                    "AND cleanup.next_attempt_at <= now() "
                    "AND NOT EXISTS (SELECT 1 FROM ingestion_documents AS document "
                    "WHERE document.collection_id=cleanup.collection_id "
                    "AND document.document_id=cleanup.document_id "
                    "AND document.active_revision_id=cleanup.revision_id) "
                    "ORDER BY cleanup.created_at FOR UPDATE SKIP LOCKED LIMIT 1) "
                    "UPDATE ingestion_revision_cleanup AS cleanup SET status='running', worker_id=%s, "
                    "claimed_at=now(), attempts=attempts+1, updated_at=now() FROM candidate "
                    "WHERE cleanup.collection_id=candidate.collection_id "
                    "AND cleanup.document_id=candidate.document_id AND cleanup.revision_id=candidate.revision_id "
                    "RETURNING cleanup.collection_id, cleanup.document_id, cleanup.revision_id",
                    (worker_id,),
                )
                row = cursor.fetchone()
        if row is None:
            return None
        return dict(zip(("collection_id", "document_id", "revision_id"), row))

    def complete_cleanup(self, cleanup: dict[str, Any], worker_id: str) -> None:
        self._finish_cleanup(cleanup, worker_id, "complete", None)

    def fail_cleanup(self, cleanup: dict[str, Any], worker_id: str, error_type: str) -> None:
        self._finish_cleanup(cleanup, worker_id, "queued", error_type)

    def _finish_cleanup(self, cleanup: dict[str, Any], worker_id: str,
                        status: str, error_type: str | None) -> None:
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE ingestion_revision_cleanup SET status=%s, worker_id=NULL, claimed_at=NULL, "
                    "last_error=%s, next_attempt_at=CASE WHEN %s='queued' THEN now() + "
                    "make_interval(secs => LEAST(300, power(2, LEAST(attempts, 8)))) ELSE now() END, "
                    "updated_at=now() WHERE collection_id=%s AND document_id=%s "
                    "AND revision_id=%s AND status='running' AND worker_id=%s",
                    (status, error_type, status, cleanup["collection_id"], cleanup["document_id"],
                     cleanup["revision_id"], worker_id),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError("Worker no longer owns revision cleanup")

    def wait_for_schema_review(self, job_id: UUID, worker_id: str, proposal: dict[str, Any]) -> None:
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE ingestion_jobs SET status = 'waiting_for_schema_review', graph_proposal = %s::jsonb, "
                    "worker_id = NULL, claimed_at = NULL, updated_at = now() "
                    "WHERE job_id = %s AND worker_id = %s AND status = 'running'",
                    (json.dumps(proposal), job_id, worker_id),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError("Worker no longer owns the ingestion job")

    def complete(self, job_id: UUID, worker_id: str, result: dict[str, Any]) -> None:
        """Record all store outcomes and switch the active revision atomically."""
        manifests = manifests_from_state(result)
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "SELECT collection_id, data_scope, document_id, revision_id, source_hash, created_at FROM ingestion_jobs "
                    "WHERE job_id = %s AND worker_id = %s AND status = 'running' FOR UPDATE",
                    (job_id, worker_id),
                )
                job = cursor.fetchone()
                if job is None:
                    raise RuntimeError("Worker no longer owns the ingestion job")
                collection_id, data_scope, document_id, revision_id, source_hash, submitted_at = job
                for manifest in manifests:
                    cursor.execute(
                        "INSERT INTO ingestion_stage_manifests "
                        "(job_id, collection_id, document_id, revision_id, stage, outcome, output_ids, output_count) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s) "
                        "ON CONFLICT (job_id, stage) DO UPDATE SET outcome=EXCLUDED.outcome, "
                        "output_ids=EXCLUDED.output_ids, output_count=EXCLUDED.output_count, created_at=now()",
                        (job_id, collection_id, document_id, revision_id, manifest.stage, manifest.outcome,
                         json.dumps(manifest.output_ids), manifest.output_count),
                    )
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"{collection_id}:{document_id}",),
                )
                cursor.execute(
                    "SELECT active_job_id FROM ingestion_documents "
                    "WHERE collection_id = %s AND document_id = %s FOR UPDATE",
                    (collection_id, document_id),
                )
                active = cursor.fetchone()
                if active is not None:
                    cursor.execute("SELECT created_at FROM ingestion_jobs WHERE job_id = %s", (active[0],))
                    active_submitted_at = cursor.fetchone()[0]
                    active_job_id = active[0] if isinstance(active[0], UUID) else UUID(str(active[0]))
                    if (active_submitted_at, active_job_id) > (submitted_at, job_id):
                        raise RuntimeError("A newer document revision is already active")
                cursor.execute(
                    "INSERT INTO ingestion_documents "
                    "(collection_id, document_id, source_hash, active_revision_id, active_job_id, data_scope) "
                    "VALUES (%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (collection_id, document_id) DO UPDATE SET source_hash=EXCLUDED.source_hash, "
                    "active_revision_id=EXCLUDED.active_revision_id, active_job_id=EXCLUDED.active_job_id, "
                    "data_scope=EXCLUDED.data_scope, updated_at=now()",
                    (collection_id, document_id, source_hash, revision_id, job_id, data_scope),
                )
                cursor.execute(
                    "UPDATE ingestion_jobs SET status='published', error=NULL, worker_id=NULL, "
                    "claimed_at=NULL, updated_at=now() WHERE job_id=%s AND worker_id=%s AND status='running'",
                    (job_id, worker_id),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError("Worker no longer owns the ingestion job")

    def fail(self, job_id: UUID, worker_id: str, error_type: str) -> None:
        self._set_terminal_status(job_id, worker_id, "failed", {"type": error_type})

    def reject(self, job_id: UUID, worker_id: str) -> None:
        self._set_terminal_status(job_id, worker_id, "rejected", None)

    def _set_terminal_status(self, job_id: UUID, worker_id: str, outcome: str, error: dict[str, str] | None) -> None:
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE ingestion_jobs SET status = %s, error = %s::jsonb, worker_id = NULL, "
                    "claimed_at = NULL, updated_at = now() "
                    "WHERE job_id = %s AND worker_id = %s AND status = 'running'",
                    (outcome, json.dumps(error), job_id, worker_id),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError("Worker no longer owns the ingestion job")

    def decide_graph_schema(
        self,
        collection_id: str,
        job_id: UUID,
        schema: dict[str, Any] | None,
        approved: bool,
    ) -> bool:
        outcome = "queued" if approved else "rejected"
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE ingestion_jobs SET graph_schema = %s::jsonb, status = %s, "
                    "updated_at = now() WHERE collection_id = %s AND job_id = %s "
                    "AND status = 'waiting_for_schema_review'",
                    (json.dumps(schema) if approved else None, outcome, collection_id, job_id),
                )
                return cursor.rowcount == 1

    def get_workspace_graph_schema(self, collection_id: str) -> dict[str, Any] | None:
        """Return the persistent default graph schema for a collection, if saved."""
        with self._connection_factory() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT graph_schema FROM workspace_graph_schemas WHERE collection_id = %s",
                (collection_id,),
            )
            row = cursor.fetchone()
        return row[0] if row else None

    def save_workspace_graph_schema(self, collection_id: str, schema: dict[str, Any]) -> None:
        """Persist or replace the default graph schema for future ingestions."""
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO workspace_graph_schemas (collection_id, graph_schema, updated_at) "
                    "VALUES (%s, %s::jsonb, now()) "
                    "ON CONFLICT (collection_id) DO UPDATE SET "
                    "graph_schema = EXCLUDED.graph_schema, updated_at = now()",
                    (collection_id, json.dumps(schema)),
                )

    def delete_workspace_graph_schema(self, collection_id: str) -> bool:
        """Remove the saved default graph schema for a collection."""
        with self._connection_factory() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM workspace_graph_schemas WHERE collection_id = %s",
                    (collection_id,),
                )
                return cursor.rowcount == 1
