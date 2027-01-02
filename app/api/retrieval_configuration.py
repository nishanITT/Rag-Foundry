"""Host-authorized draft and publication routes for retrieval configuration."""

from datetime import datetime
import logging
from typing import Any, Callable, Literal

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict

from app.indexing.json.chunk_metadata import validate_metadata_schema
from app.retrieval.domain_knowledge import validate_domain_knowledge
from app.services import retrieval_configuration_store as store

logger = logging.getLogger(__name__)

ConfigurationAction = Literal["read", "save", "publish"]
ConfigurationAuthorizer = Callable[[str | None, str, ConfigurationAction], bool]
ConnectionFactory = Callable[[], Any]
REGISTERED_TOOLS = frozenset({
    "search_narrative", "search_graph", "query_tables", "narrow_documents", "domain_lookup",
    "list_documents",
})
CONFIGURATION_FIELDS = frozenset({
    "system_prompt", "graph_planning_prompt", "table_planning_prompt", "tool_descriptions",
    "enabled_tools", "domain_configuration", "metadata_schema", "filterable_fields",
})


class ConfigurationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configuration: dict[str, Any]
    refine: bool = False
    model_provider: str | None = None


def validate_configuration(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != CONFIGURATION_FIELDS:
        raise ValueError("Configuration must include prompts, tools, domain configuration, and metadata schema")
    for name in ("system_prompt", "graph_planning_prompt", "table_planning_prompt"):
        if not isinstance(value[name], str) or not value[name].strip():
            raise ValueError(f"{name} must not be blank")
    descriptions = value["tool_descriptions"]
    if (not isinstance(descriptions, dict) or set(descriptions) != REGISTERED_TOOLS
            or any(not isinstance(description, str) or not description.strip()
                   for description in descriptions.values())):
        raise ValueError("Tool descriptions must cover the registered tools with nonblank values")
    enabled = value["enabled_tools"]
    if (not isinstance(enabled, list) or any(not isinstance(name, str) for name in enabled)
            or len(enabled) != len(set(enabled)) or not set(enabled) <= REGISTERED_TOOLS):
        raise ValueError("Enabled tools must be unique registered tool names")
    validate_domain_knowledge(value["domain_configuration"])
    metadata = validate_metadata_schema(value["metadata_schema"])
    fields = value["filterable_fields"]
    expected_filterable = {item["name"] for item in metadata["fields"] if item["filterable"]}
    if (not isinstance(fields, list) or any(not isinstance(name, str) for name in fields)
            or len(fields) != len(set(fields)) or set(fields) != expected_filterable):
        raise ValueError("Filterable fields must match the filterable metadata schema fields")
    return value


def _version_view(row: tuple) -> dict[str, Any]:
    version, published_at, configuration = row
    return {
        "version": version,
        "published_at": published_at.isoformat() if isinstance(published_at, datetime) else str(published_at),
        "configuration": configuration,
    }


def attach_retrieval_configuration_routes(
    app: FastAPI,
    *,
    connection_factory: ConnectionFactory,
    authorize_configuration: ConfigurationAuthorizer,
    refine_configuration: Callable[[Any, str, dict[str, Any], str | None, str | None], dict[str, Any]] | None = None,
) -> None:
    """Mount routes only when the host supplies role-aware authorization."""

    def authorize(authorization: str | None, collection_id: str, action: ConfigurationAction) -> None:
        if not authorize_configuration(authorization, collection_id, action):
            raise HTTPException(status_code=404, detail="Collection not found")

    @app.get("/collections/{collection_id}/retrieval-configuration/draft")
    def get_configuration_draft(
        collection_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        authorize(authorization, collection_id, "read")
        try:
            with connection_factory() as connection:
                configuration = store.get_draft(connection, collection_id)
        except Exception as error:
            raise HTTPException(status_code=503, detail="Configuration draft is unavailable") from error
        return {"configuration": configuration}

    @app.put("/collections/{collection_id}/retrieval-configuration/draft")
    def save_configuration_draft(
        collection_id: str,
        body: ConfigurationBody,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        authorize(authorization, collection_id, "save")
        try:
            configuration = validate_configuration(body.configuration)
        except (TypeError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        try:
            with connection_factory() as connection:
                store.save_draft(connection, collection_id, configuration)
        except Exception as error:
            raise HTTPException(status_code=503, detail="Configuration draft could not be saved") from error
        return {"status": "saved"}

    @app.post("/collections/{collection_id}/retrieval-configuration/refine")
    def refine_configuration_route(
        collection_id: str,
        body: ConfigurationBody,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        authorize(authorization, collection_id, "save")
        try:
            configuration = validate_configuration(body.configuration)
        except (TypeError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if refine_configuration is None:
            raise HTTPException(status_code=503, detail="AI configuration refiner is not configured on the backend")
        try:
            with connection_factory() as connection:
                return refine_configuration(connection, collection_id, configuration, body.model_provider, authorization)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except Exception as error:
            raise HTTPException(status_code=503, detail=f"Configuration refinement failed: {type(error).__name__}") from error

    @app.post("/collections/{collection_id}/retrieval-configuration/publish")
    def publish_configuration(
        collection_id: str,
        body: ConfigurationBody,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        authorize(authorization, collection_id, "publish")
        try:
            configuration = validate_configuration(body.configuration)
        except (TypeError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        refinement_meta: dict[str, Any] | None = None
        try:
            with connection_factory() as connection:
                if body.refine and refine_configuration is not None:
                    try:
                        refined = refine_configuration(connection, collection_id, configuration, body.model_provider, authorization)
                        configuration = validate_configuration(refined["configuration"])
                        refinement_meta = {
                            "refinement_notes": refined.get("refinement_notes"),
                            "source_summary": refined.get("source_summary"),
                        }
                    except Exception as ref_err:
                        logger.exception("Configuration refinement failed during publish; publishing submitted configuration")
                        refinement_meta = {
                            "refinement_notes": f"Published submitted configuration (refinement skipped: {type(ref_err).__name__}).",
                        }
                version = store.publish_configuration(connection, collection_id, configuration)
        except Exception as error:
            raise HTTPException(status_code=503, detail="Configuration could not be published") from error
        response: dict[str, Any] = {"version": version, "configuration": configuration}
        if refinement_meta:
            response.update(refinement_meta)
        return response

    @app.get("/collections/{collection_id}/retrieval-configuration/versions")
    def list_configuration_versions(
        collection_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, list[dict[str, Any]]]:
        authorize(authorization, collection_id, "read")
        try:
            with connection_factory() as connection:
                rows = store.list_versions(connection, collection_id)
        except Exception as error:
            raise HTTPException(status_code=503, detail="Configuration versions are unavailable") from error
        return {"versions": [_version_view(row) for row in rows]}
