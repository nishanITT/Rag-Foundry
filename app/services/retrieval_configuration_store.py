"""PostgreSQL storage for collection retrieval drafts and published versions."""

import json
from typing import Any


def get_draft(connection: Any, collection_id: str) -> dict[str, Any] | None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT configuration FROM retrieval_config_drafts WHERE collection_id = %s",
            (collection_id,),
        )
        row = cursor.fetchone()
    return row[0] if row else None


def save_draft(connection: Any, collection_id: str, configuration: dict[str, Any]) -> None:
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO retrieval_config_drafts (collection_id, configuration) VALUES (%s, %s::jsonb) "
            "ON CONFLICT (collection_id) DO UPDATE SET configuration = EXCLUDED.configuration, updated_at = now()",
            (collection_id, json.dumps(configuration, ensure_ascii=False)),
        )


def publish_configuration(connection: Any, collection_id: str,
                          configuration: dict[str, Any]) -> int:
    with connection.transaction(), connection.cursor() as cursor:
        # The draft upsert locks this collection's row, serializing version allocation.
        cursor.execute(
            "INSERT INTO retrieval_config_drafts (collection_id, configuration) VALUES (%s, %s::jsonb) "
            "ON CONFLICT (collection_id) DO UPDATE SET configuration = EXCLUDED.configuration, updated_at = now()",
            (collection_id, json.dumps(configuration, ensure_ascii=False)),
        )
        cursor.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM retrieval_config_versions "
            "WHERE collection_id = %s",
            (collection_id,),
        )
        version = cursor.fetchone()[0]
        cursor.execute(
            "INSERT INTO retrieval_config_versions (collection_id, version, configuration) "
            "VALUES (%s, %s, %s::jsonb)",
            (collection_id, version, json.dumps(configuration, ensure_ascii=False)),
        )
    return version


def get_latest_published(connection: Any, collection_id: str) -> tuple[int, dict[str, Any]] | None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT version, configuration FROM retrieval_config_versions "
            "WHERE collection_id = %s ORDER BY version DESC LIMIT 1",
            (collection_id,),
        )
        row = cursor.fetchone()
    return (row[0], row[1]) if row else None


def list_versions(connection: Any, collection_id: str) -> list[tuple[int, Any, dict[str, Any]]]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT version, published_at, configuration FROM retrieval_config_versions "
            "WHERE collection_id = %s ORDER BY version DESC",
            (collection_id,),
        )
        return cursor.fetchall()
