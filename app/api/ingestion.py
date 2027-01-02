"""Scoped upload and status routes for ingestion jobs."""

import hashlib
import asyncio
import json
import os
from pathlib import Path
from typing import Any, Callable
from uuid import UUID
from contextlib import nullcontext

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile, status
from pydantic import BaseModel


ALLOWED_SUFFIXES = frozenset({".pdf", ".doc", ".docx", ".xls", ".xlsx"})
CHUNK_BYTES = 1024 * 1024


class SchemaDecision(BaseModel):
    approved: bool
    graph_schema: dict[str, Any] | None = None


class GraphSchemaUpdate(BaseModel):
    graph_schema: dict[str, Any]


def _validate_schema_pair(metadata_schema: dict[str, Any] | None, graph_schema: dict[str, Any] | None) -> None:
    if metadata_schema is not None:
        from app.indexing.json.chunk_metadata import validate_metadata_schema
        validate_metadata_schema(metadata_schema)
    if graph_schema is not None:
        from app.indexing.graph_store.schema import validate_graph_schema
        validate_graph_schema(graph_schema)


def _validate_file(path: Path, suffix: str) -> None:
    with path.open("rb") as source:
        signature = source.read(8)
    if suffix == ".pdf" and signature.startswith(b"%PDF-"):
        return
    if suffix in {".doc", ".xls"} and signature == bytes.fromhex("D0CF11E0A1B11AE1"):
        return
    if suffix in {".docx", ".xlsx"} and signature.startswith(b"PK"):
        import zipfile

        required_entry = "word/document.xml" if suffix == ".docx" else "xl/workbook.xml"
        try:
            with zipfile.ZipFile(path) as archive:
                if required_entry in archive.namelist():
                    return
        except (OSError, zipfile.BadZipFile):
            pass
    raise HTTPException(status_code=415, detail="File contents do not match the selected document format")


def _safe_settings_snapshot(values: dict[str, Any]) -> dict[str, Any]:
    sensitive_markers = ("key", "secret", "password", "token", "dsn", "credential", "users")
    return {name: value for name, value in values.items()
            if not any(marker in name.lower() for marker in sensitive_markers)}


