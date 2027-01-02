"""Construct configured clients for extraction and embedding APIs."""

from typing import Any, Callable

from app.core.settings import Settings


def extraction_client(settings: Settings, client_factory: Callable[..., Any] | None = None) -> Any:
    if not settings.extraction_model:
        raise ValueError("EXTRACTION_MODEL is required")
    if settings.extraction_provider == "local":
        base_url = settings.values.get("LOCAL_LLM_BASE_URL", "").strip()
        if not base_url:
            raise ValueError("LOCAL_LLM_BASE_URL is required for the local extraction provider")
        if client_factory is None:
            from openai import OpenAI
            client_factory = OpenAI
        client = client_factory(
            api_key=settings.values.get("LOCAL_LLM_API_KEY", "local") or "local",
            base_url=base_url,
            timeout=float(settings.values.get("EXTRACTION_TIMEOUT_SECONDS", "120")),
        )
        from app.core.gemini_responses import GeminiResponsesClient
        return GeminiResponsesClient(client, allow_response_format_with_tools=False)
    key_name = {
        "groq": "GROQ_API_KEY",
        "openai": "OPENAI_API_KEY",
        "gemini": "GEMINI_API_KEY",
    }[settings.extraction_provider]
    api_key = settings.values.get(key_name, "")
    if not api_key:
        raise ValueError(f"{key_name} is required")
    try:
        timeout = float(settings.values.get("EXTRACTION_TIMEOUT_SECONDS", "120"))
    except ValueError as exc:
        raise ValueError("EXTRACTION_TIMEOUT_SECONDS must be a number") from exc
    if timeout <= 0:
        raise ValueError("EXTRACTION_TIMEOUT_SECONDS must be positive")
    if client_factory is None:
        from openai import OpenAI
        client_factory = OpenAI
    options = {"api_key": api_key, "timeout": timeout}
    if settings.extraction_provider == "groq":
        from app.core.gemini_responses import GeminiResponsesClient
        options["base_url"] = settings.values.get("GROQ_BASE_URL", "").strip() or "https://api.groq.com/openai/v1"
        return GeminiResponsesClient(client_factory(**options))
    if settings.extraction_provider == "gemini":
        from app.core.gemini_responses import GeminiResponsesClient
        options["base_url"] = settings.values.get("GEMINI_BASE_URL", "").strip() or "https://generativelanguage.googleapis.com/v1beta/openai/"
        return GeminiResponsesClient(client_factory(**options))
    return client_factory(**options)


def embedding_api_key(settings: Settings) -> str:
    configured_key = settings.values.get("EMBEDDING_API_KEY", "")
    if settings.embedding_provider == "local":
        return configured_key or "local"
    return configured_key or settings.values.get("OPENAI_API_KEY", "")


def embedding_client(settings: Settings, client_factory: Callable[..., Any] | None = None) -> Any:
    if not settings.embedding_model:
        raise ValueError("EMBEDDING_MODEL is required")
    api_key = embedding_api_key(settings)
    if not api_key:
        raise ValueError("EMBEDDING_API_KEY or OPENAI_API_KEY is required")
    if client_factory is None:
        from openai import OpenAI
        client_factory = OpenAI
    options = {"api_key": api_key}
    base_url = settings.values.get("EMBEDDING_BASE_URL", "")
    if base_url:
        options["base_url"] = base_url
    return client_factory(**options)

