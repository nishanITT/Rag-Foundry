CREATE TABLE IF NOT EXISTS workspace_graph_schemas (
    collection_id TEXT PRIMARY KEY,
    graph_schema JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
