from contextlib import contextmanager
from pathlib import Path

from app.services.migrations import apply_migrations


class FakeCursor:
    def __init__(self):
        self.applied = set()
        self.result = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, query, params=None):
        if query.startswith("SELECT version FROM"):
            self.result = [(name,) for name in sorted(self.applied)]
        elif query.startswith("INSERT INTO rag_foundry_schema_migrations"):
            self.applied.add(params[0])

    def fetchall(self):
        return self.result


class FakeConnection:
    def __init__(self):
        self.db_cursor = FakeCursor()

    @contextmanager
    def transaction(self):
        yield

    def cursor(self):
        return self.db_cursor


def test_apply_migrations_records_order_and_is_idempotent(tmp_path):
    (tmp_path / "002_second.sql").write_text("SELECT 2;", encoding="utf-8")
    (tmp_path / "001_first.sql").write_text("SELECT 1;", encoding="utf-8")
    connection = FakeConnection()

    first = apply_migrations(connection, tmp_path)
    second = apply_migrations(connection, tmp_path)

    assert first == ["001_first.sql", "002_second.sql"]
    assert second == []


def test_apply_migrations_rejects_missing_migration_directory(tmp_path):
    try:
        apply_migrations(FakeConnection(), tmp_path)
    except ValueError as error:
        assert "No SQL migrations" in str(error)
    else:
        raise AssertionError("Expected a missing migrations error")


def test_parser_job_migration_allows_a_remote_job_to_be_reused():
    migration = Path(__file__).resolve().parents[2] / "migrations" / "012_allow_reused_parser_job_ids.sql"

    assert "DROP CONSTRAINT IF EXISTS ingestion_parser_jobs_parser_remote_job_id_key" in migration.read_text(
        encoding="utf-8"
    )
