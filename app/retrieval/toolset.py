"""Build the single agent's configured domain, narrative, and graph tools."""

from typing import Any

from app.retrieval.domain_knowledge import build_domain_knowledge_handler
from app.retrieval.graph_search import plan_graph_query, search_graph
from app.retrieval.qdrant_search import hybrid_search, lexical_search, literal_search
from app.retrieval.registry import ToolDefinition, ToolRegistry
from app.retrieval.section_search import legacy_vector_revisions, section_literal_search
from app.retrieval.table_query import query_tables
from app.retrieval.scope import RequestScope, restrict_scope


def build_tool_registry(*, postgres: Any, responses_client: Any, extraction_model: str,
                        qdrant: Any, qdrant_collection: str, neo4j: Any,
                        neo4j_database: str, embedding_client: Any, embedding_model: str,
                        embedding_dimensions: int, lexical_encoder: Any,
                        graph_planning_prompt: str, table_planning_prompt: str,
                        tool_descriptions: dict[str, str], domain_configuration: dict[str, Any],
                        enabled: frozenset[str],
                        filterable_fields: frozenset[str], maximum_results: int = 10,
                        reranker: Any | None = None, candidate_limit: int = 40,
                        reranker_candidate_limit: int = 40,
                        document_narrow_scan_limit: int = 5000,
                        hnsw_ef_search: int | None = None, graph_max_depth: int = 3,
                        extra_tools: tuple[ToolDefinition, ...] = ()) -> ToolRegistry:
    """Bind adapters and request bounds to a validated, code-owned registry."""
    if (maximum_results <= 0 or candidate_limit < maximum_results or reranker_candidate_limit <= 0
            or document_narrow_scan_limit <= 0
            or not 1 <= graph_max_depth <= 3
            or not graph_planning_prompt.strip() or not table_planning_prompt.strip()
            or not isinstance(tool_descriptions, dict)):
        raise ValueError("Retrieval budgets and frontend-configured prompts are required")

    def narrative(scope, arguments):
        scope = restrict_scope(scope, arguments.get("document_scope"))
        query = arguments.get("query")
        limit = arguments.get("limit")
        filters = arguments.get("metadata_filters")
        if not isinstance(query, str) or not query.strip() or type(limit) is not int or limit <= 0:
            raise ValueError("Narrative query or result limit is invalid")
        limit = min(limit, maximum_results)
        if not isinstance(filters, list):
            raise ValueError("Narrative metadata filters must be a list")
        metadata = {}
        for item in filters:
            if (not isinstance(item, dict) or set(item) != {"field", "value"}
                    or not isinstance(item["field"], str) or item["field"] not in filterable_fields
                    or type(item["value"]) not in {str, int, float, bool}):
                raise ValueError("Narrative metadata filter is not configured")
            metadata.setdefault(item["field"], []).append(item["value"])
        if set(metadata) - filterable_fields:
            raise ValueError("Narrative metadata filter is not configured")
        response = embedding_client.embeddings.create(
            model=embedding_model, input=[query], dimensions=embedding_dimensions,
            encoding_format="float",
        )
        vector = response.data[0].embedding
        sparse = lexical_encoder.encode_query(query)
        fusion_limit = min(candidate_limit, max(limit * 4, limit))
        candidates = hybrid_search(qdrant, qdrant_collection, vector, sparse, scope, fusion_limit,
                                   metadata_filter=metadata, candidate_limit=candidate_limit,
                                   hnsw_ef_search=hnsw_ef_search)
        if reranker is not None:
            return reranker.rerank(query, candidates[:reranker_candidate_limit], limit)
        return candidates[:limit]

    def graph(scope, arguments):
        scope = restrict_scope(scope, arguments.get("document_scope"))
        query, limit = arguments.get("query"), arguments.get("limit")
        if not isinstance(query, str) or not query.strip() or type(limit) is not int or limit <= 0:
            raise ValueError("Graph query or result limit is invalid")
        limit = min(limit, maximum_results)
        terms, depth = plan_graph_query(responses_client, extraction_model, query,
                                        graph_planning_prompt, graph_max_depth)
        candidate_limit_for_query = min(candidate_limit, max(limit * 4, limit))
        graph_results = search_graph(neo4j, neo4j_database, qdrant, qdrant_collection,
                                     terms, depth, scope, candidate_limit_for_query)
        response = embedding_client.embeddings.create(
            model=embedding_model, input=[query], dimensions=embedding_dimensions,
            encoding_format="float",
        )
        vector_results = hybrid_search(
            qdrant, qdrant_collection, response.data[0].embedding,
            lexical_encoder.encode_query(query), scope, candidate_limit_for_query,
            candidate_limit=candidate_limit, hnsw_ef_search=hnsw_ef_search,
        )
        combined = []
        seen = set()
        for index in range(max(len(graph_results), len(vector_results))):
            for results in (graph_results, vector_results):
                if index < len(results) and results[index].evidence_id not in seen:
                    combined.append(results[index])
                    seen.add(results[index].evidence_id)
                    if len(combined) >= reranker_candidate_limit:
                        break
            if len(combined) >= reranker_candidate_limit:
                break
        if reranker is not None:
            return reranker.rerank(query, combined, limit)
        return combined[:limit]

    def tables(scope, arguments):
        scope = restrict_scope(scope, arguments.get("document_scope"))
        query, limit = arguments.get("query"), arguments.get("limit")
        if not isinstance(query, str) or not query.strip() or type(limit) is not int or limit <= 0:
            raise ValueError("Table query or result limit is invalid")
        limit = min(limit, maximum_results)
        return query_tables(postgres, responses_client, extraction_model, scope, query, table_planning_prompt,
                            maximum_rows=limit)

    def narrow(scope, arguments):
        query, limit = arguments.get("query"), arguments.get("limit")
        mode = arguments.get("mode")
        filters = arguments.get("metadata_filters")
        if (not isinstance(query, str) or not query.strip() or type(limit) is not int
                or limit <= 0 or not isinstance(mode, str)
                or mode not in {"literal", "lexical"}):
            raise ValueError("Narrowing query or result limit is invalid")
        limit = min(limit, maximum_results)
        if not isinstance(filters, list):
            raise ValueError("Narrowing metadata filters must be a list")
        metadata = {}
        for item in filters:
            if (not isinstance(item, dict) or set(item) != {"field", "value"}
                    or not isinstance(item["field"], str) or item["field"] not in filterable_fields
                    or type(item["value"]) not in {str, int, float, bool}):
                raise ValueError("Narrowing metadata filter is not configured")
            metadata.setdefault(item["field"], []).append(item["value"])
        if mode == "literal":
            candidates, scanned_sections, sections_complete, section_matches = section_literal_search(
                postgres, query, scope, limit, document_narrow_scan_limit, metadata_filter=metadata,
            )
            legacy_scope = RequestScope(scope.principal_id, scope.workspace_id,
                                        legacy_vector_revisions(postgres, scope), scope.data_scope)
            remaining_scan = max(0, document_narrow_scan_limit - scanned_sections)
            legacy_candidates, scanned_chunks, legacy_matches = [], 0, 0
            if legacy_scope.revisions and remaining_scan:
                legacy_candidates, scanned_chunks, _, legacy_matches = literal_search(
                    qdrant, qdrant_collection, query, legacy_scope, limit, remaining_scan,
                    metadata_filter=metadata,
                )
            candidates = (candidates + legacy_candidates)[:limit]
            match_count = section_matches + legacy_matches
            # Chunk fallback can find only within-chunk phrases, so it can never
            # make a pre-section revision a complete full-document literal scan.
            complete = sections_complete and not legacy_scope.revisions
            coverage = "complete" if complete else "partial"
            scanned = scanned_sections + scanned_chunks
        else:
            candidates = lexical_search(qdrant, qdrant_collection, lexical_encoder.encode_query(query),
                                        scope, limit, metadata_filter=metadata)
            scanned_sections, scanned_chunks = None, None
            scanned, coverage, match_count, complete = None, "ranked_candidates", None, False
        documents = {}
        for evidence in candidates:
            pair = (evidence.collection_id, evidence.document_id, evidence.revision_id)
            entry = documents.setdefault(pair, {"scope": {"collection_id": pair[0],
                                                            "document_id": pair[1],
                                                            "revision_id": pair[2]}, "matches": []})
            location = evidence.source.get("location", {})
            match_start = location.get("match_start") if isinstance(location, dict) else None
            excerpt_start = max(0, match_start - 120) if type(match_start) is int else 0
            if len(evidence.content) > 400:
                excerpt_start = min(excerpt_start, len(evidence.content) - 400)
            excerpt = evidence.content[excerpt_start:excerpt_start + 400]
            match = {"evidence_id": evidence.evidence_id, "source": evidence.source,
                     "excerpt": excerpt, "score": evidence.score}
            if evidence.kind == "narrative_section":
                match["section_id"] = evidence.evidence_id
            else:
                match["chunk_id"] = evidence.evidence_id
            entry["matches"].append(match)
        return {"coverage": coverage, "scanned_sections": scanned_sections,
                "scanned_chunks": scanned_chunks, "scanned_items": scanned, "match_count": match_count,
                "results_truncated": (not complete or match_count > limit) if mode == "literal" else None,
                "documents": list(documents.values())}

    document_scope_schema = {
        "type": ["array", "null"],
        "description": (
            "Pass null to search all authorized documents in the workspace. "
            "Only pass an array of exact {collection_id, document_id, revision_id} "
            "objects copied verbatim from narrow_documents output; never invent IDs."
        ),
        "items": {
            "type": "object",
            "properties": {
                "collection_id": {"type": "string"},
                "document_id": {"type": "string"},
                "revision_id": {"type": "string"},
            },
            "required": ["collection_id", "document_id", "revision_id"],
            "additionalProperties": False,
        },
    }
    metadata_filter_schema = {"type": "array", "items": {"type": "object", "properties": {
        "field": {"type": "string"}, "value": {"type": ["string", "number", "boolean"]}},
        "required": ["field", "value"], "additionalProperties": False}}

    def list_documents(scope: RequestScope, arguments: dict[str, Any]) -> dict[str, Any]:
        if arguments and any(value is not None for value in arguments.values()):
            raise ValueError("list_documents does not accept arguments")
        if not scope.revisions:
            return {"count": 0, "documents": []}
        doc_predicates = " OR ".join(
            "(d.collection_id = %s AND d.document_id::text = %s "
            "AND d.active_revision_id::text = %s AND d.data_scope = %s)"
            for _ in scope.revisions
        )
        tbl_predicates = " OR ".join(
            "(collection_id = %s AND document_id = %s "
            "AND revision_id = %s AND data_scope = %s)"
            for _ in scope.revisions
        )
        params: list[str] = []
        for rev in scope.revisions:
            params.extend((rev.collection_id, rev.document_id, rev.revision_id, rev.data_scope))
        with postgres.cursor() as cursor:
            cursor.execute(
                "SELECT d.collection_id, d.document_id::text, d.active_revision_id::text, "
                "d.data_scope, j.original_filename "
                "FROM ingestion_documents d "
                "JOIN ingestion_jobs j ON j.job_id = d.active_job_id AND j.status = 'published' "
                f"WHERE {doc_predicates} ORDER BY j.original_filename",
                tuple(params),
            )
            doc_rows = cursor.fetchall()
            cursor.execute(
                "SELECT collection_id, document_id, revision_id, table_id, title, row_count "
                "FROM ingestion_table_catalog "
                f"WHERE {tbl_predicates} ORDER BY title",
                tuple(params),
            )
            table_rows = cursor.fetchall()
        tables_by_rev: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for row in table_rows:
            if len(row) == 6:
                c_id, d_id, r_id, t_id, title, row_count = row
                entry = {"table_id": str(t_id), "title": title, "row_count": row_count}
            else:
                c_id, d_id, r_id, title, row_count = row
                entry = {"title": title, "row_count": row_count}
            tables_by_rev.setdefault((c_id, d_id, r_id), []).append(entry)
        documents = [
            {
                "collection_id": c_id,
                "document_id": d_id,
                "revision_id": r_id,
                "data_scope": d_scope,
                "filename": filename,
                "tables": tables_by_rev.get((c_id, d_id, r_id), []),
            }
            for c_id, d_id, r_id, d_scope, filename in doc_rows
        ]
        return {"count": len(documents), "documents": documents}

    definitions = (
        ToolDefinition("search_narrative", "Search authorized document chunks with dense HNSW and sparse BM25 fused by RRF.",
                       {"type": "object", "properties": {
                           "query": {"type": "string"}, "limit": {"type": "integer"},
                           "metadata_filters": metadata_filter_schema,
                           "document_scope": document_scope_schema},
                        "required": ["query", "limit", "metadata_filters", "document_scope"], "additionalProperties": False}, narrative),
        ToolDefinition("search_graph", "Find scoped knowledge graph facts and their source evidence snippets.",
                       {"type": "object", "properties": {"query": {"type": "string"},
                                                            "limit": {"type": "integer"},
                                                            "document_scope": document_scope_schema},
                        "required": ["query", "limit", "document_scope"], "additionalProperties": False}, graph),
        ToolDefinition("domain_lookup", "Look up an acronym, product phrase, or domain term in the published project glossary. Definitions are domain context, not document evidence.",
                       {"type": "object", "properties": {"query": {"type": "string"},
                                                            "limit": {"type": "integer"}},
                        "required": ["query", "limit"], "additionalProperties": False},
                       build_domain_knowledge_handler(domain_configuration)),
        ToolDefinition("query_tables", "Answer a structured-data question using one authorized catalog table and a bounded read-only query.",
                       {"type": "object", "properties": {"query": {"type": "string"},
                                                            "limit": {"type": "integer"},
                                                            "document_scope": document_scope_schema},
                        "required": ["query", "limit", "document_scope"], "additionalProperties": False}, tables),
        ToolDefinition("narrow_documents", "Search authorized files by exact literal phrase or BM25 terms and metadata, returning bounded excerpts and exact document revision scopes. Literal coverage reports when the scan limit truncates results.",
                       {"type": "object", "properties": {"query": {"type": "string"},
                                                            "limit": {"type": "integer"},
                                                            "mode": {"type": "string", "enum": ["literal", "lexical"]},
                                                            "metadata_filters": metadata_filter_schema},
                        "required": ["query", "limit", "mode", "metadata_filters"], "additionalProperties": False}, narrow),
        ToolDefinition("list_documents", "List all authorized published documents in the workspace along with their exact revision IDs and any cataloged Excel table names and row counts.",
                       {"type": "object", "properties": {},
                        "required": [], "additionalProperties": False}, list_documents),
    )
    if set(tool_descriptions) != {tool.name for tool in definitions} or any(
        not isinstance(description, str) or not description.strip()
        for description in tool_descriptions.values()
    ):
        raise ValueError("Frontend tool descriptions must cover every registered tool")
    definitions = tuple(ToolDefinition(tool.name, tool_descriptions[tool.name], tool.input_schema, tool.handler)
                        for tool in definitions)
    if extra_tools:
        extra_names = frozenset(tool.name for tool in extra_tools)
        return ToolRegistry(definitions + extra_tools, enabled | extra_names)
    return ToolRegistry(definitions, enabled)
