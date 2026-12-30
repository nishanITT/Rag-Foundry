"""Single-LLM-call refinement of prompts, tool descriptions, and domain knowledge."""

from __future__ import annotations

import json
from typing import Any

from app.retrieval.domain_knowledge import validate_domain_knowledge


def collect_workspace_context(connection: Any, collection_id: str, *, data_scopes: tuple[str, ...] = ("shared",), max_sections: int = 18) -> dict[str, Any]:
    """Read a bounded snapshot of published documents, tables, narrative samples, and graph schema."""
    documents: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    excerpts: list[dict[str, Any]] = []
    graph_schema: dict[str, Any] | None = None

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT d.document_id::text, j.original_filename "
            "FROM ingestion_documents d "
            "JOIN ingestion_jobs j ON j.job_id = d.active_job_id AND j.status = 'published' "
            "WHERE d.collection_id = %s AND d.data_scope = ANY(%s) "
            "ORDER BY j.original_filename",
            (collection_id, list(data_scopes)),
        )
        for doc_id, filename in cursor.fetchall():
            documents.append({"document_id": str(doc_id), "filename": str(filename)})

        cursor.execute(
            "SELECT j.original_filename, c.title, c.row_count, c.metadata, c.generated_description "
            "FROM ingestion_table_catalog c "
            "JOIN ingestion_documents d ON d.collection_id = c.collection_id "
            "AND d.document_id::text = c.document_id AND d.active_revision_id::text = c.revision_id "
            "JOIN ingestion_jobs j ON j.job_id = d.active_job_id AND j.status = 'published' "
            "WHERE c.collection_id = %s AND d.data_scope = ANY(%s) AND c.row_count > 0 "
            "ORDER BY c.origin = 'worksheet' DESC, c.row_count DESC, c.title LIMIT 12",
            (collection_id, list(data_scopes)),
        )
        for filename, title, row_count, metadata, desc in cursor.fetchall():
            cols = []
            if isinstance(metadata, dict):
                for col in metadata.get("columns") or []:
                    if isinstance(col, dict) and isinstance(col.get("name"), str):
                        cols.append(col["name"])
            tables.append({
                "filename": str(filename),
                "title": str(title or ""),
                "row_count": int(row_count or 0),
                "columns": cols[:16],
                "description": str(desc or "")[:180],
            })

        cursor.execute(
            "SELECT j.original_filename, left(s.text, 320) "
            "FROM ingestion_narrative_sections s "
            "JOIN ingestion_documents d ON d.collection_id = s.collection_id "
            "AND d.document_id::text = s.document_id AND d.active_revision_id::text = s.revision_id "
            "JOIN ingestion_jobs j ON j.job_id = d.active_job_id AND j.status = 'published' "
            "WHERE s.collection_id = %s AND d.data_scope = ANY(%s) AND length(trim(s.text)) >= 60 "
            "ORDER BY s.section_id LIMIT %s",
            (collection_id, list(data_scopes), max_sections),
        )
        for filename, snippet in cursor.fetchall():
            excerpts.append({"filename": str(filename), "excerpt": str(snippet).strip()})

        try:
            cursor.execute(
                "SELECT graph_schema FROM workspace_graph_schemas WHERE collection_id = %s",
                (collection_id,),
            )
            row = cursor.fetchone()
            if row and isinstance(row[0], dict):
                graph_schema = {
                    "entity_types": row[0].get("entity_types") or [],
                    "relation_types": row[0].get("relation_types") or [],
                }
        except Exception:
            graph_schema = None

    return {
        "collection_id": collection_id,
        "documents": documents,
        "tables": tables,
        "narrative_excerpts": excerpts,
        "graph_schema": graph_schema,
    }


