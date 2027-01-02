"""NITI-style entity planning, bounded graph traversal, and source chunk resolution."""

import json
from typing import Any

from app.retrieval.evidence import Evidence
from app.retrieval.scope import RequestScope


def search_graph(driver: Any, database: str, qdrant: Any, qdrant_collection: str,
                 query_terms: tuple[str, ...], depth: int, scope: RequestScope, limit: int) -> list[Evidence]:
    """Match fact evidence or entities and return their persisted source chunks.

    As in NITI Aayog, graph results lead back to source chunk text. This uses
    persisted typed facts and avoids accepting model-generated Cypher.
    """
    if (limit <= 0 or not 1 <= depth <= 3 or not query_terms
            or any(not term.strip() for term in query_terms)):
        raise ValueError("Graph search requires terms, a supported depth and a positive limit")
    revisions = {
        (revision.collection_id, revision.document_id, revision.revision_id, revision.data_scope): revision
        for revision in scope.revisions
    }
    facts: list[tuple[Any, dict[str, Any]]] = []
    if revisions:
        revision_params = [
            {"collection_id": item.collection_id, "document_id": item.document_id,
             "revision_id": item.revision_id, "data_scope": item.data_scope}
            for item in revisions.values()
        ]
        with driver.session(database=database) as session:
            records = session.run(
                "UNWIND $revision_scopes AS revision "
                "MATCH (start:IngestionEntity) "
                "WHERE start.collection_id = revision.collection_id "
                "AND any(term IN $terms WHERE toLower(start.name) CONTAINS toLower(term) "
                "OR toLower(term) CONTAINS toLower(start.name)) "
                "WITH revision, collect(DISTINCT start)[0..$entity_limit] AS starts "
                "UNWIND starts AS start "
                f"MATCH path = (start)-[facts*1..{depth}]-(neighbor:IngestionEntity) "
                "WHERE all(fact IN facts WHERE fact.collection_id = revision.collection_id "
                "AND fact.document_id = revision.document_id AND fact.revision_id = revision.revision_id "
                "AND coalesce(fact.data_scope, 'shared') = revision.data_scope) "
                "UNWIND facts AS relation "
                "RETURN DISTINCT revision.collection_id AS collection_id, revision.document_id AS document_id, "
                "revision.revision_id AS revision_id, revision.data_scope AS data_scope, "
                "relation.chunk_id AS chunk_id, relation.evidence AS evidence, "
                "startNode(relation).entity_type AS source_type, startNode(relation).name AS source_name, "
                "type(relation) AS relation_type, endNode(relation).entity_type AS target_type, "
                "endNode(relation).name AS target_name "
                "ORDER BY chunk_id LIMIT $limit",
                revision_scopes=revision_params, terms=list(query_terms), entity_limit=20, limit=limit,
            ).data()
        facts = [
            (revisions[(record["collection_id"], record["document_id"], record["revision_id"], record["data_scope"])], record)
            for record in records
        ]
    chunk_ids = list(dict.fromkeys(str(record["chunk_id"]) for _, record in facts))
    chunks = {str(point.id): point for point in qdrant.retrieve(
        collection_name=qdrant_collection, ids=chunk_ids, with_payload=True, with_vectors=False,
    )} if chunk_ids else {}
    results = []
    for revision, record in facts:
        chunk = chunks.get(str(record["chunk_id"]))
        if chunk is None:
            continue
        payload = chunk.payload or {}
        if (payload.get("collection_id"), payload.get("document_id"), payload.get("revision_id")) != (
            revision.collection_id, revision.document_id, revision.revision_id
        ):
            continue
        if payload.get("data_scope", "shared") != revision.data_scope:
            continue
        fact = {"source_type": record["source_type"], "source_name": record["source_name"],
                "relation": record["relation_type"], "target_type": record["target_type"],
                "target_name": record["target_name"], "evidence": record["evidence"]}
        source_chunk = {"chunk_id": str(record["chunk_id"]),
                        "text": str(payload.get("text", "")),
                        "location": payload.get("source", {})}
        results.append(Evidence(
            evidence_id=str(record["chunk_id"]), kind="graph",
            collection_id=revision.collection_id, document_id=revision.document_id,
            revision_id=revision.revision_id,
            source={"chunk_id": str(record["chunk_id"]), "location": payload.get("source", {}),
                    "graph_nodes": [{"entity_type": fact["source_type"], "name": fact["source_name"]},
                                    {"entity_type": fact["target_type"], "name": fact["target_name"]}],
                    "graph_fact": fact, "source_chunk": source_chunk},
            content=(f"Graph fact: ({fact['source_type']}) {fact['source_name']} "
                     f"-[{fact['relation']}]-> ({fact['target_type']}) {fact['target_name']}\n"
                     f"Supporting source chunk: {source_chunk['text']}"),
        ))
    return results


def plan_graph_query(responses_client: Any, model: str, query: str, prompt: str,
                     maximum_depth: int = 3) -> tuple[tuple[str, ...], int]:
    """Plan fuzzy-match terms and traversal depth with a safe NITI-style fallback."""
    if not model or not query.strip() or not prompt.strip() or not 1 <= maximum_depth <= 3:
        raise ValueError("Graph planning requires a query, configured prompt, model and depth from one to three")
    try:
        response = responses_client.responses.create(
            model=model,
            instructions=prompt + "\n\nExtract concise entity names and useful synonyms for graph matching. "
                         "Choose one hop for a direct fact, two for one intermediate relationship, "
                         "and three only for a question that needs a longer connection. Return only the requested JSON.",
            input=query,
            text={"format": {"type": "json_schema", "name": "graph_retrieval_plan", "strict": True,
                "schema": {"type": "object", "properties": {
                    "entities": {"type": "array", "items": {"type": "string"}},
                    "depth": {"type": "integer"}},
                    "required": ["entities", "depth"], "additionalProperties": False}}},
        )
        if getattr(response, "status", None) != "completed" or not response.output_text:
            raise ValueError("Graph retrieval planner returned incomplete output")
        plan = json.loads(response.output_text)
        entities = plan.get("entities") if isinstance(plan, dict) else None
        depth = plan.get("depth") if isinstance(plan, dict) else None
        if (not isinstance(entities, list)
                or any(not isinstance(term, str) or not term.strip() for term in entities)
                or not entities or len(entities) > 12 or type(depth) is not int or depth < 1):
            raise ValueError("Graph retrieval plan is invalid")
        return tuple(dict.fromkeys(entities)), min(depth, maximum_depth)
    except Exception:
        # NITI's retriever falls back to matching the original query at one hop.
        # Keep the fallback inside the caller's already authorized revision scope.
        return (query,), 1
