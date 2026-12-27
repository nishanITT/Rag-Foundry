ALTER TABLE ingestion_table_catalog
    ADD COLUMN IF NOT EXISTS generated_description TEXT,
    ADD COLUMN IF NOT EXISTS description_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (description_status IN ('pending', 'complete', 'empty', 'failed')),
    ADD COLUMN IF NOT EXISTS sample_row JSONB;

UPDATE ingestion_table_catalog
SET description_status = 'empty'
WHERE row_count = 0 AND description_status = 'pending';
