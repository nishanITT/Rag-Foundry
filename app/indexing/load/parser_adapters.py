"""Build parser callbacks from the environment-backed settings."""

import time
from pathlib import Path
from typing import Any, Callable

from app.core.settings import Settings
from app.indexing.load.docling_reader import build_converter, parse_document
from app.indexing.load.errors import RetryableParseError
from app.indexing.load.llamaparse_client import LlamaParseClient
from app.indexing.load.llamaparse_reader import normalize_items


def build_parser_adapters(
    settings: Settings,
    overrides: dict[str, Callable[..., Any]] | None = None,
    *,
    repository: Any | None = None,
    ingestion_job_id: Any | None = None,
    worker_id: str | None = None,
) -> dict[str, Callable[..., Any]]:
    """Create Docling and LlamaParse adapters, with host overrides taking precedence."""
    values = settings.values
    overrides = overrides or {}
    converter: Any | None = None

    def docling(path: Path, collection_id: str, document_id: str, revision_id: str,
                *, timeout_seconds: float) -> Any:
        nonlocal converter
        if converter is None:
            converter = build_converter(settings)
        return parse_document(converter, path, collection_id, document_id, revision_id)

    def llamaparse(path: Path, collection_id: str, document_id: str, revision_id: str,
                   *, timeout_seconds: float) -> Any:
        if values.get("ALLOW_CLOUD_PARSING", "false").lower() != "true":
            raise ValueError("Cloud parsing is disabled")
        import httpx

        timeout = timeout_seconds
        http_client = httpx.Client(timeout=timeout)
        client = LlamaParseClient(
            http_client, values.get("LLAMA_CLOUD_API_KEY", ""),
            values.get("LLAMA_PARSE_TIER", ""), values.get("LLAMA_PARSE_VERSION", ""),
            values.get("LLAMA_PARSE_CHART_MODE", ""), timeout_seconds=timeout,
        )
        deadline = time.monotonic() + timeout_seconds
        try:
            if repository is not None:
                if ingestion_job_id is None or not worker_id:
                    raise ValueError("Durable LlamaParse resume requires job and worker identities")
                job_id = repository.get_parser_job(ingestion_job_id, "llamaparse", worker_id)
            else:
                job_id = None
            if job_id is None:
                job_id = client.submit(path)
                if repository is not None:
                    repository.save_parser_job(ingestion_job_id, "llamaparse", job_id, worker_id)
            try:
                while True:
                    result = client.completed_result(job_id)
                    if result is not None:
                        return normalize_items(result, collection_id, document_id, revision_id)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise RetryableParseError("LlamaParse job exceeded PARSER_TIMEOUT_SECONDS")
                    time.sleep(min(1.0, remaining))
            except httpx.TimeoutException as error:
                raise RetryableParseError("LlamaParse request timed out") from error
            except httpx.NetworkError as error:
                raise RetryableParseError("LlamaParse connection failed") from error
            except httpx.HTTPStatusError as error:
                if error.response.status_code == 429 or error.response.status_code >= 500:
                    raise RetryableParseError("LlamaParse returned a retryable HTTP status") from error
                raise
        finally:
            http_client.close()

    adapters = {"llamaparse": llamaparse, **overrides}
    if "docling" not in overrides:
        adapters["docling"] = docling
    return adapters
