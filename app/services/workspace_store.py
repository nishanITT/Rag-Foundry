"""PostgreSQL store for multi-workspace (use case) definitions."""

import re
from typing import Any

COLLECTION_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def validate_collection_id(collection_id: str) -> str:
    cleaned = collection_id.strip().lower()
    if not COLLECTION_ID_PATTERN.match(cleaned):
        raise ValueError(
            "Workspace ID must be 1-64 lowercase letters, digits, hyphens, or underscores, starting with a letter or digit"
        )
    return cleaned


def _row_to_dict(row: tuple[Any, ...]) -> dict[str, Any]:
    collection_id, name, description, created_by, created_at, updated_at = row
    return {
        "collection_id": collection_id,
        "name": name,
        "description": description,
        "created_by": created_by,
        "created_at": created_at.isoformat() if created_at is not None else None,
        "updated_at": updated_at.isoformat() if updated_at is not None else None,
    }


def list_workspaces(connection: Any) -> list[dict[str, Any]]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT collection_id, name, description, created_by, created_at, updated_at "
            "FROM workspaces ORDER BY created_at ASC, collection_id ASC"
        )
        return [_row_to_dict(row) for row in cursor.fetchall()]


def get_workspace(connection: Any, collection_id: str) -> dict[str, Any] | None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT collection_id, name, description, created_by, created_at, updated_at "
            "FROM workspaces WHERE collection_id = %s",
            (collection_id,),
        )
        row = cursor.fetchone()
        return _row_to_dict(row) if row is not None else None


def workspace_exists(connection: Any, collection_id: str) -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM workspaces WHERE collection_id = %s AND NOT deleting",
            (collection_id,),
        )
        return cursor.fetchone() is not None


def create_workspace(
    connection: Any,
    *,
    collection_id: str,
    name: str,
    description: str = "",
    created_by: str | None = None,
) -> dict[str, Any] | None:
    valid_id = validate_collection_id(collection_id)
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Workspace name must not be blank")
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO workspaces (collection_id, name, description, created_by) "
            "VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (collection_id) DO NOTHING "
            "RETURNING collection_id, name, description, created_by, created_at, updated_at",
            (valid_id, clean_name, description.strip(), created_by),
        )
        row = cursor.fetchone()
        connection.commit()
        return _row_to_dict(row) if row is not None else None


def update_workspace(
    connection: Any,
    collection_id: str,
    *,
    name: str,
    description: str = "",
) -> dict[str, Any] | None:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Workspace name must not be blank")
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE workspaces SET name = %s, description = %s, updated_at = now() "
            "WHERE collection_id = %s "
            "RETURNING collection_id, name, description, created_by, created_at, updated_at",
            (clean_name, description.strip(), collection_id),
        )
        row = cursor.fetchone()
        connection.commit()
        return _row_to_dict(row) if row is not None else None


def delete_workspace(connection: Any, collection_id: str) -> bool:
    if collection_id == "workspace":
        raise ValueError("The default workspace cannot be deleted")
    with connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM workspaces WHERE collection_id = %s",
            (collection_id,),
        )
        deleted = cursor.rowcount > 0
        connection.commit()
        return deleted
