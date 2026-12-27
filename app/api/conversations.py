"""API routes for server-side conversation history."""

from typing import Any, Callable

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.services import conversation_store


class ConversationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="New conversation", max_length=120)


class ConversationRenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)


def attach_conversation_routes(
    app: FastAPI,
    *,
    connection_factory: Callable[[], Any],
    authenticate: Callable[[str | None], Any],
) -> None:
    def require_user(authorization: str | None) -> Any:
        principal = authenticate(authorization)
        if principal is None:
            raise HTTPException(
                status_code=401,
                detail="Sign in is required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return principal

    @app.get("/collections/{collection_id}/conversations")
    def list_threads(
        collection_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        principal = require_user(authorization)
        with connection_factory() as conn:
            threads = conversation_store.list_conversations(
                conn, collection_id=collection_id, user_id=principal.user_id
            )
        return {"conversations": threads}

    @app.post("/collections/{collection_id}/conversations", status_code=201)
    def create_thread(
        collection_id: str,
        request: ConversationCreateRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        principal = require_user(authorization)
        with connection_factory() as conn:
            return conversation_store.create_conversation(
                conn,
                collection_id=collection_id,
                user_id=principal.user_id,
                title=request.title,
            )

    @app.get("/collections/{collection_id}/conversations/{conversation_id}")
    def get_thread(
        collection_id: str,
        conversation_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        principal = require_user(authorization)
        with connection_factory() as conn:
            conv = conversation_store.get_conversation(
                conn,
                collection_id=collection_id,
                user_id=principal.user_id,
                conversation_id=conversation_id,
            )
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return conv

    @app.patch("/collections/{collection_id}/conversations/{conversation_id}")
    def rename_thread(
        collection_id: str,
        conversation_id: str,
        request: ConversationRenameRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        principal = require_user(authorization)
        try:
            with connection_factory() as conn:
                conv = conversation_store.rename_conversation(
                    conn,
                    collection_id=collection_id,
                    user_id=principal.user_id,
                    conversation_id=conversation_id,
                    title=request.title,
                )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return conv

    @app.delete("/collections/{collection_id}/conversations/{conversation_id}")
    def delete_thread(
        collection_id: str,
        conversation_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        principal = require_user(authorization)
        with connection_factory() as conn:
            deleted = conversation_store.delete_conversation(
                conn,
                collection_id=collection_id,
                user_id=principal.user_id,
                conversation_id=conversation_id,
            )
        if not deleted:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return {"status": "deleted"}
