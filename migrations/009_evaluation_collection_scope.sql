ALTER TABLE eval_runs ADD COLUMN IF NOT EXISTS collection_id TEXT;

CREATE INDEX IF NOT EXISTS eval_runs_collection_created_idx
    ON eval_runs (collection_id, created_at DESC);
