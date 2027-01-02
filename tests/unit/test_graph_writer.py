import json
from pathlib import Path
from types import SimpleNamespace

from app.indexing.graph_store.writer import build_graph_writer


class Responses:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(status="completed", output_text="[]")


class Client:
    def __init__(self):
        self.responses = Responses()


def test_graph_writer_uses_responses_llm_and_passes_validated_facts(monkeypatch):
    schema = json.loads((Path(__file__).resolve().parents[2] / "config/graph-schema.example.json").read_text())
    client = Client()
    captured = {}

    def extractor_factory(**options):
        captured["llm"] = options["llm"]
        return object()

    def write_facts(driver, database, document, validated_schema, facts, source_chunks):
        captured.update({"driver": driver, "database": database, "document": document,
                         "schema": validated_schema, "facts": facts, "source_chunks": source_chunks})
        return ["fact-1"]

    monkeypatch.setattr("app.indexing.graph_store.writer.extract_facts", lambda *args: ["fact"])
    monkeypatch.setattr("app.indexing.graph_store.writer.write_facts", write_facts)
    graph_driver = object()
    writer = build_graph_writer(
        responses_client=client,
        model="configured-model",
        neo4j_driver=graph_driver,
        neo4j_database="ingestion",
        extractor_factory=extractor_factory,
        prompt_factory=lambda text: text,
    )
    document = SimpleNamespace(collection_id="c")
    chunk = SimpleNamespace(chunk_id="chunk-1", text="evidence")

    assert writer(document, [chunk], {}, schema) == ["fact-1"]
    assert captured["llm"].complete("graph prompt").text == "[]"
    assert client.responses.calls == [{"model": "configured-model", "input": "graph prompt"}]
    assert captured["driver"] is graph_driver
    assert captured["database"] == "ingestion"
    assert captured["source_chunks"] == {"chunk-1": "evidence"}
