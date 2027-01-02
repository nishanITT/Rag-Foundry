"""Load ingestion settings from the environment and an optional dotenv file."""

import os
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping


def _read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for number, raw_line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not key or not key.replace("_", "a").isalnum():
            raise ValueError(f"Invalid environment setting on line {number}")
        value = value.strip()
        if value.startswith(('"', "'")):
            if len(value) < 2 or value[-1] != value[0]:
                raise ValueError(f"Unterminated quoted value on line {number}")
            value = value[1:-1]
        values[key] = value
    return values


def _integer(values: Mapping[str, str], key: str, default: int) -> int:
    try:
        return int(values.get(key, str(default)))
    except ValueError as exc:
        raise ValueError(f"{key} must be an integer") from exc


@dataclass(frozen=True)
class Settings:
    parser_provider: str
    parser_fallback_provider: str
    chunk_size: int
    chunk_overlap: int
    extraction_provider: str
    extraction_model: str
    embedding_provider: str
    embedding_model: str
    embedding_dimensions: int
    embedding_batch_size: int
    lexical_model: str
    qdrant_hnsw_m: int
    qdrant_hnsw_ef_construct: int
    qdrant_hnsw_ef_search: int
    reranker_enabled: bool
    reranker_model: str
    reranker_candidate_limit: int
    retrieval_max_results: int
    retrieval_candidate_limit: int
    document_narrow_scan_limit: int
    retrieval_max_tool_calls: int
    values: Mapping[str, str] = field(repr=False)

    @classmethod
    def load(cls, env_file: Path | None = None, environ: Mapping[str, str] | None = None) -> "Settings":
        values = _read_env_file(env_file) if env_file else {}
        values.update(os.environ if environ is None else environ)
        parser = values.get("PARSER_PROVIDER", "docling")
        fallback = values.get("PARSER_FALLBACK_PROVIDER", "")
        if parser not in {"docling", "llamaparse"} or fallback not in {"", "docling", "llamaparse"}:
            raise ValueError("Unsupported parser provider")
        if fallback and fallback == parser:
            raise ValueError("Parser fallback must differ from the primary provider")
        for key, default in (("PARSER_TIMEOUT_SECONDS", "300"), ("EXTRACTION_TIMEOUT_SECONDS", "120")):
            try:
                timeout = float(values.get(key, default))
            except ValueError as exc:
                raise ValueError(f"{key} must be a number") from exc
            if not math.isfinite(timeout) or timeout <= 0:
                raise ValueError(f"{key} must be positive")
        for key in ("ALLOW_CLOUD_PARSING", "DOCLING_CHART_EXTRACTION"):
            if values.get(key, "false").lower() not in {"true", "false"}:
                raise ValueError(f"{key} must be true or false")
        if values.get("RERANKER_ENABLED", "false").lower() not in {"true", "false"}:
            raise ValueError("RERANKER_ENABLED must be true or false")
        if values.get("DOCLING_OCR_ENGINE", "rapidocr").lower() not in {"rapidocr", "disabled"}:
            raise ValueError("DOCLING_OCR_ENGINE must be rapidocr or disabled")
        if values.get("DOCLING_OCR_BACKEND", "paddle").lower() not in {"paddle", "onnxruntime", "openvino", "torch"}:
            raise ValueError("Unsupported Docling RapidOCR backend")
        if values.get("PADDLE_OCR_DEVICE", "cpu").lower() not in {"cpu", "cuda"}:
            raise ValueError("PADDLE_OCR_DEVICE must be cpu or cuda")
        chunk_size = _integer(values, "CHUNK_SIZE_CHARACTERS", 512)
        overlap = _integer(values, "CHUNK_OVERLAP_CHARACTERS", 50)
        if chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
            raise ValueError("Invalid chunk size or overlap")
        provider = values.get("EXTRACTION_PROVIDER", "groq")
        if provider not in {"groq", "openai", "gemini", "local"}:
            raise ValueError("Unsupported extraction provider")
        embedding_provider = values.get("EMBEDDING_PROVIDER", "openai")
        if embedding_provider not in {"openai", "local"}:
            raise ValueError("EMBEDDING_PROVIDER must be openai or local")
        embedding_base_url = values.get("EMBEDDING_BASE_URL", "").strip()
        if embedding_provider == "local" and not embedding_base_url:
            raise ValueError("EMBEDDING_BASE_URL is required for the local embedding provider")
        dimensions = _integer(values, "EMBEDDING_DIMENSIONS", 1536)
        batch_size = _integer(values, "EMBEDDING_BATCH_SIZE", 32)
        if dimensions <= 0 or batch_size <= 0:
            raise ValueError("Embedding dimensions and batch size must be positive")
        embedding_model = values.get("EMBEDDING_MODEL", "text-embedding-3-small")
        if (embedding_provider == "local" and embedding_model.casefold() == "baai/bge-m3"
                and dimensions != 1024):
            raise ValueError("BAAI/bge-m3 requires EMBEDDING_DIMENSIONS=1024")
        hnsw_m = _integer(values, "QDRANT_HNSW_M", 16)
        hnsw_ef_construct = _integer(values, "QDRANT_HNSW_EF_CONSTRUCT", 100)
        hnsw_ef_search = _integer(values, "QDRANT_HNSW_EF_SEARCH", 64)
        lexical_model = values.get("LEXICAL_MODEL", "Qdrant/bm25")
        if hnsw_m <= 0 or hnsw_ef_construct <= 0 or hnsw_ef_search <= 0 or not lexical_model:
            raise ValueError("Lexical model and positive Qdrant HNSW settings are required")
        reranker_candidate_limit = _integer(values, "RERANKER_CANDIDATE_LIMIT", 40)
        retrieval_max_results = _integer(values, "RETRIEVAL_MAX_RESULTS", 10)
        retrieval_candidate_limit = _integer(values, "RETRIEVAL_CANDIDATE_LIMIT", 40)
        document_narrow_scan_limit = _integer(values, "DOCUMENT_NARROW_SCAN_LIMIT", 5000)
        retrieval_max_tool_calls = _integer(values, "RETRIEVAL_MAX_TOOL_CALLS", 4)
        if (reranker_candidate_limit <= 0 or retrieval_max_results <= 0
                or retrieval_candidate_limit <= 0 or document_narrow_scan_limit <= 0
                or retrieval_max_tool_calls <= 0):
            raise ValueError("Retrieval budgets must be positive")
        if retrieval_candidate_limit < retrieval_max_results:
            raise ValueError("RETRIEVAL_CANDIDATE_LIMIT must cover RETRIEVAL_MAX_RESULTS")
        reranker_enabled = values.get("RERANKER_ENABLED", "false").lower() == "true"
        reranker_model = values.get("RERANKER_MODEL", "BAAI/bge-reranker-v2-m3")
        if reranker_enabled and not reranker_model:
            raise ValueError("RERANKER_MODEL is required when reranking is enabled")
        if reranker_enabled and reranker_candidate_limit < retrieval_max_results:
            raise ValueError("RERANKER_CANDIDATE_LIMIT must cover RETRIEVAL_MAX_RESULTS when enabled")
        return cls(
            parser_provider=parser,
            parser_fallback_provider=fallback,
            chunk_size=chunk_size,
            chunk_overlap=overlap,
            extraction_provider=provider,
            extraction_model=values.get("EXTRACTION_MODEL", ""),
            embedding_provider=embedding_provider,
            embedding_model=embedding_model,
            embedding_dimensions=dimensions,
            embedding_batch_size=batch_size,
            lexical_model=lexical_model,
            qdrant_hnsw_m=hnsw_m,
            qdrant_hnsw_ef_construct=hnsw_ef_construct,
            qdrant_hnsw_ef_search=hnsw_ef_search,
            reranker_enabled=reranker_enabled,
            reranker_model=reranker_model,
            reranker_candidate_limit=reranker_candidate_limit,
            retrieval_max_results=retrieval_max_results,
            retrieval_candidate_limit=retrieval_candidate_limit,
            document_narrow_scan_limit=document_narrow_scan_limit,
            retrieval_max_tool_calls=retrieval_max_tool_calls,
            values=values,
        )

