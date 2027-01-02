"""API routes for managing multiple workspaces (use cases / assistants)."""

import logging
from typing import Any, Callable

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.services import workspace_store

logger = logging.getLogger(__name__)


class WorkspaceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    collection_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


class WorkspaceUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


def attach_workspace_routes(
    app: FastAPI,
    *,
    connection_factory: Callable[[], Any],
    authenticate: Callable[[str | None], Any],
    delete_workspace: Callable[[str], bool] | None = None,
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

    def require_manager_or_admin(authorization: str | None) -> Any:
        principal = require_user(authorization)
        if not (principal.has_role("Admin") or principal.has_role("Platform Manager")):
            raise HTTPException(
                status_code=403,
                detail="Admin or Platform Manager role is required",
            )
        return principal

    @app.get("/workspaces")
    def list_all(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        require_user(authorization)
        with connection_factory() as conn:
            return {"workspaces": workspace_store.list_workspaces(conn)}

    @app.post("/workspaces", status_code=201)
    def create(
        request: WorkspaceCreateRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        principal = require_manager_or_admin(authorization)
        try:
            with connection_factory() as conn:
                created = workspace_store.create_workspace(
                    conn,
                    collection_id=request.collection_id,
                    name=request.name,
                    description=request.description,
                    created_by=principal.user_id,
                )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if created is None:
            raise HTTPException(status_code=409, detail="Workspace ID already exists")
        return created

    @app.patch("/workspaces/{collection_id}")
    def update(
        collection_id: str,
        request: WorkspaceUpdateRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        require_manager_or_admin(authorization)
        try:
            with connection_factory() as conn:
                updated = workspace_store.update_workspace(
                    conn,
                    collection_id,
                    name=request.name,
                    description=request.description,
                )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if updated is None:
            raise HTTPException(status_code=404, detail="Workspace not found")
        return updated

    @app.delete("/workspaces/{collection_id}")
    def remove(
        collection_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        principal = require_user(authorization)
        if not principal.has_role("Admin"):
            raise HTTPException(status_code=403, detail="Admin role is required")
        try:
            if delete_workspace is None:
                raise HTTPException(status_code=503, detail="Workspace cleanup is unavailable")
            deleted = delete_workspace(collection_id)
        except HTTPException:
            raise
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except Exception as error:
            logger.exception("Workspace cleanup failed", extra={"collection_id": collection_id})
            raise HTTPException(status_code=503, detail="Workspace cleanup could not be completed") from error
        if not deleted:
            raise HTTPException(status_code=404, detail="Workspace not found")
        return {"status": "deleted"}
