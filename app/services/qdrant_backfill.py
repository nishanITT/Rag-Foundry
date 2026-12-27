"""Backfill active published chunks into a staged named-vector Qdrant collection."""

import json
from pathlib import Path
from typing import Any, Callable

from app.core.settings import Settings
from app.indexing.vector_store.qdrant_store import create_hnsw_collection
from app.retrieval.scope import RequestScope, RevisionScope


def _active_vector_manifest(connection_factory: Callable[[], Any]) -> dict[RevisionScope, set[str]]:
    query = (
        "SELECT active.collection_id, active.document_id::text, active.active_revision_id::text, "
        "manifest.output_ids, manifest.output_count "
        "FROM ingestion_documents AS active "
        "JOIN ingestion_jobs AS job ON job.job_id = active.active_job_id AND job.status = 'published' "
        "JOIN ingestion_stage_manifests AS manifest ON manifest.job_id = job.job_id "
        "AND manifest.stage = 'vectors' AND manifest.revision_id = active.active_revision_id "
        "ORDER BY active.collection_id, active.document_id"
    )
    expected = {}
    with connection_factory() as connection, connection.cursor() as cursor:
        cursor.execute(query)
        rows = cursor.fetchall()
    all_ids = set()
    for collection_id, document_id, revision_id, raw_ids, count in rows:
        ids = json.loads(raw_ids) if isinstance(raw_ids, str) else raw_ids
        if (not isinstance(ids, list) or type(count) is not int or len(ids) != count
                or any(not isinstance(identifier, str) or not identifier for identifier in ids)):
            raise ValueError("Active vector manifest is invalid")
        if len(set(ids)) != len(ids) or all_ids.intersection(ids):
            raise ValueError("Active vector manifests contain duplicate chunk identifiers")
        all_ids.update(ids)
        expected[RevisionScope(str(collection_id), str(document_id), str(revision_id))] = set(ids)
    return expected


def _dense_vector(point: Any) -> list[float]:
    vector = point.vector
    if isinstance(vector, dict):
        vector = vector.get("dense")
    if not isinstance(vector, (list, tuple)) or not vector:
        raise ValueError("Source Qdrant point has no compatible dense vector")
    return list(vector)


def _point_ids(client: Any, collection_name: str, page_size: int) -> set[str]:
    identifiers = set()
    offset = None
    while True:
        points, next_offset = client.scroll(
            collection_name=collection_name, limit=page_size, offset=offset,
            with_payload=False, with_vectors=False,
        )
        identifiers.update(str(point.id) for point in points)
        if next_offset is None:
            return identifiers
        if not points:
            raise RuntimeError("Qdrant returned an empty page with a continuation offset")
        offset = next_offset


