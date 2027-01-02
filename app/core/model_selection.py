"""Per-request / per-job LLM provider selection (groq, gemini, local)."""

from dataclasses import replace
from typing import Any

from app.core.settings import Settings

PROVIDER_LABELS = {
    "local": "Local Qwen",
    "groq": "Groq",
    "gemini": "Gemini",
}
PROVIDER_ORDER = ("local", "groq", "gemini")


def default_model_for_provider(settings: Settings, provider: str) -> str:
    values = settings.values
    if provider == settings.extraction_provider and settings.extraction_model:
        return settings.extraction_model
    if provider == "local":
        return values.get("LOCAL_LLM_MODEL", "").strip() or "rag-foundry-local"
    if provider == "groq":
        return values.get("GROQ_MODEL", "").strip() or "openai/gpt-oss-20b"
    if provider == "gemini":
        return values.get("GEMINI_MODEL", "").strip() or "gemini-3.1-flash-lite"
    raise ValueError(f"Unsupported model provider: {provider}")


def is_provider_configured(settings: Settings, provider: str) -> bool:
    values = settings.values
    if provider == "local":
        return bool(values.get("LOCAL_LLM_BASE_URL", "").strip())
    if provider == "groq":
        return bool(values.get("GROQ_API_KEY", "").strip())
    if provider == "gemini":
        return bool(values.get("GEMINI_API_KEY", "").strip())
    return False


def list_available_providers(settings: Settings) -> list[dict[str, Any]]:
    """Return non-secret provider availability metadata for UI selectors."""
    return [
        {
            "provider": provider,
            "label": PROVIDER_LABELS[provider],
            "configured": is_provider_configured(settings, provider),
            "default_model": default_model_for_provider(settings, provider),
            "is_default": provider == settings.extraction_provider,
        }
        for provider in PROVIDER_ORDER
    ]


def resolve_provider_settings(settings: Settings, provider: str | None) -> Settings:
    """Return a Settings copy pinned to the requested provider (if configured)."""
    if provider is None or not provider.strip():
        return settings
    chosen = provider.strip().lower()
    if chosen not in PROVIDER_LABELS:
        raise ValueError(f"Unsupported model provider: {chosen}")
    if not is_provider_configured(settings, chosen):
        raise ValueError(f"Model provider '{chosen}' is not configured on the backend")
    model = default_model_for_provider(settings, chosen)
    return replace(
        settings,
        extraction_provider=chosen,
        extraction_model=model,
        values={
            **settings.values,
            "EXTRACTION_PROVIDER": chosen,
            "EXTRACTION_MODEL": model,
        },
    )
