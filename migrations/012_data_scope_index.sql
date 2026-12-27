CREATE INDEX IF NOT EXISTS ingestion_documents_scope_idx
    ON ingestion_documents (collection_id, data_scope, document_id);
