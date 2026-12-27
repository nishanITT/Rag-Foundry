CREATE TABLE IF NOT EXISTS retrieval_config_drafts (
    collection_id TEXT PRIMARY KEY,
    configuration JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS retrieval_config_versions (
    collection_id TEXT NOT NULL,
    version BIGINT NOT NULL,
    configuration JSONB NOT NULL,
    published_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (collection_id, version)
);