def create_app(
    *,
    repository: Any,
    upload_directory: Path,
    settings_snapshot: dict[str, Any],
    authorize_collection: Callable[[str, str | None], bool],
    authorize_collection_read: Callable[[str, str | None], bool] | None = None,
    allowed_data_scopes: Callable[[str | None], tuple[str, ...]] | None = None,
    delete_document: Callable[[str, UUID], bool] | None = None,
    maximum_upload_bytes: int = 50 * 1024 * 1024,
    resolve_metadata_schema: Callable[[str], dict[str, Any] | None] | None = None,
) -> FastAPI:
    """Build the API with storage and collection authorization supplied by the host."""
    if maximum_upload_bytes <= 0:
        raise ValueError("Maximum upload size must be positive")
    upload_directory = Path(upload_directory)
    upload_directory.mkdir(parents=True, exist_ok=True)
    api = FastAPI(title="RAG Foundry Ingestion", version="0.1.0")
    read_authorizer = authorize_collection_read or authorize_collection

    @api.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "rag-foundry"}

    def authorize(collection_id: str, authorization: str | None) -> None:
        if not authorize_collection(collection_id, authorization):
            raise HTTPException(status_code=404, detail="Collection not found")

    def authorize_read(collection_id: str, authorization: str | None) -> None:
        if not read_authorizer(collection_id, authorization):
            raise HTTPException(status_code=404, detail="Collection not found")

    def visible_scopes(authorization: str | None) -> tuple[str, ...]:
        if allowed_data_scopes is None:
            return ("shared", "confidential")
        return allowed_data_scopes(authorization)

    @api.get("/collections/{collection_id}/ingestion-jobs")
    def list_jobs(
        collection_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, list[dict[str, Any]]]:
        authorize_read(collection_id, authorization)
        lister = getattr(repository, "list_jobs", None)
        if not callable(lister):
            raise HTTPException(status_code=503, detail="Ingestion job listing is unavailable")
        scopes = set(visible_scopes(authorization))
        return {"jobs": [job for job in lister(collection_id) if job.get("data_scope", "shared") in scopes]}

    @api.post("/collections/{collection_id}/ingestion-jobs", status_code=status.HTTP_202_ACCEPTED)
    async def submit_job(
        collection_id: str,
        file: UploadFile = File(...),
        data_scope: str = Form(default="shared"),
        metadata_schema: str | None = Form(default=None),
        graph_schema: str | None = Form(default=None),
        skip_ocr: bool | None = Form(default=None),
        model_provider: str | None = Form(default=None),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        authorize(collection_id, authorization)
        if data_scope not in {"shared", "confidential"}:
            raise HTTPException(status_code=422, detail="Data scope must be shared or confidential")
        if data_scope not in visible_scopes(authorization):
            raise HTTPException(status_code=403, detail=f"{data_scope.title()} data access is not granted")
        if not file.filename or Path(file.filename).suffix.lower() not in ALLOWED_SUFFIXES:
            raise HTTPException(status_code=415, detail="Unsupported document format")
        try:
            metadata_definition = json.loads(metadata_schema) if metadata_schema else None
            if metadata_definition is None and resolve_metadata_schema is not None:
                metadata_definition = resolve_metadata_schema(collection_id)
            graph_definition = json.loads(graph_schema) if graph_schema else None
            provided_graph_schema = graph_definition is not None
            if graph_definition is None:
                get_saved = getattr(repository, "get_workspace_graph_schema", None)
                if callable(get_saved):
                    graph_definition = get_saved(collection_id)
            _validate_schema_pair(metadata_definition, graph_definition)
        except (json.JSONDecodeError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except Exception as error:
            raise HTTPException(status_code=503, detail="Published metadata schema is unavailable") from error

        temporary = upload_directory / (".upload-" + os.urandom(16).hex())
        digest = hashlib.sha256()
        total_bytes = 0
        storage_guard = repository.storage_guard() if callable(getattr(repository, "storage_guard", None)) else nullcontext()
        guard_entered = False
        try:
            await asyncio.to_thread(storage_guard.__enter__)
            guard_entered = True
            with temporary.open("xb") as destination:
                while content := await file.read(CHUNK_BYTES):
                    total_bytes += len(content)
                    if total_bytes > maximum_upload_bytes:
                        raise HTTPException(status_code=413, detail="Upload exceeds configured size limit")
                    digest.update(content)
                    destination.write(content)
            if total_bytes == 0:
                raise HTTPException(status_code=400, detail="Uploaded file is empty")
            _validate_file(temporary, Path(file.filename).suffix.lower())
            file_hash = digest.hexdigest()
            source_path = upload_directory / f"{file_hash}{Path(file.filename).suffix.lower()}"
            moved_source = not source_path.exists()
            if not source_path.exists():
                temporary.replace(source_path)
            else:
                temporary.unlink()
            job_snapshot = _safe_settings_snapshot(settings_snapshot)
            if skip_ocr is not None:
                job_snapshot["DOCLING_OCR_ENGINE"] = "disabled" if skip_ocr else "rapidocr"
            if model_provider and model_provider.strip():
                from app.core.model_selection import (
                    default_model_for_provider,
                    is_provider_configured,
                    PROVIDER_LABELS,
                )
                from app.core.settings import Settings as AppSettings

                chosen = model_provider.strip().lower()
                if chosen not in PROVIDER_LABELS:
                    raise HTTPException(
                        status_code=422,
                        detail=f"Unsupported model provider: {chosen}",
                    )
                temp_settings = AppSettings.load(environ=settings_snapshot)
                if not is_provider_configured(temp_settings, chosen):
                    raise HTTPException(
                        status_code=422,
                        detail=f"Model provider '{chosen}' is not configured on the backend",
                    )
                job_snapshot["EXTRACTION_PROVIDER"] = chosen
                job_snapshot["EXTRACTION_MODEL"] = default_model_for_provider(temp_settings, chosen)
            job_id, created = repository.submit(
                collection_id=collection_id,
                data_scope=data_scope,
                source_hash=file_hash,
                original_filename=Path(file.filename).name,
                source_path=str(source_path),
                settings_snapshot=job_snapshot,
                metadata_schema=metadata_definition,
                graph_schema=graph_definition,
            )
            if provided_graph_schema and graph_definition is not None:
                save_schema = getattr(repository, "save_workspace_graph_schema", None)
                if callable(save_schema):
                    save_schema(collection_id, graph_definition)
            return {"job_id": str(job_id), "status": "queued", "created": created}
        except HTTPException:
            temporary.unlink(missing_ok=True)
            if "moved_source" in locals() and moved_source:
                source_path.unlink(missing_ok=True)
            raise
        except Exception as error:
            temporary.unlink(missing_ok=True)
            if "moved_source" in locals() and moved_source:
                source_path.unlink(missing_ok=True)
            raise HTTPException(status_code=503, detail="Unable to register ingestion job") from error
        finally:
            if guard_entered:
                await asyncio.to_thread(storage_guard.__exit__, None, None, None)
            await file.close()

    @api.get("/collections/{collection_id}/ingestion-jobs/{job_id}")
    def get_job(collection_id: str, job_id: UUID, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        authorize_read(collection_id, authorization)
        result = repository.get(collection_id, job_id)
        if result is None or result.get("data_scope", "shared") not in set(visible_scopes(authorization)):
            raise HTTPException(status_code=404, detail="Ingestion job not found")
        return result

    @api.get("/collections/{collection_id}/ingestion-jobs/{job_id}/catalog")
    def get_catalog(collection_id: str, job_id: UUID, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        authorize_read(collection_id, authorization)
        result = repository.get_catalog(collection_id, job_id)
        job = repository.get(collection_id, job_id)
        if result is None or job is None or job.get("data_scope", "shared") not in set(visible_scopes(authorization)):
            raise HTTPException(status_code=404, detail="Ingestion job not found")
        return result

    @api.post("/collections/{collection_id}/ingestion-jobs/{job_id}/graph-schema-decision")
    def decide_graph_schema(
        collection_id: str,
        job_id: UUID,
        decision: SchemaDecision,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        authorize(collection_id, authorization)
        if decision.approved:
            if decision.graph_schema is None:
                raise HTTPException(status_code=422, detail="An approved decision requires a graph schema")
            try:
                from app.indexing.graph_store.schema import validate_graph_schema
                validate_graph_schema(decision.graph_schema)
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            schema = decision.graph_schema
        else:
            schema = {"rejected": True}
        if not repository.decide_graph_schema(collection_id, job_id, schema, decision.approved):
            raise HTTPException(status_code=409, detail="Job is not waiting for a schema decision")
        if decision.approved:
            save_schema = getattr(repository, "save_workspace_graph_schema", None)
            if callable(save_schema):
                save_schema(collection_id, schema)
        return {"status": "decision_recorded"}

    @api.get("/collections/{collection_id}/graph-schema")
    def get_saved_graph_schema(
        collection_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        authorize_read(collection_id, authorization)
        getter = getattr(repository, "get_workspace_graph_schema", None)
        if not callable(getter):
            return {"graph_schema": None}
        return {"graph_schema": getter(collection_id)}

    @api.put("/collections/{collection_id}/graph-schema")
    def update_saved_graph_schema(
        collection_id: str,
        payload: GraphSchemaUpdate,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        authorize(collection_id, authorization)
        saver = getattr(repository, "save_workspace_graph_schema", None)
        if not callable(saver):
            raise HTTPException(status_code=503, detail="Graph schema saving is unavailable")
        try:
            from app.indexing.graph_store.schema import validate_graph_schema
            validate_graph_schema(payload.graph_schema)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        saver(collection_id, payload.graph_schema)
        return {"graph_schema": payload.graph_schema}

    @api.delete("/collections/{collection_id}/graph-schema")
    def delete_saved_graph_schema(
        collection_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        authorize(collection_id, authorization)
        deleter = getattr(repository, "delete_workspace_graph_schema", None)
        if not callable(deleter):
            raise HTTPException(status_code=503, detail="Graph schema deletion is unavailable")
        if not deleter(collection_id):
            raise HTTPException(status_code=404, detail="No saved graph schema found")
        return {"status": "deleted"}

    @api.delete("/collections/{collection_id}/documents/{document_id}")
    def remove_document(
        collection_id: str,
        document_id: UUID,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        authorize(collection_id, authorization)
        if delete_document is None:
            raise HTTPException(status_code=503, detail="Document deletion is unavailable")
        try:
            deleted = delete_document(collection_id, document_id)
        except Exception as error:
            raise HTTPException(status_code=503, detail="Unable to delete document") from error
        if not deleted:
            raise HTTPException(status_code=404, detail="Document not found")
        return {"status": "deleted", "document_id": str(document_id)}

    return api