def backfill_named_collection(*, connection_factory: Callable[[], Any], qdrant: Any,
                              source_collection: str, target_collection: str,
                              settings: Settings, batch_size: int = 128,
                              lexical_encoder: Any | None = None) -> dict[str, int]:
    """Copy active manifest chunks from a legacy dense collection into a new index.

    This function never changes the configured query collection. The target is
    a staging collection that must be verified and switched by deployment only
    after this function reports success.
    """
    if not source_collection or not target_collection or source_collection == target_collection:
        raise ValueError("Backfill requires distinct source and target collections")
    if batch_size <= 0:
        raise ValueError("Backfill batch size must be positive")
    expected_by_revision = _active_vector_manifest(connection_factory)
    expected_ids = set().union(*expected_by_revision.values()) if expected_by_revision else set()
    if qdrant.collection_exists(source_collection):
        source_config = qdrant.get_collection(source_collection).config.params.vectors
        if isinstance(source_config, dict):
            if "dense" not in source_config or source_config["dense"].size != settings.embedding_dimensions:
                raise ValueError("Source named dense vector dimensions do not match settings")
        elif source_config.size != settings.embedding_dimensions:
            raise ValueError("Source dense vector dimensions do not match settings")
    else:
        raise ValueError("Source Qdrant collection does not exist")

    create_hnsw_collection(qdrant, target_collection, settings.embedding_dimensions,
                           settings.qdrant_hnsw_m, settings.qdrant_hnsw_ef_construct)
    existing_target_ids = _point_ids(qdrant, target_collection, batch_size)
    if not existing_target_ids.issubset(expected_ids):
        raise ValueError("Staging collection contains points outside active vector manifests")

    if lexical_encoder is None:
        from app.indexing.vector_store.lexical_client import Bm25Encoder
        lexical_encoder = Bm25Encoder(settings.lexical_model)
    from qdrant_client.models import FieldCondition, Filter, MatchValue, PointStruct, SparseVector

    copied_ids = set(existing_target_ids)
    for revision, revision_ids in expected_by_revision.items():
        if not revision_ids:
            continue
        scope_filter = Filter(must=[
            FieldCondition(key="collection_id", match=MatchValue(value=revision.collection_id)),
            FieldCondition(key="document_id", match=MatchValue(value=revision.document_id)),
            FieldCondition(key="revision_id", match=MatchValue(value=revision.revision_id)),
        ])
        offset = None
        while True:
            points, next_offset = qdrant.scroll(
                collection_name=source_collection, scroll_filter=scope_filter,
                limit=batch_size, offset=offset, with_payload=True, with_vectors=True,
            )
            selected = []
            for point in points:
                payload = point.payload or {}
                identity = (payload.get("collection_id"), payload.get("document_id"), payload.get("revision_id"))
                identifier = str(payload.get("chunk_id", point.id))
                if identity != (revision.collection_id, revision.document_id, revision.revision_id):
                    continue
                if identifier not in revision_ids or identifier in copied_ids:
                    continue
                text = payload.get("text")
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("Active Qdrant point has no narrative text for lexical backfill")
                selected.append((point, payload, text, identifier))
            if selected:
                sparse_vectors = lexical_encoder.encode_documents([item[2] for item in selected])
                if len(sparse_vectors) != len(selected):
                    raise RuntimeError("Lexical encoder returned the wrong number of vectors")
                upserts = []
                for (point, payload, _text, identifier), sparse in zip(selected, sparse_vectors, strict=True):
                    if not sparse.indices:
                        raise ValueError("Lexical encoder returned an empty active chunk vector")
                    upserts.append(PointStruct(
                        id=point.id,
                        vector={
                            "dense": _dense_vector(point),
                            "lexical": SparseVector(indices=list(sparse.indices), values=list(sparse.values)),
                        },
                        payload=payload,
                    ))
                    copied_ids.add(identifier)
                qdrant.upsert(collection_name=target_collection, points=upserts, wait=True)
                stored = qdrant.retrieve(
                    collection_name=target_collection,
                    ids=[point.id for point, _payload, _text, _identifier in selected],
                    with_payload=True, with_vectors=True,
                )
                if {str(point.id) for point in stored} != {item[3] for item in selected}:
                    raise RuntimeError("Staged collection read-back missed backfilled chunks")
                for point in stored:
                    vectors = point.vector or {}
                    if (not isinstance(vectors, dict) or "dense" not in vectors or "lexical" not in vectors
                            or (point.payload or {}).get("revision_id") != revision.revision_id):
                        raise RuntimeError("Staged collection read-back failed vector or revision validation")
            if next_offset is None:
                break
            if not points:
                raise RuntimeError("Qdrant returned an empty source page with a continuation offset")
            offset = next_offset

    missing_ids = expected_ids - copied_ids
    if missing_ids:
        raise RuntimeError(f"Source Qdrant is missing {len(missing_ids)} active manifest chunks")
    target_ids = _point_ids(qdrant, target_collection, batch_size)
    if target_ids != expected_ids:
        raise RuntimeError("Staged Qdrant collection does not match active vector manifests")
    for revision, revision_ids in expected_by_revision.items():
        identifiers = list(revision_ids)
        for start in range(0, len(identifiers), batch_size):
            batch = identifiers[start:start + batch_size]
            stored = qdrant.retrieve(
                collection_name=target_collection, ids=batch,
                with_payload=True, with_vectors=True,
            )
            if {str(point.id) for point in stored} != set(batch):
                raise RuntimeError("Staged Qdrant read-back missed active manifest chunks")
            for point in stored:
                vectors = point.vector or {}
                payload = point.payload or {}
                if (not isinstance(vectors, dict) or "dense" not in vectors or "lexical" not in vectors
                        or (payload.get("collection_id"), payload.get("document_id"),
                            payload.get("revision_id")) != (
                            revision.collection_id, revision.document_id, revision.revision_id
                        ) or str(payload.get("chunk_id")) != str(point.id)):
                    raise RuntimeError("Staged Qdrant point failed vector or active revision validation")
    if _active_vector_manifest(connection_factory) != expected_by_revision:
        raise RuntimeError("Active revisions changed during backfill; do not switch the staged collection")
    return {"active_revisions": len(expected_by_revision), "active_chunks": len(expected_ids),
            "copied_chunks": len(expected_ids - existing_target_ids)}


def main() -> None:
    """Run a staging backfill; collection cutover remains an operator action."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="Existing dense Qdrant collection")
    parser.add_argument("--target", required=True, help="New staging named-vector collection")
    parser.add_argument("--batch-size", type=int, default=128)
    arguments = parser.parse_args()
    settings = Settings.load(env_file=Path(".env"))
    values = settings.values
    postgres_dsn = values.get("POSTGRES_DSN", "").strip()
    qdrant_url = values.get("QDRANT_URL", "").strip()
    if not postgres_dsn or not qdrant_url:
        raise SystemExit("POSTGRES_DSN and QDRANT_URL are required")
    import psycopg
    from qdrant_client import QdrantClient

    client = QdrantClient(url=qdrant_url)
    try:
        result = backfill_named_collection(
            connection_factory=lambda: psycopg.connect(postgres_dsn),
            qdrant=client,
            source_collection=arguments.source,
            target_collection=arguments.target,
            settings=settings,
            batch_size=arguments.batch_size,
        )
        print(json.dumps(result, sort_keys=True))
    finally:
        client.close()


if __name__ == "__main__":
    main()
