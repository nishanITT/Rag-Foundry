"""PostgreSQL-backed full-section literal search for authorized active revisions."""

import json
from typing import Any

from app.retrieval.evidence import Evidence
from app.retrieval.qdrant_search import _literal_match
from app.retrieval.scope import RequestScope, RevisionScope


def _scope_predicate(scope: RequestScope, alias: str) -> tuple[str, list[str]]:
    pairs = []
    values = []
    for revision in scope.revisions:
        pairs.append(f"({alias}.collection_id=%s AND {alias}.document_id=%s AND "
                     f"{alias}.revision_id=%s AND {alias}.data_scope=%s)")
        values.extend((revision.collection_id, revision.document_id, revision.revision_id, revision.data_scope))
    return "(" + " OR ".join(pairs) + ")", values


def legacy_vector_revisions(connection: Any, scope: RequestScope) -> tuple[RevisionScope, ...]:
    """Return active revisions with vector chunks but no persisted section text."""
    if not scope.revisions:
        return ()
    predicate, values = _scope_predicate(scope, "j")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT d.collection_id, d.document_id::text, d.active_revision_id::text, d.data_scope "
            "FROM ingestion_documents d "
            "JOIN ingestion_jobs j ON j.job_id=d.active_job_id AND j.status='published' "
            "JOIN ingestion_stage_manifests m ON m.job_id=d.active_job_id AND m.stage='vectors' AND m.output_count>0 "
            f"WHERE {predicate} AND NOT EXISTS (SELECT 1 FROM ingestion_narrative_sections s "
            "WHERE s.collection_id=d.collection_id AND s.document_id=d.document_id::text "
            "AND s.revision_id=d.active_revision_id::text) "
            "ORDER BY d.collection_id, d.document_id, d.active_revision_id",
            values,
        )
        return tuple(RevisionScope(*row) for row in cursor.fetchall())


def section_literal_search(connection: Any, phrase: str, scope: RequestScope, limit: int,
                           scan_limit: int,
                           metadata_filter: dict[str, Any] | None = None
                           ) -> tuple[list[Evidence], int, bool, int]:
    """Find literal phrases across full narrative blocks and report bounded coverage."""
    if not phrase.strip() or limit <= 0 or scan_limit <= 0:
        raise ValueError("Section search requires a phrase and positive limits")
    if not scope.revisions:
        return [], 0, True, 0
    predicate, values = _scope_predicate(scope, "s")
    filters = []
    filter_values = []
    for field, selected in (metadata_filter or {}).items():
        if not isinstance(field, str) or not field or field.startswith("__"):
            raise ValueError("Invalid metadata filter field")
        choices = selected if isinstance(selected, list) else [selected]
        if not choices:
            raise ValueError("Metadata filter values cannot be empty")
        filters.append(
            "(" + " OR ".join(
                "(entry.value @> %s::jsonb OR entry.value @> %s::jsonb)" for _ in choices
            ) + ")"
        )
        for value in choices:
            filter_values.append(json.dumps({field: value}, ensure_ascii=False))
            filter_values.append(json.dumps({field: [value]}, ensure_ascii=False))
    where_metadata = (" AND EXISTS (SELECT 1 FROM jsonb_array_elements(" 
                      "COALESCE(s.metadata->'chunks', '[]'::jsonb)) AS entry(value) WHERE "
                      + " AND ".join(filters) + ")") if filters else ""
    escaped = phrase.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT s.section_id, s.collection_id, s.document_id::text, s.revision_id::text, "
            "s.text, s.source FROM ingestion_narrative_sections s "
            "JOIN ingestion_documents d ON d.collection_id=s.collection_id "
            "AND d.document_id::text=s.document_id AND d.active_revision_id::text=s.revision_id "
            "JOIN ingestion_jobs j ON j.job_id=d.active_job_id AND j.status='published' "
            f"WHERE {predicate} AND s.text ILIKE %s ESCAPE '!'{where_metadata} "
            "ORDER BY s.collection_id, s.document_id, s.revision_id, s.section_id LIMIT %s",
            [*values, f"%{escaped}%", *filter_values, scan_limit + 1],
        )
        rows = cursor.fetchall()
    complete = len(rows) <= scan_limit
    results = []
    for section_id, collection_id, document_id, revision_id, text, source in rows[:scan_limit]:
        if isinstance(source, str):
            source = json.loads(source)
        location = dict(source) if isinstance(source, dict) else {}
        match = _literal_match(text, phrase.strip())
        location["match_start"] = match[0] if match is not None else None
        location["match_end"] = match[1] if match is not None else None
        results.append(Evidence(
            evidence_id=str(section_id), kind="narrative_section",
            collection_id=collection_id, document_id=document_id, revision_id=revision_id,
            source={"section_id": str(section_id), "location": location}, content=text,
        ))
    return results[:limit], min(len(rows), scan_limit), complete, len(rows)
