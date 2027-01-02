"""API routes for managing custom tools (SQL-by-form, HTTP, MCP, web search)."""

import logging
from typing import Any, Callable

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.retrieval.custom_tools import execute_custom_tool
from app.services import custom_tool_store

logger = logging.getLogger(__name__)


class CustomToolCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=63)
    kind: str
    description: str = Field(min_length=1, max_length=1000)
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class CustomToolUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    config: dict[str, Any] | None = None
    enabled: bool | None = None


class CustomToolTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    arguments: dict[str, Any] = Field(default_factory=dict)


def attach_custom_tool_routes(
    app: FastAPI,
    *,
    connection_factory: Callable[[], Any],
    authenticate: Callable[[str | None], Any],
    resolve_scope: Callable[[str | None, str, str], Any] | None = None,
) -> None:
    def require_reader(authorization: str | None) -> Any:
        principal = authenticate(authorization)
        if principal is None:
            raise HTTPException(
                status_code=401,
                detail="Sign in is required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not (principal.has_role("Admin") or principal.has_role("Platform Manager")):
            raise HTTPException(status_code=403, detail="Admin or Platform Manager role is required")
        return principal

    def require_manager(authorization: str | None) -> Any:
        principal = authenticate(authorization)
        if principal is None:
            raise HTTPException(
                status_code=401,
                detail="Sign in is required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not principal.has_role("Platform Manager"):
            raise HTTPException(status_code=403, detail="Platform Manager role is required")
        return principal

    @app.get("/collections/{collection_id}/custom-tools")
    def list_tools(
        collection_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        require_reader(authorization)
        with connection_factory() as conn:
            return {"tools": custom_tool_store.list_custom_tools(conn, collection_id)}

    @app.post("/collections/{collection_id}/custom-tools", status_code=201)
    def create_tool(
        collection_id: str,
        request: CustomToolCreateRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        principal = require_manager(authorization)
        try:
            with connection_factory() as conn:
                created = custom_tool_store.create_custom_tool(
                    conn,
                    collection_id=collection_id,
                    name=request.name,
                    kind=request.kind,
                    description=request.description,
                    config=request.config,
                    enabled=request.enabled,
                    created_by=principal.user_id,
                )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if created is None:
            raise HTTPException(status_code=409, detail="A custom tool with that name already exists")
        return created

    @app.patch("/collections/{collection_id}/custom-tools/{tool_id}")
    def update_tool(
        collection_id: str,
        tool_id: str,
        request: CustomToolUpdateRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        require_manager(authorization)
        try:
            with connection_factory() as conn:
                updated = custom_tool_store.update_custom_tool(
                    conn,
                    collection_id,
                    tool_id,
                    description=request.description,
                    config=request.config,
                    enabled=request.enabled,
                )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if updated is None:
            raise HTTPException(status_code=404, detail="Custom tool not found")
        return updated

    @app.delete("/collections/{collection_id}/custom-tools/{tool_id}")
    def delete_tool(
        collection_id: str,
        tool_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        require_manager(authorization)
        with connection_factory() as conn:
            deleted = custom_tool_store.delete_custom_tool(conn, collection_id, tool_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Custom tool not found")
        return {"status": "deleted"}

    @app.post("/collections/{collection_id}/custom-tools/{tool_id}/test")
    def test_tool(
        collection_id: str,
        tool_id: str,
        request: CustomToolTestRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        principal = require_manager(authorization)
        with connection_factory() as conn:
            record = custom_tool_store.get_custom_tool(conn, collection_id, tool_id, sanitize=False)
            if record is None:
                raise HTTPException(status_code=404, detail="Custom tool not found")
            try:
                scope = None
                if record["kind"] == "sql" and resolve_scope is not None:
                    data_scope = "confidential" if "confidential" in principal.data_scopes else "shared"
                    scope = resolve_scope(authorization, collection_id, data_scope)
                result = execute_custom_tool(conn, record, request.arguments, scope)
            except Exception as error:
                logger.exception("Custom tool test failed", extra={"tool_id": tool_id})
                raise HTTPException(status_code=400, detail="Custom tool test failed") from error
        return {"ok": True, "result": result}
