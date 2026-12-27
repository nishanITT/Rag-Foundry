"""Compile schemas and extract validated graph facts with LlamaIndex."""

from typing import Any, Callable, Literal

from app.indexing.chunking.chunker import NarrativeChunk
from app.indexing.graph_store.facts import GraphEntity, GraphFact, validate_fact
from app.indexing.graph_store.schema import GraphSchema, validate_graph_schema


def _label(value: str) -> str:
    return value.replace(" ", "_").upper()


def build_extractor(schema_data: dict[str, Any], llm: Any,
                    extractor_factory: Callable[..., Any] | None = None,
                    prompt_factory: Callable[..., Any] | None = None) -> Any:
    """Compile directed triples and field descriptions for LlamaIndex."""
    schema = validate_graph_schema(schema_data)
    if extractor_factory is None:
        from llama_index.core.indices.property_graph import SchemaLLMPathExtractor
        extractor_factory = SchemaLLMPathExtractor
    if prompt_factory is None:
        from llama_index.core.prompts import PromptTemplate
        prompt_factory = PromptTemplate
    definitions = "\n".join(f"{_label(name)}: {description}" for name, description in schema.descriptions.items())
    prompt = prompt_factory(
        "Extract entities and relationships from the schema using only facts explicitly supported by the source.\n"
        "Entity definitions:\n" + definitions + "\nSource:\n{text}\n"
        "Extract at most {max_triplets_per_chunk} relationships."
    )
    entity_properties = [(prop["name"], prop["definition"])
                         for values in schema.entity_properties.values() for prop in values]
    relation_properties = [(prop["name"], prop["definition"])
                           for values in schema.relation_properties.values() for prop in values]
    return extractor_factory(
        llm=llm,
        extract_prompt=prompt,
        possible_entities=Literal.__getitem__(tuple(_label(name) for name in schema.entity_types)),
        possible_relations=Literal.__getitem__(tuple(_label(name) for name in schema.relation_types)),
        possible_entity_props=entity_properties or None,
        possible_relation_props=relation_properties or None,
        kg_validation_schema=[tuple(_label(part) for part in path) for path in sorted(schema.paths)],
        strict=False,
        raise_on_error=True,
    )


def extract_facts(extractor: Any, schema_data: dict[str, Any], chunks: list[NarrativeChunk]) -> list[GraphFact]:
    """Transform only narrative chunks and retain their IDs as fact evidence anchors."""
    if not chunks:
        return []
    from llama_index.core.graph_stores.types import KG_NODES_KEY, KG_RELATIONS_KEY
    from llama_index.core.schema import TextNode

    schema: GraphSchema = validate_graph_schema(schema_data)
    entity_types = {_label(value): value for value in schema.entity_types}
    relation_types = {_label(value): value for value in schema.relation_types}
    input_nodes = [TextNode(id_=chunk.chunk_id, text=chunk.text) for chunk in chunks]
    output_nodes = extractor(input_nodes)
    chunk_by_id = {chunk.chunk_id: chunk for chunk in chunks}
    facts = []
    for output_node in output_nodes:
        chunk_id = output_node.node_id
        chunk = chunk_by_id.get(chunk_id)
        if chunk is None:
            raise ValueError("LlamaIndex returned an unknown narrative chunk")
        entities = {}
        for entity in output_node.metadata.get(KG_NODES_KEY, []):
            entity_type = entity_types.get(entity.label)
            if entity_type is None:
                continue
            entities[entity.id] = GraphEntity(entity.name, entity_type, dict(entity.properties))
        for relation in output_node.metadata.get(KG_RELATIONS_KEY, []):
            relation_type = relation_types.get(relation.label)
            source = entities.get(relation.source_id)
            target = entities.get(relation.target_id)
            if relation_type is None or source is None or target is None:
                continue
            fact = GraphFact(source, relation_type, target, dict(relation.properties), chunk_id, chunk.text)
            try:
                facts.append(validate_fact(fact, schema, chunk.text))
            except ValueError:
                continue
    return facts
