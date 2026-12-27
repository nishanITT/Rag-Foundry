CREATE TABLE IF NOT EXISTS eval_runs (
    run_id TEXT PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    dataset_hash TEXT NOT NULL,
    config_version TEXT NOT NULL,
    corpus_version TEXT,
    index_version TEXT,
    judge_model TEXT NOT NULL,
    summary JSONB NOT NULL,
    comparison_group TEXT
);

CREATE INDEX IF NOT EXISTS eval_runs_comparison_idx
    ON eval_runs (comparison_group, created_at DESC);

CREATE TABLE IF NOT EXISTS eval_run_items (
    run_id TEXT NOT NULL REFERENCES eval_runs(run_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    result JSONB NOT NULL,
    PRIMARY KEY (run_id, item_id)
);
