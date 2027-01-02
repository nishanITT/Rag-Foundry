CREATE TABLE IF NOT EXISTS ingestion_revision_cleanup (
    collection_id TEXT NOT NULL,
    document_id UUID NOT NULL,
    revision_id UUID NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'complete')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    worker_id TEXT,
    claimed_at TIMESTAMPTZ,
    last_error TEXT,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (collection_id, document_id, revision_id)
);

ALTER TABLE ingestion_revision_cleanup
    ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS ingestion_revision_cleanup_claim_idx
    ON ingestion_revision_cleanup (created_at)
    WHERE status = 'queued';

CREATE OR REPLACE FUNCTION queue_ingestion_revision_cleanup() RETURNS trigger AS $$
BEGIN
    IF NEW.status IN ('failed', 'rejected') THEN
        INSERT INTO ingestion_revision_cleanup (collection_id, document_id, revision_id)
        VALUES (NEW.collection_id, NEW.document_id, NEW.revision_id)
        ON CONFLICT (collection_id, document_id, revision_id) DO NOTHING;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS ingestion_revision_cleanup_trigger ON ingestion_jobs;
CREATE TRIGGER ingestion_revision_cleanup_trigger
    AFTER UPDATE OF status ON ingestion_jobs
    FOR EACH ROW
    WHEN (OLD.status IS DISTINCT FROM NEW.status)
    EXECUTE FUNCTION queue_ingestion_revision_cleanup();
