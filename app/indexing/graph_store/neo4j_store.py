"""Persist directed, schema-validated relationships in Neo4j."""

import hashlib
import json
from typing import Any

from app.models.contracts import ParsedDocument
from app.indexing.graph_store.facts import GraphFact, validate_fact
from app.indexing.graph_store.schema import GraphSchema


def _cypher_type(value: str) -> str:
    parts = []
    for char in value:
        parts.append(char.upper() if char.isascii() and char.isalnum() else "_")
    label = "".join(parts).strip("_")
    if not label or not (label[0].isalpha() or label[0] == "_"):
        raise ValueError("Graph type cannot be used as a Neo4j relationship type")
    return label


def ensure_constraints(driver: Any, database: str) -> None:
    """Install the entity uniqueness constraint required by concurrent upserts."""
    with driver.session(database=database) as session:
        session.run(
            "CREATE CONSTRAINT ingestion_entity_id IF NOT EXISTS "
            "FOR (e:IngestionEntity) REQUIRE e.id IS UNIQUE"
        ).consume()


def delete_revision(driver: Any, database: str, collection_id: str,
                    document_id: str, revision_id: str) -> None:
    """Delete revision relationships and only their now-unconnected entities."""
    def delete(tx: Any) -> None:
        parameters = {
            "collection_id": collection_id,
            "document_id": document_id,
            "revision_id": revision_id,
        }
        result = tx.run(
            "MATCH (source:IngestionEntity)-[relation]->(target:IngestionEntity) "
            "WHERE relation.collection_id = $collection_id "
            "AND relation.document_id = $document_id AND relation.revision_id = $revision_id "
            "RETURN collect(DISTINCT source.id) + collect(DISTINCT target.id) AS entity_ids",
            **parameters,
        ).single()
        entity_ids = result["entity_ids"] if result else []
        tx.run(
            "MATCH (:IngestionEntity)-[relation]->(:IngestionEntity) "
            "WHERE relation.collection_id = $collection_id "
            "AND relation.document_id = $document_id AND relation.revision_id = $revision_id "
            "DELETE relation",
            **parameters,
        ).consume()
        tx.run(
            "UNWIND $entity_ids AS entity_id "
            "MATCH (entity:IngestionEntity {id: entity_id}) "
            "WHERE NOT (entity)--() DELETE entity",
            entity_ids=entity_ids,
        ).consume()

    with driver.session(database=database) as session:
        session.execute_write(delete)


def write_facts(driver: Any, database: str, document: ParsedDocument, schema: GraphSchema,
                facts: list[GraphFact], source_chunks: dict[str, str]) -> list[str]:
    """Validate all facts, then idempotently merge typed relationships in one transaction."""
    entity_types = {_cypher_type(value) for value in schema.entity_types}
    relation_types = {_cypher_type(value) for value in schema.relation_types}
    if len(entity_types) != len(schema.entity_types) or len(relation_types) != len(schema.relation_types):
        raise ValueError("Graph schema labels conflict after Neo4j normalization")
    records_by_relation: dict[str, list[dict[str, Any]]] = {}
    fact_ids = []
    for fact in facts:
        if fact.chunk_id not in source_chunks:
            raise ValueError("Graph fact references an unknown chunk")
        validated = validate_fact(fact, schema, source_chunks[fact.chunk_id])
        relation_type = _cypher_type(validated.relation)
        if relation_type not in relation_types:
            raise ValueError("Graph relation is not declared by the schema")
        identity = [document.collection_id, document.data_scope, document.document_id, document.revision_id,
                    validated.chunk_id, validated.source.entity_type, validated.source.name,
                    validated.relation, validated.target.entity_type, validated.target.name,
                    validated.evidence]
        fact_id = hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        source_identity = [document.collection_id, document.data_scope, validated.source.entity_type, validated.source.name]
        target_identity = [document.collection_id, document.data_scope, validated.target.entity_type, validated.target.name]
        source_id = hashlib.sha256(json.dumps(source_identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        target_id = hashlib.sha256(json.dumps(target_identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        record = {
            "id": fact_id,
            "collection_id": document.collection_id,
            "data_scope": document.data_scope,
            "document_id": document.document_id,
            "revision_id": document.revision_id,
            "chunk_id": validated.chunk_id,
            "evidence": validated.evidence,
            "source_name": validated.source.name,
            "source_type": validated.source.entity_type,
            "source_id": source_id,
            "source_properties": validated.source.properties,
            "target_id": target_id,
            "target_name": validated.target.name,
            "target_type": validated.target.entity_type,
            "target_properties": validated.target.properties,
            "relation_properties": validated.properties,
        }
        records_by_relation.setdefault(relation_type, []).append(record)
        fact_ids.append(fact_id)
    if len(set(fact_ids)) != len(fact_ids):
        raise ValueError("Duplicate graph facts")

    if not fact_ids:
        return []

    def write(transaction):
        for relation_type, records in records_by_relation.items():
            query = (
                "UNWIND $facts AS fact "
                "MERGE (source:IngestionEntity {id: fact.source_id}) "
                "SET source.collection_id = fact.collection_id, source.data_scope = fact.data_scope, source.name = fact.source_name, "
                "source.entity_type = fact.source_type SET source += fact.source_properties "
                "MERGE (target:IngestionEntity {id: fact.target_id}) "
                "SET target.collection_id = fact.collection_id, target.data_scope = fact.data_scope, target.name = fact.target_name, "
                "target.entity_type = fact.target_type SET target += fact.target_properties "
                f"MERGE (source)-[relation:`{relation_type}` {{id: fact.id}}]->(target) "
                "SET relation += fact.relation_properties, relation.collection_id = fact.collection_id, "
                "relation.data_scope = fact.data_scope, "
                "relation.document_id = fact.document_id, relation.revision_id = fact.revision_id, "
                "relation.chunk_id = fact.chunk_id, relation.evidence = fact.evidence"
            )
            transaction.run(query, facts=records).consume()

    with driver.session(database=database) as session:
        session.execute_write(write)
        stored = session.run(
            "UNWIND $fact_ids AS fact_id "
            "MATCH ()-[relation {id: fact_id}]->() "
            "WHERE relation.collection_id = $collection_id "
            "AND relation.document_id = $document_id "
            "AND relation.revision_id = $revision_id "
            "AND coalesce(relation.data_scope, 'shared') = $data_scope "
            "RETURN relation.id AS id",
            fact_ids=fact_ids,
            collection_id=document.collection_id,
            document_id=document.document_id,
            revision_id=document.revision_id,
            data_scope=document.data_scope,
        ).data()
    stored_ids = {str(record["id"]) for record in stored}
    if stored_ids != set(fact_ids):
        raise RuntimeError("Neo4j read-back did not return all expected revision-scoped graph facts")
    return fact_ids
