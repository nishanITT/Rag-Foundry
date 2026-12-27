ALTER TABLE ingestion_jobs
    ADD COLUMN IF NOT EXISTS job_fingerprint CHAR(64);

UPDATE ingestion_jobs
SET job_fingerprint = md5(job_id::text)
WHERE job_fingerprint IS NULL;

ALTER TABLE ingestion_jobs
    ALTER COLUMN job_fingerprint SET NOT NULL;

DROP INDEX IF EXISTS ingestion_jobs_active_source_idx;

CREATE UNIQUE INDEX IF NOT EXISTS ingestion_jobs_idempotency_idx
    ON ingestion_jobs (collection_id, document_id, job_fingerprint)
    WHERE status IN ('queued', 'running', 'waiting_for_schema_review', 'published');

CREATE TABLE IF NOT EXISTS ingestion_documents (
    collection_id TEXT NOT NULL,
    document_id UUID NOT NULL,
    source_hash CHAR(64) NOT NULL,
    active_revision_id UUID NOT NULL,
    active_job_id UUID NOT NULL REFERENCES ingestion_jobs(job_id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (collection_id, document_id)
);

CREATE TABLE IF NOT EXISTS ingestion_stage_manifests (
    job_id UUID NOT NULL REFERENCES ingestion_jobs(job_id) ON DELETE CASCADE,
    collection_id TEXT NOT NULL,
    document_id UUID NOT NULL,
    revision_id UUID NOT NULL,
    stage TEXT NOT NULL CHECK (stage IN ('tables', 'vectors', 'graph')),
    outcome TEXT NOT NULL CHECK (outcome IN ('complete', 'empty')),
    output_ids JSONB NOT NULL,
    output_count BIGINT NOT NULL CHECK (output_count >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (job_id, stage),
    CHECK (output_count = jsonb_array_length(output_ids))
);

CREATE INDEX IF NOT EXISTS ingestion_stage_manifests_revision_idx
    ON ingestion_stage_manifests (collection_id, document_id, revision_id);
