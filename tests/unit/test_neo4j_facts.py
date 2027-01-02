import json
from dataclasses import replace
from pathlib import Path
from contextlib import contextmanager
import pytest

from app.models.contracts import ParsedDocument
from app.indexing.graph_store.facts import GraphEntity, GraphFact
from app.indexing.graph_store.schema import validate_graph_schema
from app.indexing.graph_store.neo4j_store import write_facts


class Driver:
    def __init__(self, readback_ids=None):
        self.records = []
        self.query = ""
        self.readback_ids = readback_ids
        self.readback_scope = None

    @contextmanager
    def session(self, database):
        yield self

    def execute_write(self, callback):
        callback(self)

    def run(self, query, **kwargs):
        if "fact_ids" in kwargs:
            self.readback_scope = (kwargs["collection_id"], kwargs["document_id"],
                                   kwargs["revision_id"], kwargs["data_scope"])
            ids = self.readback_ids if self.readback_ids is not None else [item["id"] for item in self.records]
            return Readback(ids)
        self.query = query
        self.records.extend(kwargs["facts"])
        return self

    def consume(self):
        pass


class Readback:
    def __init__(self, ids):
        self.ids = ids

    def data(self):
        return [{"id": value} for value in self.ids]


def test_validation_precedes_transaction_and_ids_are_stable():
    schema = validate_graph_schema(json.loads((Path(__file__).resolve().parents[2] / "config/graph-schema.example.json").read_text()))
    document = ParsedDocument("c", "d", "r", (), ())
    fact = GraphFact(GraphEntity("Measure", "Indicator", {}), "REPORTED_IN", GraphEntity("Report", "Publication", {}), {}, "chunk", "Measure in Report")
    driver = Driver()
    with pytest.raises(ValueError):
        write_facts(driver, "database", document, schema, [fact], {"chunk": "unrelated"})
    assert driver.records == []
    first = write_facts(driver, "database", document, schema, [fact], {"chunk": fact.evidence})
    second = write_facts(driver, "database", document, schema, [fact], {"chunk": fact.evidence})
    assert first == second
    assert driver.records[0]["revision_id"] == "r"
    assert driver.records[0]["source_id"] != driver.records[0]["target_id"]
    assert "REPORTED_IN" in driver.query and "MERGE (source)-[relation:" in driver.query
    assert ":IngestionFact" not in driver.query
    assert driver.readback_scope == ("c", "d", "r", "shared")


def test_confidential_scope_is_written_and_verified_in_neo4j_facts():
    schema = validate_graph_schema(json.loads((Path(__file__).resolve().parents[2] / "config/graph-schema.example.json").read_text()))
    document = replace(ParsedDocument("c", "d", "r", (), ()), data_scope="confidential")
    fact = GraphFact(GraphEntity("Measure", "Indicator", {}), "REPORTED_IN",
                     GraphEntity("Report", "Publication", {}), {}, "chunk", "Measure in Report")
    driver = Driver()

    write_facts(driver, "database", document, schema, [fact], {"chunk": fact.evidence})

    assert driver.records[0]["data_scope"] == "confidential"
    assert driver.readback_scope == ("c", "d", "r", "confidential")
    assert "relation.data_scope" in driver.query


def test_missing_neo4j_readback_fails_the_graph_stage():
    schema = validate_graph_schema(json.loads((Path(__file__).resolve().parents[2] / "config/graph-schema.example.json").read_text()))
    document = ParsedDocument("c", "d", "r", (), ())
    fact = GraphFact(GraphEntity("Measure", "Indicator", {}), "REPORTED_IN", GraphEntity("Report", "Publication", {}), {}, "chunk", "Measure in Report")
    driver = Driver(readback_ids=[])

    with pytest.raises(RuntimeError, match="Neo4j read-back"):
        write_facts(driver, "database", document, schema, [fact], {"chunk": fact.evidence})

