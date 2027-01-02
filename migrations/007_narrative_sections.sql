CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS ingestion_narrative_sections (
    section_id TEXT PRIMARY KEY,
    collection_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    block_id TEXT NOT NULL,
    text TEXT NOT NULL,
    source JSONB NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (collection_id, document_id, revision_id, block_id)
);

CREATE INDEX IF NOT EXISTS ingestion_narrative_sections_revision_idx
    ON ingestion_narrative_sections (collection_id, document_id, revision_id);

CREATE INDEX IF NOT EXISTS ingestion_narrative_sections_text_trgm_idx
    ON ingestion_narrative_sections USING GIN (text gin_trgm_ops);

CREATE INDEX IF NOT EXISTS ingestion_narrative_sections_metadata_idx
    ON ingestion_narrative_sections USING GIN (metadata jsonb_path_ops);
