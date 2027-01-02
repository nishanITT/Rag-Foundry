"""PostgreSQL store for server-side conversation threads and messages."""

import json
import uuid
from typing import Any


def _conversation_row(row: tuple[Any, ...]) -> dict[str, Any]:
    conv_id, collection_id, user_id, title, created_at, updated_at = row
    return {
        "conversation_id": conv_id,
        "collection_id": collection_id,
        "user_id": user_id,
        "title": title,
        "created_at": created_at.isoformat() if created_at is not None else None,
        "updated_at": updated_at.isoformat() if updated_at is not None else None,
    }


def _message_row(row: tuple[Any, ...]) -> dict[str, Any]:
    (
        msg_id,
        conv_id,
        role,
        content,
        status,
        citations,
        tools_called,
        config_version,
        is_error,
        created_at,
    ) = row
    return {
        "message_id": msg_id,
        "conversation_id": conv_id,
        "role": role,
        "content": content,
        "status": status,
        "citations": citations if isinstance(citations, list) else [],
        "tools_called": tools_called if isinstance(tools_called, list) else [],
        "config_version": config_version,
        "error": bool(is_error),
        "created_at": created_at.isoformat() if created_at is not None else None,
    }


def create_conversation(
    connection: Any,
    *,
    collection_id: str,
    user_id: str,
    title: str = "New conversation",
) -> dict[str, Any]:
    conv_id = str(uuid.uuid4())
    clean_title = (title or "New conversation").strip()[:120] or "New conversation"
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO conversations (conversation_id, collection_id, user_id, title) "
            "VALUES (%s, %s, %s, %s) "
            "RETURNING conversation_id, collection_id, user_id, title, created_at, updated_at",
            (conv_id, collection_id, user_id, clean_title),
        )
        row = cursor.fetchone()
        connection.commit()
        return _conversation_row(row)


def list_conversations(
    connection: Any,
    *,
    collection_id: str,
    user_id: str,
    limit: int = 50,
) -> list[dict[str, Any]]:
    bounded = max(1, min(limit, 200))
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT conversation_id, collection_id, user_id, title, created_at, updated_at "
            "FROM conversations WHERE collection_id = %s AND user_id = %s "
            "ORDER BY updated_at DESC LIMIT %s",
            (collection_id, user_id, bounded),
        )
        return [_conversation_row(row) for row in cursor.fetchall()]


def get_conversation(
    connection: Any,
    *,
    collection_id: str,
    user_id: str,
    conversation_id: str,
) -> dict[str, Any] | None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT conversation_id, collection_id, user_id, title, created_at, updated_at "
            "FROM conversations WHERE conversation_id = %s AND collection_id = %s AND user_id = %s",
            (conversation_id, collection_id, user_id),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        conv = _conversation_row(row)
        cursor.execute(
            "SELECT message_id, conversation_id, role, content, status, citations, "
            "tools_called, config_version, is_error, created_at "
            "FROM conversation_messages WHERE conversation_id = %s "
            "ORDER BY created_at ASC",
            (conversation_id,),
        )
        conv["messages"] = [_message_row(m) for m in cursor.fetchall()]
        return conv


def rename_conversation(
    connection: Any,
    *,
    collection_id: str,
    user_id: str,
    conversation_id: str,
    title: str,
) -> dict[str, Any] | None:
    clean_title = title.strip()[:120]
    if not clean_title:
        raise ValueError("Conversation title must not be blank")
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE conversations SET title = %s, updated_at = now() "
            "WHERE conversation_id = %s AND collection_id = %s AND user_id = %s "
            "RETURNING conversation_id, collection_id, user_id, title, created_at, updated_at",
            (clean_title, conversation_id, collection_id, user_id),
        )
        row = cursor.fetchone()
        connection.commit()
        return _conversation_row(row) if row is not None else None


def delete_conversation(
    connection: Any,
    *,
    collection_id: str,
    user_id: str,
    conversation_id: str,
) -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            "DELETE FROM conversations WHERE conversation_id = %s AND collection_id = %s AND user_id = %s",
            (conversation_id, collection_id, user_id),
        )
        deleted = cursor.rowcount > 0
        connection.commit()
        return deleted


def append_message(
    connection: Any,
    *,
    conversation_id: str,
    role: str,
    content: str,
    status: str | None = None,
    citations: list[str] | None = None,
    tools_called: list[str] | None = None,
    config_version: str | None = None,
    is_error: bool = False,
) -> dict[str, Any]:
    if role not in {"user", "assistant"}:
        raise ValueError("Message role must be user or assistant")
    msg_id = str(uuid.uuid4())
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO conversation_messages "
            "(message_id, conversation_id, role, content, status, citations, tools_called, config_version, is_error) "
            "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s) "
            "RETURNING message_id, conversation_id, role, content, status, citations, "
            "tools_called, config_version, is_error, created_at",
            (
                msg_id,
                conversation_id,
                role,
                content,
                status,
                json.dumps(citations or []),
                json.dumps(tools_called or []),
                config_version,
                is_error,
            ),
        )
        row = cursor.fetchone()
        cursor.execute(
            "UPDATE conversations SET updated_at = now() WHERE conversation_id = %s",
            (conversation_id,),
        )
        connection.commit()
        return _message_row(row)


def recent_history_messages(
    connection: Any,
    *,
    conversation_id: str,
    limit: int = 6,
) -> list[dict[str, str]]:
    bounded = max(1, min(limit, 20))
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT role, content FROM ("
            "  SELECT role, content, created_at FROM conversation_messages "
            "  WHERE conversation_id = %s AND NOT is_error "
            "  ORDER BY created_at DESC LIMIT %s"
            ") AS recent ORDER BY created_at ASC",
            (conversation_id, bounded),
        )
        return [{"role": role, "content": content} for role, content in cursor.fetchall()]
