import json
from types import SimpleNamespace

import pytest

from app.indexing.chunking.chunker import NarrativeChunk
from app.indexing.graph_store.schema_suggester import GraphitiSchemaSuggester, _compile_schema
from app.models.contracts import SourceLocation


class FakeGraphiti:
    def __init__(self):
        self.episodes = []
        self.removed = []

    async def add_episode(self, **values):
        self.episodes.append(values)
        nodes = [
            SimpleNamespace(uuid="source", name="Ministry", labels=["Entity", "Institution"], summary="A ministry"),
            SimpleNamespace(uuid="target", name="Scheme A", labels=["Entity", "Program"], summary="A public scheme"),
        ]
        edges = [SimpleNamespace(
            source_node_uuid="source", target_node_uuid="target",
            relation_type="IMPLEMENTS", fact="The Ministry implements Scheme A.",
        )]
        episode_uuid = f"ep-{len(self.episodes)}"
        return SimpleNamespace(episode=SimpleNamespace(uuid=episode_uuid), nodes=nodes, edges=edges)

    async def remove_episode(self, **values):
        self.removed.append(values)


class FakeResponses:
    def __init__(self, output):
        self.output = output
        self.calls = []
        self.responses = self

    def create(self, **values):
        self.calls.append(values)
        return SimpleNamespace(status="completed", output_text=json.dumps(self.output))


def proposal_output():
    return {
        "entities": [
            {"name": "Institution", "definition": "A named government organization."},
            {"name": "Program", "definition": "A named government program."},
        ],
        "relations": ["IMPLEMENTS"],
        "paths": [{"source": "Institution", "relation": "IMPLEMENTS", "targets": ["Program"]}],
        "properties": [],
        "relation_properties": [],
        "entity_evidence": [
            {"entity": "Institution", "candidate_indexes": [0]},
            {"entity": "Program", "candidate_indexes": [0]},
        ],
        "path_evidence": [
            {"source": "Institution", "relation": "IMPLEMENTS", "target": "Program", "candidate_indexes": [0]},
        ],
    }


def chunk(index, text):
    return NarrativeChunk(str(index), text, SourceLocation("page-1"), 0, len(text))


def test_suggestion_uses_graphiti_candidates_and_returns_canon_schema_with_evidence():
    graphiti = FakeGraphiti()
    responses = FakeResponses(proposal_output())
    suggester = GraphitiSchemaSuggester(graphiti, responses, "groq-model", "text")

    proposal = suggester([chunk("c1", "The Ministry implements Scheme A.")])

    schema = proposal["graph_schema"]
    assert schema["validation_schema"] == {"Institution": {"IMPLEMENTS": ["Program"]}}
    assert proposal["evidence"]["paths"][0]["candidates"][0]["chunk_id"] == "c1"
    assert graphiti.episodes[0]["episode_body"] == "The Ministry implements Scheme A."
    assert graphiti.episodes[0]["source"] == "text"
    request = responses.calls[0]
    assert request["text"]["format"]["strict"] is True
    assert "chat" not in request


def test_discovery_episodes_use_isolated_groups_and_are_removed_after_capture():
    graphiti = FakeGraphiti()
    suggester = GraphitiSchemaSuggester(graphiti, FakeResponses(proposal_output()), "groq-model", "text")
    chunks = [chunk("c1", "The Ministry implements Scheme A."), chunk("c2", "More source text.")]

    suggester(chunks)
    first_groups = [item["group_id"] for item in graphiti.episodes]
    suggester(chunks)
    second_groups = [item["group_id"] for item in graphiti.episodes[2:]]

    assert first_groups == second_groups
    assert first_groups[0] != first_groups[1]
    assert all("uuid" not in item for item in graphiti.episodes)
    assert graphiti.removed == [
        {"episode_uuid": f"ep-{index + 1}", "group_id": group_id}
        for index, group_id in enumerate(first_groups + second_groups)
    ]


def test_incomplete_response_fails_closed():
    graphiti = FakeGraphiti()
    responses = FakeResponses(proposal_output())
    responses.create = lambda **values: SimpleNamespace(status="incomplete", output_text="{}")
    suggester = GraphitiSchemaSuggester(graphiti, responses, "groq-model", "text")

    with pytest.raises(RuntimeError, match="incomplete Responses API"):
        suggester([chunk("c1", "The Ministry implements Scheme A.")])


def test_schema_suggestion_requires_complete_evidence_for_every_path():
    output = proposal_output()
    output["path_evidence"] = []

    with pytest.raises(ValueError) as error:
        _compile_schema(output, [{"chunk_id": "c1", "quote": "source"}])
    assert str(error.value) == "Every allowed graph path needs linked source evidence"
