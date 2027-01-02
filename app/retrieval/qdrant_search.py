"""Revision-pair-scoped dense and native Qdrant RRF search."""

from typing import Any

from app.retrieval.evidence import Evidence
from app.retrieval.scope import RequestScope


def _literal_match(text: str, phrase: str) -> tuple[int, int] | None:
    """Find a case-folded phrase and map its range back to source characters."""
    folded_parts = []
    positions = []
    for position, character in enumerate(text):
        folded = character.casefold()
        folded_parts.append(folded)
        positions.extend([position] * len(folded))
    folded_text = "".join(folded_parts)
    start = folded_text.find(phrase.casefold())
    if start < 0:
        return None
    return positions[start], positions[start + len(phrase.casefold()) - 1] + 1


def _scope_filter(scope: RequestScope, metadata_filter: dict[str, Any] | None = None) -> Any:
    from qdrant_client.models import FieldCondition, Filter, MatchValue

    pairs = []
    for revision in scope.revisions:
        pairs.append(Filter(must=[
            FieldCondition(key="collection_id", match=MatchValue(value=revision.collection_id)),
            FieldCondition(key="document_id", match=MatchValue(value=revision.document_id)),
            FieldCondition(key="revision_id", match=MatchValue(value=revision.revision_id)),
        ]))
    if not pairs:
        return Filter(must=[FieldCondition(key="document_id", match=MatchValue(value="__empty_scope__"))])
    conditions = [Filter(should=pairs)]
    for key, value in (metadata_filter or {}).items():
        if not key or key.startswith("__"):
            raise ValueError("Invalid metadata filter field")
        values = value if isinstance(value, list) else [value]
        if not values:
            raise ValueError("Metadata filter values cannot be empty")
        conditions.append(Filter(should=[FieldCondition(key=f"metadata.{key}", match=MatchValue(value=item)) for item in values]))
    return Filter(must=conditions)


def _evidence(points: list[Any], scope: RequestScope) -> list[Evidence]:
    allowed = {(item.collection_id, item.document_id, item.revision_id): item.data_scope
               for item in scope.revisions}
    results = []
    for point in points:
        payload = point.payload or {}
        identity = (payload.get("collection_id"), payload.get("document_id"), payload.get("revision_id"))
        if identity not in allowed or payload.get("data_scope", "shared") != allowed[identity]:
            continue
        results.append(Evidence(
            evidence_id=str(payload.get("chunk_id", point.id)), kind="narrative",
            collection_id=identity[0], document_id=identity[1], revision_id=identity[2],
            source=payload.get("source", {}), content=str(payload.get("text", "")),
            score=getattr(point, "score", None),
        ))
    return results


def dense_search(client: Any, collection_name: str, vector: list[float], scope: RequestScope,
                 limit: int, metadata_filter: dict[str, Any] | None = None) -> list[Evidence]:
    """Run HNSW dense search with server-resolved document/revision scope."""
    if limit <= 0 or not vector:
        raise ValueError("Search requires a vector and positive limit")
    points = client.query_points(
        collection_name=collection_name, query=vector, using="dense",
        query_filter=_scope_filter(scope, metadata_filter), limit=limit, with_payload=True,
    ).points
    return _evidence(points, scope)


def lexical_search(client: Any, collection_name: str, sparse_vector: Any, scope: RequestScope,
                   limit: int, metadata_filter: dict[str, Any] | None = None) -> list[Evidence]:
    """Return bounded BM25 candidates for large-corpus narrowing."""
    if limit <= 0 or len(sparse_vector.indices) == 0:
        raise ValueError("Lexical search inputs are invalid")
    from qdrant_client.models import SparseVector

    points = client.query_points(
        collection_name=collection_name,
        query=SparseVector(indices=list(sparse_vector.indices), values=list(sparse_vector.values)),
        using="lexical", query_filter=_scope_filter(scope, metadata_filter), limit=limit,
        with_payload=True,
    ).points
    return _evidence(points, scope)