def _dedupe_terms(raw_terms: Any, fallback_terms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    candidates: list[Any] = []
    if isinstance(raw_terms, list):
        candidates.extend(raw_terms)
    candidates.extend(fallback_terms)
    for item in candidates:
        if not isinstance(item, dict):
            continue
        term = str(item.get("term") or "").strip()
        definition = str(item.get("definition") or "").strip()
        raw_aliases = item.get("aliases")
        aliases = [
            str(a).strip() for a in (raw_aliases if isinstance(raw_aliases, list) else [])
            if isinstance(a, str) and a.strip()
        ]
        if not term or not definition:
            continue
        key = term.casefold()
        if key in seen:
            continue
        seen.add(key)
        merged.append({"term": term, "definition": definition, "aliases": aliases})
    return merged[:40]


def refine_configuration_with_llm(
    *,
    responses_client: Any,
    model: str,
    configuration: dict[str, Any],
    workspace_context: dict[str, Any],
    validate_fn: Any,
) -> dict[str, Any]:
    """Refine prompts, tool descriptions, and domain glossary in one LLM call."""
    if not model:
        raise ValueError("A model must be configured to refine prompts and domain knowledge")

    registered_tools = sorted(configuration["tool_descriptions"].keys())
    instructions = (
        "You are an expert RAG configuration architect. In ONE JSON response, refine the user's "
        "retrieval configuration using ONLY the real workspace documents, tables, graph schema, and "
        "narrative excerpts supplied below.\n"
        "Goals:\n"
        "1. Refine system_prompt so the assistant ALWAYS calls at least one tool before answering "
        "factual questions, prefers query_tables for numeric/ranking/aggregation questions, cites "
        "exact evidence IDs, and never invents facts not in sources.\n"
        "2. Refine graph_planning_prompt using the actual entity and relation types present.\n"
        "3. Refine table_planning_prompt referencing the real table titles and column names.\n"
        "4. Refine tool_descriptions for EVERY registered tool key so the model picks the right tool.\n"
        "5. Build a rich domain_configuration glossary (terms, clear definitions, aliases/acronyms) "
        "grounded strictly in the workspace documents. Preserve useful user-provided terms.\n"
        "Return ONLY a valid JSON object with exact keys:\n"
        '{"system_prompt": string, "graph_planning_prompt": string, "table_planning_prompt": string, '
        '"tool_descriptions": {tool_name: string}, '
        '"domain_terms": [{"term": string, "definition": string, "aliases": [string]}], '
        '"refinement_notes": string}'
    )
    payload = {
        "user_configuration": {
            "system_prompt": configuration["system_prompt"],
            "graph_planning_prompt": configuration["graph_planning_prompt"],
            "table_planning_prompt": configuration["table_planning_prompt"],
            "tool_descriptions": configuration["tool_descriptions"],
            "enabled_tools": configuration["enabled_tools"],
            "existing_domain_terms": configuration["domain_configuration"].get("terms", []),
        },
        "registered_tools": registered_tools,
        "workspace_context": workspace_context,
    }
    response = responses_client.responses.create(
        model=model,
        instructions=instructions,
        input=json.dumps(payload, ensure_ascii=False),
        text={"format": {"type": "json_object"}},
    )
    if getattr(response, "status", None) != "completed" or not getattr(response, "output_text", None):
        raise RuntimeError("Configuration refinement returned an incomplete response")
    parsed = json.loads(response.output_text)
    if not isinstance(parsed, dict):
        raise ValueError("Configuration refinement output must be a JSON object")

    refined_descriptions = dict(configuration["tool_descriptions"])
    candidate_descriptions = parsed.get("tool_descriptions")
    if isinstance(candidate_descriptions, dict):
        for tool_name in registered_tools:
            val = candidate_descriptions.get(tool_name)
            if isinstance(val, str) and val.strip():
                refined_descriptions[tool_name] = val.strip()

    existing_terms = list(configuration["domain_configuration"].get("terms", []))
    refined_terms = _dedupe_terms(parsed.get("domain_terms"), existing_terms)
    domain_config = {
        "version": str(configuration["domain_configuration"].get("version") or "domain-1").strip() or "domain-1",
        "terms": refined_terms,
    }
    validate_domain_knowledge(domain_config)

    refined_config = {
        **configuration,
        "system_prompt": (
            parsed["system_prompt"].strip()
            if isinstance(parsed.get("system_prompt"), str) and parsed["system_prompt"].strip()
            else configuration["system_prompt"]
        ),
        "graph_planning_prompt": (
            parsed["graph_planning_prompt"].strip()
            if isinstance(parsed.get("graph_planning_prompt"), str) and parsed["graph_planning_prompt"].strip()
            else configuration["graph_planning_prompt"]
        ),
        "table_planning_prompt": (
            parsed["table_planning_prompt"].strip()
            if isinstance(parsed.get("table_planning_prompt"), str) and parsed["table_planning_prompt"].strip()
            else configuration["table_planning_prompt"]
        ),
        "tool_descriptions": refined_descriptions,
        "domain_configuration": domain_config,
    }
    validate_fn(refined_config)
    notes = str(parsed.get("refinement_notes") or "Refined prompts, tool descriptions, and domain glossary from workspace documents.").strip()
    return {
        "configuration": refined_config,
        "refinement_notes": notes,
        "source_summary": {
            "documents_checked": len(workspace_context.get("documents") or []),
            "tables_checked": len(workspace_context.get("tables") or []),
            "excerpts_checked": len(workspace_context.get("narrative_excerpts") or []),
            "domain_terms_count": len(refined_terms),
        },
    }
