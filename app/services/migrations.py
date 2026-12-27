"""Apply the repository's ordered PostgreSQL migrations."""

from pathlib import Path


def apply_migrations(connection, migrations_directory: Path | None = None) -> list[str]:
    """Apply each SQL migration once, recording it in the same transaction."""
    directory = migrations_directory or Path(__file__).resolve().parents[2] / "migrations"
    paths = sorted(directory.glob("[0-9][0-9][0-9]_*.sql"))
    if not paths:
        raise ValueError(f"No SQL migrations found in {directory}")

    applied = []
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS rag_foundry_schema_migrations "
            "(version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("rag-foundry-migrations",))
        cursor.execute("SELECT version FROM rag_foundry_schema_migrations")
        existing = {row[0] for row in cursor.fetchall()}
        for path in paths:
            if path.name in existing:
                continue
            cursor.execute(path.read_text(encoding="utf-8"))
            cursor.execute(
                "INSERT INTO rag_foundry_schema_migrations (version) VALUES (%s)",
                (path.name,),
            )
            applied.append(path.name)
    return applied


def main() -> None:
    from app.core.settings import Settings

    dsn = Settings.load(env_file=Path(".env")).values.get("POSTGRES_DSN", "").strip()
    if not dsn:
        raise SystemExit("POSTGRES_DSN is required")
    import psycopg

    with psycopg.connect(dsn) as connection:
        for migration in apply_migrations(connection):
            print(f"Applied {migration}")


if __name__ == "__main__":
    main()