def literal_search(client: Any, collection_name: str, phrase: str, scope: RequestScope,
                   limit: int, scan_limit: int,
                   metadata_filter: dict[str, Any] | None = None) -> tuple[list[Evidence], int, bool, int]:
    """Scan authorized chunk payloads for a case-insensitive literal phrase.

    Results are complete only when Qdrant reaches the end of the filtered
    scope. Phrase matching is within a chunk; phrases spanning chunk boundaries
    require a future full-section index and are not claimed as complete.
    """
    if not phrase.strip() or limit <= 0 or scan_limit <= 0:
        raise ValueError("Literal search requires a phrase and positive limits")
    if not scope.revisions:
        return [], 0, True, 0

    allowed = {(item.collection_id, item.document_id, item.revision_id): item.data_scope
               for item in scope.revisions}
    phrase = phrase.strip()
    matches = []
    offset = None
    scanned = 0
    complete = False
    while scanned < scan_limit:
        page_limit = min(256, scan_limit - scanned)
        points, next_offset = client.scroll(
            collection_name=collection_name,
            scroll_filter=_scope_filter(scope, metadata_filter),
            limit=page_limit,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        scanned += len(points)
        for point in points:
            payload = point.payload or {}
            identity = (payload.get("collection_id"), payload.get("document_id"), payload.get("revision_id"))
            if identity not in allowed or payload.get("data_scope", "shared") != allowed[identity]:
                continue
            metadata = payload.get("metadata") or {}
            if not isinstance(metadata, dict):
                continue
            if any(metadata.get(key) not in (values if isinstance(values, list) else [values])
                   for key, values in (metadata_filter or {}).items()):
                continue
            text = payload.get("text")
            if not isinstance(text, str):
                continue
            match = _literal_match(text, phrase)
            if match is None:
                continue
            position, match_end = match
            payload_source = payload.get("source")
            source = dict(payload_source) if isinstance(payload_source, dict) else {}
            start = payload.get("start")
            source["match_start"] = start + position if type(start) is int else None
            source["match_end"] = start + match_end if type(start) is int else None
            matches.append(Evidence(
                evidence_id=str(payload.get("chunk_id", point.id)), kind="narrative",
                collection_id=identity[0], document_id=identity[1], revision_id=identity[2],
                source=source, content=text,
            ))
        if next_offset is None:
            complete = True
            break
        if not points:
            break
        offset = next_offset
    matches.sort(key=lambda item: (
        item.collection_id, item.document_id, item.revision_id,
        item.source.get("page_number") or 0, item.source.get("block_id") or "",
        item.source.get("match_start") or 0, item.evidence_id,
    ))
    return matches[:limit], scanned, complete, len(matches)


def hybrid_search(client: Any, collection_name: str, vector: list[float], sparse_vector: Any,
                  scope: RequestScope, limit: int,
                  metadata_filter: dict[str, Any] | None = None,
                  candidate_limit: int | None = None,
                  hnsw_ef_search: int | None = None) -> list[Evidence]:
    """Fuse equally scoped dense HNSW and sparse lexical candidates with Qdrant RRF."""
    if limit <= 0 or not vector or len(sparse_vector.indices) == 0:
        raise ValueError("Hybrid search inputs are invalid")
    from qdrant_client.models import Fusion, FusionQuery, Prefetch, SearchParams, SparseVector

    candidates = candidate_limit or max(limit * 4, limit)
    query_filter = _scope_filter(scope, metadata_filter)
    points = client.query_points(
        collection_name=collection_name,
        prefetch=[
            Prefetch(query=vector, using="dense", filter=query_filter, limit=candidates,
                     params=SearchParams(hnsw_ef=hnsw_ef_search) if hnsw_ef_search else None),
            Prefetch(query=SparseVector(indices=list(sparse_vector.indices), values=list(sparse_vector.values)),
                     using="lexical", filter=query_filter, limit=candidates),
        ],
        query=FusionQuery(fusion=Fusion.RRF), query_filter=query_filter,
        limit=limit, with_payload=True,
    ).points
    return _evidence(points, scope)
