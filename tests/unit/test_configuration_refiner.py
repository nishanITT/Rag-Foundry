import json
from types import SimpleNamespace

from app.api.retrieval_configuration import validate_configuration
from app.services.configuration_refiner import refine_configuration_with_llm


def _base_config():
    tools = [
        "search_narrative", "search_graph", "query_tables",
        "narrow_documents", "domain_lookup", "list_documents",
    ]
    return {
        "system_prompt": "Answer accurately.",
        "graph_planning_prompt": "Plan graph search.",
        "table_planning_prompt": "Plan table query.",
        "tool_descriptions": {name: f"Use {name}." for name in tools},
        "enabled_tools": tools,
        "domain_configuration": {
            "version": "domain-1",
            "terms": [{"term": "AQI", "definition": "Air Quality Index", "aliases": ["IND-AQI"]}],
        },
        "metadata_schema": {"version": 1, "fields": []},
        "filterable_fields": [],
    }


def test_refine_configuration_with_llm_updates_prompts_tools_and_domain_terms():
    config = _base_config()
    captured = {}

    class FakeResponses:
        def create(self, **kwargs):
            captured.update(kwargs)
            payload = {
                "system_prompt": "Always call a tool before answering. Prefer query_tables for rankings.",
                "graph_planning_prompt": "Search Pollutant, Agency, and Station relationships.",
                "table_planning_prompt": "Query Dengue_Summary and State_Indicators tables.",
                "tool_descriptions": {
                    "query_tables": "Query Dengue_Summary and State_Indicators for rankings and totals.",
                },
                "domain_terms": [
                    {"term": "PM2.5", "definition": "Fine particulate matter under 2.5 microns.", "aliases": ["PM 2.5"]},
                    {"term": "AQI", "definition": "Duplicate should not overwrite.", "aliases": []},
                ],
                "refinement_notes": "Tailored prompts to 6 documents and 2 tables.",
            }
            return SimpleNamespace(status="completed", output_text=json.dumps(payload))

    result = refine_configuration_with_llm(
        responses_client=SimpleNamespace(responses=FakeResponses()),
        model="gemini-3.1-flash-lite",
        configuration=config,
        workspace_context={
            "collection_id": "workspace",
            "documents": [{"document_id": "d1", "filename": "report.pdf"}],
            "tables": [{"filename": "data.xlsx", "title": "Dengue_Summary", "row_count": 5, "columns": ["state"], "description": ""}],
            "narrative_excerpts": [{"filename": "report.pdf", "excerpt": "PM2.5 is monitored."}],
            "graph_schema": {"entity_types": ["Pollutant"], "relation_types": ["CAUSES"]},
        },
        validate_fn=validate_configuration,
    )

    assert captured["model"] == "gemini-3.1-flash-lite"
    refined = result["configuration"]
    assert "query_tables" in refined["system_prompt"]
    assert "Dengue_Summary" in refined["tool_descriptions"]["query_tables"]
    assert refined["tool_descriptions"]["search_narrative"] == "Use search_narrative."
    term_names = [t["term"] for t in refined["domain_configuration"]["terms"]]
    assert "PM2.5" in term_names
    assert "AQI" in term_names
    assert len(term_names) == 2
    assert result["source_summary"]["documents_checked"] == 1
    assert result["source_summary"]["tables_checked"] == 1
    assert result["source_summary"]["domain_terms_count"] == 2


def test_graph_schema_lookup_failure_is_reported():
    from unittest.mock import MagicMock

    import pytest

    from app.services.configuration_refiner import collect_workspace_context

    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = []

    def execute(query, parameters):
        if "workspace_graph_schemas" in query:
            raise RuntimeError("Graph schema lookup failed")

    cursor.execute.side_effect = execute
    with pytest.raises(RuntimeError, match="Graph schema lookup failed"):
        collect_workspace_context(connection, "workspace")
