CREATE TABLE IF NOT EXISTS ingestion_parser_jobs (
    ingestion_job_id UUID NOT NULL REFERENCES ingestion_jobs(job_id) ON DELETE CASCADE,
    parser TEXT NOT NULL,
    remote_job_id TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ingestion_job_id, parser),
    UNIQUE (parser, remote_job_id)
);
