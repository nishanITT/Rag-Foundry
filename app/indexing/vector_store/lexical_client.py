"""Generate local BM25 sparse vectors with FastEmbed."""

from typing import Any


class Bm25Encoder:
    """Encode chunk and query text with the same pinned FastEmbed model."""

    def __init__(self, model_name: str = "Qdrant/bm25", model: Any | None = None):
        if not model_name:
            raise ValueError("Lexical model name is required")
        if model is None:
            from fastembed import SparseTextEmbedding
            model = SparseTextEmbedding(model_name=model_name)
        self._model = model

    def encode_documents(self, texts: list[str]) -> list[Any]:
        if any(not text.strip() for text in texts):
            raise ValueError("Lexical input cannot be empty")
        return list(self._model.embed(texts))

    def encode_query(self, text: str) -> Any:
        if not text.strip():
            raise ValueError("Lexical query cannot be empty")
        return next(self._model.query_embed(text))
