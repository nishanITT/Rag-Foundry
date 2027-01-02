import json
from pathlib import Path

import pytest
from llama_index.core.graph_stores.types import EntityNode, KG_NODES_KEY, KG_RELATIONS_KEY, Relation

from app.indexing.chunking.chunker import NarrativeChunk
from app.indexing.graph_store.llamaindex_extractor import extract_facts
from app.models.contracts import SourceLocation


def test_llamaindex_extraction_maps_chunk_anchored_facts_to_canon_schema():
    schema = json.loads(Path("config/graph-schema.example.json").read_text(encoding="utf-8"))
    chunk = NarrativeChunk("chunk-1", "The indicator Rural Water is reported in Annual Review.",
                           SourceLocation("block-1", page_number=2), 0, 52)

    class Extractor:
        def __call__(self, nodes):
            indicator = EntityNode(label="INDICATOR", name="Rural Water")
            publication = EntityNode(label="PUBLICATION", name="Annual Review")
            relation = Relation(label="REPORTED_IN", source_id=indicator.id, target_id=publication.id)
            nodes[0].metadata[KG_NODES_KEY] = [indicator, publication]
            nodes[0].metadata[KG_RELATIONS_KEY] = [relation]
            return nodes

    facts = extract_facts(Extractor(), schema, [chunk])
    assert len(facts) == 1
    assert facts[0].source.entity_type == "Indicator"
    assert facts[0].target.entity_type == "Publication"
    assert facts[0].chunk_id == chunk.chunk_id
    assert facts[0].evidence == chunk.text


def test_llamaindex_extraction_rejects_a_reversed_directed_path():
    schema = json.loads(Path("config/graph-schema.example.json").read_text(encoding="utf-8"))
    chunk = NarrativeChunk("chunk-1", "Annual Review reports Rural Water.",
                           SourceLocation("block-1"), 0, 33)

    class Extractor:
        def __call__(self, nodes):
            publication = EntityNode(label="PUBLICATION", name="Annual Review")
            indicator = EntityNode(label="INDICATOR", name="Rural Water")
            relation = Relation(label="REPORTED_IN", source_id=publication.id, target_id=indicator.id)
            nodes[0].metadata[KG_NODES_KEY] = [publication, indicator]
            nodes[0].metadata[KG_RELATIONS_KEY] = [relation]
            return nodes

    with pytest.raises(ValueError) as error:
        extract_facts(Extractor(), schema, [chunk])
    assert "directed validation schema" in str(error.value)
