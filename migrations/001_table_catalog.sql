CREATE TABLE IF NOT EXISTS ingestion_table_catalog (
    table_id TEXT PRIMARY KEY,
    collection_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    postgres_name TEXT NOT NULL UNIQUE,
    origin TEXT NOT NULL,
    title TEXT,
    row_count BIGINT NOT NULL CHECK (row_count >= 0),
    metadata JSONB NOT NULL
);

CREATE INDEX IF NOT EXISTS ingestion_table_catalog_revision_idx
    ON ingestion_table_catalog (collection_id, document_id, revision_id);
