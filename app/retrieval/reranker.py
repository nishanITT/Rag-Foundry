"""Optional local cross-encoder reranking for bounded candidate sets."""

from typing import Any

from app.retrieval.evidence import Evidence


class CrossEncoderReranker:
    """Load an open cross-encoder model lazily and preserve evidence identity."""

    def __init__(self, model_name: str, model: Any | None = None):
        if not model_name:
            raise ValueError("Reranker model name is required")
        self._model_name = model_name
        self._model = model

    def rerank(self, query: str, evidence: list[Evidence], limit: int) -> list[Evidence]:
        if not query.strip() or limit <= 0:
            raise ValueError("Reranking requires a query and positive limit")
        if not evidence:
            return []
        if self._model is None:
            from sentence_transformers import CrossEncoder
            self._model = CrossEncoder(self._model_name)
        scores = self._model.predict([(query, item.content) for item in evidence])
        ranked = sorted(zip(evidence, scores, strict=True), key=lambda item: float(item[1]), reverse=True)
        return [Evidence(
            evidence_id=item.evidence_id, kind=item.kind, collection_id=item.collection_id,
            document_id=item.document_id, revision_id=item.revision_id, source=item.source,
            content=item.content, score=float(score),
        ) for item, score in ranked[:limit]]
