"""Host-authorized single-turn retrieval endpoint."""

import json
import logging
import mimetypes
import queue
import threading
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.retrieval.scope import RequestScope
from app.services.retrieval_runtime import PublishedRetrievalConfig, RetrievalRuntime


class RetrievalQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    collection_id: str = Field(min_length=1, max_length=256)
    question: str = Field(min_length=1, max_length=32000)
    data_scope: str = Field(default="shared")
    conversation_id: str | None = Field(default=None, max_length=128)
    model_provider: str | None = Field(default=None, max_length=32)

    @field_validator("collection_id", "question")
    @classmethod
    def reject_blank_values(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Value must not be blank")
        return value

    @field_validator("data_scope")
    @classmethod
    def validate_data_scope(cls, value: str) -> str:
        if value not in {"shared", "confidential"}:
            raise ValueError("Data scope must be shared or confidential")
        return value


RetrievalContextResolver = Callable[..., tuple[RequestScope, PublishedRetrievalConfig]]


def attach_retrieval_route(app: FastAPI, runtime: RetrievalRuntime,
                           resolve_context: RetrievalContextResolver,
                           conversation_connection_factory: Callable[[], Any] | None = None,
                           upload_directory: Path = Path("./uploads")) -> None:
    """Mount a route whose host resolver supplies authorization and publication state."""

    def resolve_authorized_context(
        authorization: str | None, collection_id: str, data_scope: str, *, unavailable_detail: str,
    ) -> tuple[RequestScope, PublishedRetrievalConfig]:
        try:
            if data_scope == "confidential":
                scope, configuration = resolve_context(authorization, collection_id, data_scope)
            else:
                scope, configuration = resolve_context(authorization, collection_id)
        except HTTPException:
            raise
        except Exception as error:
            raise HTTPException(status_code=503, detail=unavailable_detail) from error
        if not isinstance(scope, RequestScope) or not isinstance(configuration, PublishedRetrievalConfig):
            raise HTTPException(status_code=503, detail="Retrieval context is invalid")
        return scope, configuration

    def load_history(request: RetrievalQuestion, scope: RequestScope) -> list[dict[str, str]]:
        if not request.conversation_id or conversation_connection_factory is None:
            return []
        try:
            from app.services import conversation_store
            with conversation_connection_factory() as conn:
                conv = conversation_store.get_conversation(
                    conn,
                    collection_id=request.collection_id,
                    user_id=scope.principal_id,
                    conversation_id=request.conversation_id,
                )
                if conv is None:
                    return []
                return conversation_store.recent_history_messages(
                    conn, conversation_id=request.conversation_id, limit=6
                )
        except Exception as error:
            logger.exception("Unable to load retrieval conversation history")
            raise HTTPException(status_code=503, detail="Conversation history is unavailable") from error

    def save_turn(
        request: RetrievalQuestion,
        scope: RequestScope,
        *,
        answer_text: str,
        status: str,
        citations: list[str],
        tools_called: list[str],
        config_version: str,
    ) -> None:
        if not request.conversation_id or conversation_connection_factory is None:
            return
        try:
            from app.services import conversation_store
            with conversation_connection_factory() as conn:
                conv = conversation_store.get_conversation(
                    conn,
                    collection_id=request.collection_id,
                    user_id=scope.principal_id,
                    conversation_id=request.conversation_id,
                )
                if conv is None:
                    return
                conversation_store.append_message(
                    conn,
                    conversation_id=request.conversation_id,
                    role="user",
                    content=request.question,
                )
                conversation_store.append_message(
                    conn,
                    conversation_id=request.conversation_id,
                    role="assistant",
                    content=answer_text,
                    status=status,
                    citations=citations,
                    tools_called=tools_called,
                    config_version=config_version,
                )
        except Exception as error:
            logger.warning("Unable to persist conversation turn: %s", error)

    @app.post("/retrieval/answer")
    def answer(request: RetrievalQuestion,
               authorization: str | None = Header(default=None)) -> dict[str, Any]:
        scope, configuration = resolve_authorized_context(
            authorization, request.collection_id, request.data_scope,
            unavailable_detail="Retrieval context is unavailable",
        )
        history = load_history(request, scope)
        call_kwargs: dict[str, Any] = {
            "question": request.question,
            "scope": scope,
            "configuration": configuration,
        }
        if history:
            call_kwargs["history"] = history
        if request.model_provider and request.model_provider.strip():
            call_kwargs["model_provider"] = request.model_provider.strip().lower()
        try:
            result = runtime.answer(**call_kwargs)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except Exception as error:
            raise HTTPException(status_code=503, detail="Retrieval is temporarily unavailable") from error
        current_scope, _current_configuration = resolve_authorized_context(
            authorization, request.collection_id, request.data_scope,
            unavailable_detail="Retrieval access could not be rechecked",
        )
        if current_scope != scope:
            raise HTTPException(status_code=409, detail="Retrieval access changed during the request")
        answer_text = result.get("answer", "")
        citations = result.get("citations", [])
        status_val = result.get("status", "unavailable")
        tools_called = result.get("tools_called", [])
        save_turn(
            request, scope,
            answer_text=answer_text,
            status=status_val,
            citations=citations,
            tools_called=tools_called,
            config_version=configuration.version,
        )
        payload: dict[str, Any] = {
            "answer": answer_text,
            "citations": citations,
            "status": status_val,
            "tools_called": tools_called,
            "configuration_version": configuration.version,
        }
        if result.get("model_provider"):
            payload["model_provider"] = result["model_provider"]
        if result.get("model"):
            payload["model"] = result["model"]
        if result.get("citation_sources"):
            payload["citation_sources"] = result["citation_sources"]
        return payload

    @app.post("/retrieval/answer/stream")
    def answer_stream(request: RetrievalQuestion,
                      authorization: str | None = Header(default=None)) -> StreamingResponse:
        try:
            if request.data_scope == "confidential":
                scope, configuration = resolve_context(authorization, request.collection_id, request.data_scope)
            else:
                scope, configuration = resolve_context(authorization, request.collection_id)
        except HTTPException:
            raise
        except Exception as error:
            raise HTTPException(status_code=503, detail="Retrieval context is unavailable") from error
        if not isinstance(scope, RequestScope) or not isinstance(configuration, PublishedRetrievalConfig):
            raise HTTPException(status_code=503, detail="Retrieval context is invalid")

        history = load_history(request, scope)
        events: queue.Queue[dict[str, Any] | None] = queue.Queue()

        def emit(event: dict[str, Any]) -> None:
            events.put(event)

        def worker() -> None:
            try:
                stream_kwargs: dict[str, Any] = {
                    "question": request.question,
                    "scope": scope,
                    "configuration": configuration,
                    "on_event": emit,
                }
                if history:
                    stream_kwargs["history"] = history
                if request.model_provider and request.model_provider.strip():
                    stream_kwargs["model_provider"] = request.model_provider.strip().lower()
                result = runtime.answer(**stream_kwargs)
                try:
                    if request.data_scope == "confidential":
                        current_scope, _current_configuration = resolve_context(
                            authorization, request.collection_id, request.data_scope
                        )
                    else:
                        current_scope, _current_configuration = resolve_context(
                            authorization, request.collection_id
                        )
                except Exception:
                    events.put({"type": "error", "detail": "Retrieval access could not be rechecked"})
                    return
                if not isinstance(current_scope, RequestScope) or current_scope != scope:
                    events.put({"type": "error", "detail": "Retrieval access changed during the request"})
                    return
                answer_text = result.get("answer", "")
                citations = result.get("citations", [])
                status_val = result.get("status", "unavailable")
                tools_called = result.get("tools_called", [])
                save_turn(
                    request, scope,
                    answer_text=answer_text,
                    status=status_val,
                    citations=citations,
                    tools_called=tools_called,
                    config_version=configuration.version,
                )
                event_payload: dict[str, Any] = {
                    "type": "result",
                    "answer": answer_text,
                    "citations": citations,
                    "status": status_val,
                    "tools_called": tools_called,
                    "configuration_version": configuration.version,
                }
                if result.get("model_provider"):
                    event_payload["model_provider"] = result["model_provider"]
                if result.get("model"):
                    event_payload["model"] = result["model"]
                if result.get("citation_sources"):
                    event_payload["citation_sources"] = result["citation_sources"]
                events.put(event_payload)
            except Exception as error:
                logger.error("Streaming retrieval failed", extra={"error_type": type(error).__name__})
                events.put({"type": "error", "detail": "Retrieval is temporarily unavailable"})
            finally:
                events.put(None)

        threading.Thread(target=worker, daemon=True).start()

        def generate():
            while True:
                item = events.get()
                if item is None:
                    break
                yield json.dumps(item, ensure_ascii=False) + "\n"

        return StreamingResponse(
            generate(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/retrieval/documents/{document_id}/file")
    def open_document_file(
        document_id: str,
        collection_id: str,
        data_scope: str = "shared",
        authorization: str | None = Header(default=None),
    ) -> FileResponse:
        if data_scope not in {"shared", "confidential"}:
            raise HTTPException(status_code=422, detail="Invalid data_scope")
        try:
            if data_scope == "confidential":
                scope, _cfg = resolve_context(authorization, collection_id, data_scope)
            else:
                scope, _cfg = resolve_context(authorization, collection_id)
        except HTTPException:
            raise
        except Exception as error:
            raise HTTPException(status_code=503, detail="Retrieval context is unavailable") from error
        allowed_doc_ids = {rev.document_id for rev in scope.revisions}
        if document_id not in allowed_doc_ids:
            raise HTTPException(status_code=403, detail="Document is outside the authorized scope")
        pg_factory = getattr(runtime, "_postgres_connection_factory", None)
        if pg_factory is None:
            raise HTTPException(status_code=503, detail="Document store is unavailable")
        document_scopes = sorted({rev.data_scope for rev in scope.revisions if rev.document_id == document_id})
        with pg_factory() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT source_path, original_filename FROM ingestion_jobs "
                    "WHERE collection_id = %s AND document_id::text = %s AND data_scope = ANY(%s) AND status = 'published' "
                    "ORDER BY updated_at DESC LIMIT 1",
                    (collection_id, document_id, document_scopes),
                )
                row = cur.fetchone()
        if not row or not row[0]:
            raise HTTPException(status_code=404, detail="Document file not found")
        file_path = Path(row[0]).resolve()
        uploads_root = Path(upload_directory).resolve()
        try:
            file_path.relative_to(uploads_root)
        except ValueError as error:
            raise HTTPException(status_code=403, detail="Invalid document storage path") from error
        if not file_path.is_file():
            raise HTTPException(status_code=404, detail="Document file is missing on disk")
        filename = str(row[1] or file_path.name)
        media_type, _enc = mimetypes.guess_type(filename)
        return FileResponse(
            path=str(file_path),
            filename=filename,
            media_type=media_type or "application/octet-stream",
            content_disposition_type="inline",
        )
