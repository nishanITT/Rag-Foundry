CREATE TABLE IF NOT EXISTS ingestion_jobs (
    job_id UUID PRIMARY KEY,
    collection_id TEXT NOT NULL,
    document_id UUID NOT NULL,
    revision_id UUID NOT NULL,
    source_hash CHAR(64) NOT NULL,
    original_filename TEXT NOT NULL,
    source_path TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'waiting_for_schema_review', 'published', 'rejected', 'failed')),
    metadata_schema JSONB,
    graph_schema JSONB,
    graph_proposal JSONB,
    settings_snapshot JSONB NOT NULL,
    error JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS ingestion_jobs_active_source_idx
    ON ingestion_jobs (collection_id, source_hash)
    WHERE status IN ('queued', 'running', 'waiting_for_schema_review');

CREATE INDEX IF NOT EXISTS ingestion_jobs_collection_created_idx
    ON ingestion_jobs (collection_id, created_at DESC);
ALTER TABLE ingestion_jobs
    ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS worker_id TEXT;

CREATE INDEX IF NOT EXISTS ingestion_jobs_claim_idx
    ON ingestion_jobs (created_at)
    WHERE status = 'queued';

CREATE TABLE IF NOT EXISTS ingestion_diagnostic_catalog (
    diagnostic_id TEXT PRIMARY KEY,
    collection_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    code TEXT NOT NULL,
    message TEXT NOT NULL,
    metadata JSONB NOT NULL
);

CREATE INDEX IF NOT EXISTS ingestion_diagnostic_catalog_revision_idx
    ON ingestion_diagnostic_catalog (collection_id, document_id, revision_id);
