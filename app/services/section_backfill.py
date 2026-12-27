"""Reconstruct PostgreSQL narrative sections from published Qdrant chunk manifests."""

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from app.core.settings import Settings
from app.retrieval.scope import RevisionScope


def _active_vector_manifest(connection_factory: Callable[[], Any]) -> dict[RevisionScope, tuple[str, ...]]:
    query = (
        "SELECT active.collection_id, active.document_id::text, active.active_revision_id::text, "
        "manifest.output_ids, manifest.output_count FROM ingestion_documents AS active "
        "JOIN ingestion_jobs AS job ON job.job_id=active.active_job_id AND job.status='published' "
        "JOIN ingestion_stage_manifests AS manifest ON manifest.job_id=job.job_id "
        "AND manifest.stage='vectors' AND manifest.revision_id=active.active_revision_id "
        "ORDER BY active.collection_id, active.document_id"
    )
    with connection_factory() as connection, connection.cursor() as cursor:
        cursor.execute(query)
        rows = cursor.fetchall()
    manifests = {}
    seen = set()
    for collection_id, document_id, revision_id, raw_ids, count in rows:
        identifiers = json.loads(raw_ids) if isinstance(raw_ids, str) else raw_ids
        if (not isinstance(identifiers, list) or type(count) is not int or len(identifiers) != count
                or any(not isinstance(item, str) or not item for item in identifiers)
                or len(set(identifiers)) != len(identifiers) or seen.intersection(identifiers)):
            raise ValueError("Active vector manifest is invalid or contains duplicate chunk IDs")
        seen.update(identifiers)
        manifests[RevisionScope(str(collection_id), str(document_id), str(revision_id))] = tuple(identifiers)
    return manifests


def _section_rows(points: list[Any], revision: RevisionScope,
                  expected_ids: tuple[str, ...]) -> list[tuple[str, str, str, str, str, str, str, str]]:
    expected = set(expected_ids)
    seen = set()
    blocks: dict[str, dict[str, Any]] = {}
    for point in points:
        payload = point.payload or {}
        identity = (payload.get("collection_id"), payload.get("document_id"), payload.get("revision_id"))
        chunk_id = str(payload.get("chunk_id", point.id))
        if identity != (revision.collection_id, revision.document_id, revision.revision_id):
            continue
        if chunk_id not in expected:
            continue
        if chunk_id in seen or str(point.id) != chunk_id:
            raise ValueError("Qdrant returned a duplicate or inconsistent chunk identifier")
        text, source = payload.get("text"), payload.get("source")
        start, end = payload.get("start"), payload.get("end")
        block_id = source.get("block_id") if isinstance(source, dict) else None
        if (not isinstance(text, str) or type(start) is not int or type(end) is not int
                or start < 0 or end < start or len(text) != end - start
                or not isinstance(block_id, str) or not block_id):
            raise ValueError("Qdrant chunk is missing valid narrative text or source offsets")
        block = blocks.setdefault(block_id, {"chars": [], "source": source, "metadata": []})
        if block["source"] != source:
            raise ValueError("Qdrant chunks disagree about their narrative section source")
        chars = block["chars"]
        if end > len(chars):
            chars.extend([None] * (end - len(chars)))
        for offset, character in enumerate(text, start):
            if chars[offset] is not None and chars[offset] != character:
                raise ValueError("Overlapping Qdrant chunks disagree about source text")
            chars[offset] = character
        metadata = payload.get("metadata")
        if isinstance(metadata, dict) and metadata:
            block["metadata"].append(metadata)
        seen.add(chunk_id)
    if seen != expected:
        raise ValueError("Qdrant is missing active vector manifest chunks")

    rows = []
    for block_id, block in blocks.items():
        chars = block["chars"]
        if not chars or any(character is None for character in chars):
            raise ValueError("Qdrant chunks do not cover a complete narrative section")
        identity = json.dumps([revision.collection_id, revision.document_id,
                               revision.revision_id, block_id], ensure_ascii=False, separators=(",", ":"))
        section_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        rows.append((section_id, revision.collection_id, revision.document_id, revision.revision_id,
                     block_id, "".join(chars), json.dumps(block["source"], ensure_ascii=False),
                     json.dumps({"chunks": block["metadata"]}, ensure_ascii=False)))
    return rows


def backfill_narrative_sections(*, connection_factory: Callable[[], Any], qdrant: Any,
                                collection_name: str, batch_size: int = 128) -> dict[str, int]:
    """Write full-section rows for current active vector manifests and verify source stability."""
    if not collection_name or batch_size <= 0:
        raise ValueError("A Qdrant collection and positive batch size are required")
    expected = _active_vector_manifest(connection_factory)
    from qdrant_client.models import FieldCondition, Filter, MatchValue

    section_count = 0
    chunk_count = 0
    for revision, identifiers in expected.items():
        if not identifiers:
            continue
        points = []
        offset = None
        scope_filter = Filter(must=[
            FieldCondition(key="collection_id", match=MatchValue(value=revision.collection_id)),
            FieldCondition(key="document_id", match=MatchValue(value=revision.document_id)),
            FieldCondition(key="revision_id", match=MatchValue(value=revision.revision_id)),
        ])
        while True:
            page, next_offset = qdrant.scroll(
                collection_name=collection_name, scroll_filter=scope_filter, limit=batch_size,
                offset=offset, with_payload=True, with_vectors=False,
            )
            points.extend(page)
            if next_offset is None:
                break
            if not page:
                raise RuntimeError("Qdrant returned an empty page with a continuation offset")
            offset = next_offset
        rows = _section_rows(points, revision, identifiers)
        with connection_factory() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM ingestion_narrative_sections WHERE collection_id=%s "
                "AND document_id=%s AND revision_id=%s",
                (revision.collection_id, revision.document_id, revision.revision_id),
            )
            cursor.executemany(
                "INSERT INTO ingestion_narrative_sections "
                "(section_id, collection_id, document_id, revision_id, block_id, text, source, metadata) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb)", rows,
            )
        section_count += len(rows)
        chunk_count += len(identifiers)
    if _active_vector_manifest(connection_factory) != expected:
        raise RuntimeError("Active revisions changed during section backfill; rerun before relying on coverage")
    return {"active_revisions": len(expected), "active_chunks": chunk_count,
            "narrative_sections": section_count}


def main() -> None:
    """Backfill PostgreSQL sections from the configured Qdrant collection."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-size", type=int, default=128)
    arguments = parser.parse_args()
    settings = Settings.load(env_file=Path(".env"))
    values = settings.values
    postgres_dsn = values.get("POSTGRES_DSN", "").strip()
    qdrant_url = values.get("QDRANT_URL", "").strip()
    collection_name = values.get("QDRANT_COLLECTION", "").strip()
    if not postgres_dsn or not qdrant_url or not collection_name:
        raise SystemExit("POSTGRES_DSN, QDRANT_URL, and QDRANT_COLLECTION are required")
    import psycopg
    from qdrant_client import QdrantClient

    client = QdrantClient(url=qdrant_url)
    try:
        result = backfill_narrative_sections(
            connection_factory=lambda: psycopg.connect(postgres_dsn), qdrant=client,
            collection_name=collection_name, batch_size=arguments.batch_size,
        )
        print(json.dumps(result, sort_keys=True))
    finally:
        client.close()


if __name__ == "__main__":
    main()
