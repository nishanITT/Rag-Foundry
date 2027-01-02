"""Host-authorized evaluation execution and collection-scoped history routes."""

import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from app.api.retrieval import RetrievalContextResolver
from app.retrieval.scope import RequestScope
from app.services.retrieval_runtime import PublishedRetrievalConfig
from eval.dataset import load_dataset
from eval.compare import compare_runs, validate_run_compatibility
from eval.runner import run_items
from eval.scoring import summarize
from eval.store import get_run, list_runs, load_run_items, save_run

EvaluationAuthorizer = Callable[[str | None, str], bool]
ConnectionFactory = Callable[[], Any]


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline_run_id: str = Field(min_length=1, max_length=128)
    candidate_run_id: str = Field(min_length=1, max_length=128)


def _header_view(row: tuple) -> dict[str, Any]:
    run_id, created_at, dataset_hash, config_version, corpus_version, index_version, judge_model, summary = row
    return {
        "run_id": run_id,
        "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at),
        "dataset_hash": dataset_hash,
        "config_version": config_version,
        "corpus_version": corpus_version,
        "index_version": index_version,
        "judge_model": judge_model,
        "summary": summary,
    }


def _corpus_version(scope: RequestScope) -> str:
    identity = sorted(
        (revision.collection_id, revision.document_id, revision.revision_id)
        for revision in scope.revisions
    )
    encoded = json.dumps(identity, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def attach_evaluation_routes(
    app: FastAPI,
    *,
    runtime: Any,
    resolve_context: RetrievalContextResolver,
    authorize_evaluation: EvaluationAuthorizer,
    connection_factory: ConnectionFactory,
    judge_client_factory: Callable[[], Any],
    judge_model: str,
    index_version: str | None = None,
    maximum_dataset_bytes: int = 50 * 1024 * 1024,
) -> None:
    """Mount evaluation routes with host authorization and published config."""
    if not judge_model.strip() or maximum_dataset_bytes <= 0:
        raise ValueError("A judge model and positive dataset limit are required")

    def authorize(authorization: str | None, collection_id: str) -> None:
        if not authorize_evaluation(authorization, collection_id):
            raise HTTPException(status_code=404, detail="Collection not found")

    def context(authorization: str | None, collection_id: str) -> tuple[RequestScope, PublishedRetrievalConfig]:
        try:
            scope, configuration = resolve_context(authorization, collection_id)
        except HTTPException:
            raise
        except Exception as error:
            raise HTTPException(status_code=503, detail="Evaluation context is unavailable") from error
        if not isinstance(scope, RequestScope) or not isinstance(configuration, PublishedRetrievalConfig):
            raise HTTPException(status_code=503, detail="Evaluation context is invalid")
        return scope, configuration

    @app.post("/evaluation/runs")
    def create_run(
        collection_id: str = Form(...),
        file: UploadFile = File(...),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        authorize(authorization, collection_id)
        suffix = Path(file.filename or "").suffix.casefold()
        if suffix not in {".jsonl", ".xlsx", ".xlsm"}:
            raise HTTPException(status_code=415, detail="Dataset must be JSONL, XLSX, or XLSM")

        try:
            with tempfile.TemporaryDirectory(prefix="rag-foundry-eval-") as directory:
                path = Path(directory) / ("dataset" + suffix)
                size = 0
                with path.open("wb") as output:
                    while chunk := file.file.read(1024 * 1024):
                        size += len(chunk)
                        if size > maximum_dataset_bytes:
                            raise HTTPException(status_code=413, detail="Evaluation dataset exceeds the upload limit")
                        output.write(chunk)
                items, dataset_hash = load_dataset(path)
        except HTTPException:
            raise
        except Exception as error:
            raise HTTPException(status_code=422, detail="Evaluation dataset is invalid") from error
        finally:
            file.file.close()

        scope, configuration = context(authorization, collection_id)
        judge_client = judge_client_factory()
        try:
            try:
                results = run_items(items, runtime, scope, configuration, judge_client, judge_model)
            except Exception as error:
                raise HTTPException(status_code=503, detail="Evaluation run failed") from error
        finally:
            close = getattr(judge_client, "close", None)
            if close is not None:
                close()

        current_scope, _current_configuration = context(authorization, collection_id)
        if current_scope != scope:
            raise HTTPException(status_code=409, detail="Evaluation access changed during the run")

        try:
            with connection_factory() as connection:
                run_id = save_run(
                    connection,
                    dataset_hash=dataset_hash,
                    config_version=configuration.version,
                    corpus_version=_corpus_version(scope),
                    index_version=index_version,
                    model=judge_model,
                    summary=summarize(results),
                    items=results,
                    collection_id=collection_id,
                )
        except Exception as error:
            raise HTTPException(status_code=503, detail="Evaluation results could not be saved") from error
        return {"run_id": run_id, "item_count": len(items), "summary": summarize(results)}

    @app.get("/evaluation/runs")
    def runs(
        collection_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, list[dict[str, Any]]]:
        authorize(authorization, collection_id)
        try:
            with connection_factory() as connection:
                records = list_runs(connection, collection_id=collection_id)
        except Exception as error:
            raise HTTPException(status_code=503, detail="Evaluation history is unavailable") from error
        return {"runs": [_header_view(row) for row in records]}

    @app.get("/evaluation/runs/{run_id}")
    def run_detail(
        run_id: str,
        collection_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        authorize(authorization, collection_id)
        try:
            with connection_factory() as connection:
                header = get_run(connection, run_id, collection_id)
                if header is None:
                    raise HTTPException(status_code=404, detail="Evaluation run not found")
                results = load_run_items(connection, run_id)
        except HTTPException:
            raise
        except Exception as error:
            raise HTTPException(status_code=503, detail="Evaluation run is unavailable") from error
        return _header_view(header) | {"items": results}

    @app.post("/evaluation/compare")
    def compare(
        request: ComparisonRequest,
        collection_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        authorize(authorization, collection_id)
        if request.baseline_run_id == request.candidate_run_id:
            raise HTTPException(status_code=422, detail="Choose two different evaluation runs")
        try:
            with connection_factory() as connection:
                baseline_header = get_run(connection, request.baseline_run_id, collection_id)
                candidate_header = get_run(connection, request.candidate_run_id, collection_id)
                if baseline_header is None or candidate_header is None:
                    raise HTTPException(status_code=404, detail="Evaluation run not found")
                baseline = _header_view(baseline_header)
                candidate = _header_view(candidate_header)
                validate_run_compatibility(baseline, candidate)
                baseline_items = load_run_items(connection, request.baseline_run_id)
                candidate_items = load_run_items(connection, request.candidate_run_id)
        except HTTPException:
            raise
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except Exception as error:
            raise HTTPException(status_code=503, detail="Evaluation comparison is unavailable") from error
        try:
            metrics = {
                name: compare_runs(baseline_items, candidate_items, metric=name)
                for name in ("correctness", "doc_recall", "page_recall", "has_citation", "latency_seconds")
            }
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {
            "baseline": baseline,
            "candidate": candidate,
            "metrics": metrics,
        }
