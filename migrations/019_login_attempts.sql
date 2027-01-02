CREATE TABLE IF NOT EXISTS local_login_attempts (
    client_hash TEXT PRIMARY KEY,
    window_start TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    attempts INTEGER NOT NULL
);
