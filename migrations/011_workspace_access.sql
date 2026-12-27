ALTER TABLE ingestion_jobs
    ADD COLUMN IF NOT EXISTS data_scope TEXT NOT NULL DEFAULT 'shared';

ALTER TABLE ingestion_jobs
    DROP CONSTRAINT IF EXISTS ingestion_jobs_data_scope_check;
ALTER TABLE ingestion_jobs
    ADD CONSTRAINT ingestion_jobs_data_scope_check
    CHECK (data_scope IN ('shared', 'confidential'));

ALTER TABLE ingestion_documents
    ADD COLUMN IF NOT EXISTS data_scope TEXT NOT NULL DEFAULT 'shared';
ALTER TABLE ingestion_documents
    DROP CONSTRAINT IF EXISTS ingestion_documents_data_scope_check;
ALTER TABLE ingestion_documents
    ADD CONSTRAINT ingestion_documents_data_scope_check
    CHECK (data_scope IN ('shared', 'confidential'));

ALTER TABLE ingestion_table_catalog
    ADD COLUMN IF NOT EXISTS data_scope TEXT NOT NULL DEFAULT 'shared';
ALTER TABLE ingestion_diagnostic_catalog
    ADD COLUMN IF NOT EXISTS data_scope TEXT NOT NULL DEFAULT 'shared';
ALTER TABLE ingestion_narrative_sections
    ADD COLUMN IF NOT EXISTS data_scope TEXT NOT NULL DEFAULT 'shared';

CREATE TABLE IF NOT EXISTS local_users (
    user_id TEXT PRIMARY KEY,
    normalized_user_id TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('Admin', 'Platform Manager', 'End User')),
    shared_access BOOLEAN NOT NULL DEFAULT TRUE,
    confidential_access BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
