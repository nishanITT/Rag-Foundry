"""Application assembly for the ingestion API and its durable worker."""

from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, Header, HTTPException

from app.api.evaluation import EvaluationAuthorizer, attach_evaluation_routes
from app.api.ingestion import create_app as create_ingestion_api
from app.api.retrieval import RetrievalContextResolver, attach_retrieval_route
from app.api.retrieval_configuration import ConfigurationAuthorizer, attach_retrieval_configuration_routes
from app.services.local_auth import LocalAuthenticator, attach_local_auth_routes
from app.services.retrieval_runtime import RetrievalRuntime
from app.services.runtime import attach_worker_lifecycle
from app.services.worker import IngestionWorker
from app.services.runtime_factory import RuntimeDependencies, build_runtime_runner


def create_app(
    *,
    repository: Any,
    run_job: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    runtime_dependencies: RuntimeDependencies | None = None,
    upload_directory: Path,
    settings_snapshot: dict[str, Any],
    authorize_collection: Callable[[str, str | None], bool],
    authorize_collection_read: Callable[[str, str | None], bool] | None = None,
    allowed_data_scopes: Callable[[str | None], tuple[str, ...]] | None = None,
    delete_document: Callable[[str, Any], bool] | None = None,
    delete_workspace: Callable[[str], bool] | None = None,
    worker_poll_seconds: float = 1.0,
    cleanup_worker: Any | None = None,
    cleanup_poll_seconds: float = 30.0,
    maximum_upload_bytes: int = 50 * 1024 * 1024,
    workspace_collection_id: str = "workspace",
    retrieval_runtime: RetrievalRuntime | None = None,
    resolve_retrieval_context: RetrievalContextResolver | None = None,
    authorize_evaluation: EvaluationAuthorizer | None = None,
    authorize_configuration: ConfigurationAuthorizer | None = None,
    configuration_connection_factory: Callable[[], Any] | None = None,
    refine_configuration: Callable[[Any, str, dict[str, Any], str | None, str | None], dict[str, Any]] | None = None,
    local_auth: LocalAuthenticator | None = None,
    evaluation_connection_factory: Callable[[], Any] | None = None,
    evaluation_judge_client_factory: Callable[[], Any] | None = None,
    evaluation_judge_model: str | None = None,
    evaluation_index_version: str | None = None,
) -> FastAPI:
    """Assemble an API and worker from explicit host-owned dependencies.

    Supply either a host-built `run_job` or explicit `runtime_dependencies`.
    The latter composes the real parser, Responses API, Graphiti, vector, graph,
    and LangGraph adapters while leaving authorization and storage host-owned.
    """
    if (run_job is None) == (runtime_dependencies is None):
        raise ValueError("Provide exactly one of run_job or runtime_dependencies")
    if not workspace_collection_id.strip():
        raise ValueError("Workspace collection ID must not be blank")
    if runtime_dependencies is not None:
        run_job = build_runtime_runner(runtime_dependencies, repository=repository)
    if (retrieval_runtime is None) != (resolve_retrieval_context is None):
        raise ValueError("Provide both retrieval_runtime and resolve_retrieval_context")
    worker = IngestionWorker(repository, run_job)

    def resolve_metadata_schema(collection_id: str) -> dict[str, Any] | None:
        if configuration_connection_factory is None:
            return None
        from app.services.retrieval_configuration_store import get_latest_published

        with configuration_connection_factory() as connection:
            published = get_latest_published(connection, collection_id)
        return published[1].get("metadata_schema") if published else None

    api = create_ingestion_api(
        repository=repository,
        upload_directory=upload_directory,
        settings_snapshot=settings_snapshot,
        authorize_collection=authorize_collection,
        authorize_collection_read=authorize_collection_read,
        allowed_data_scopes=allowed_data_scopes,
        delete_document=delete_document,
        maximum_upload_bytes=maximum_upload_bytes,
        resolve_metadata_schema=resolve_metadata_schema,
    )
    api.state.workspace_collection_id = workspace_collection_id

    @api.get("/workspace")
    def get_workspace(authorization: str | None = Header(default=None)) -> dict[str, str]:
        if local_auth is not None and local_auth.authenticate(authorization) is None:
            raise HTTPException(status_code=401, detail="Sign in is required")
        if local_auth is None and not (authorize_collection_read or authorize_collection)(workspace_collection_id, authorization):
            raise HTTPException(status_code=401, detail="Sign in is required")
        return {"collection_id": workspace_collection_id}

    if retrieval_runtime is not None:
        @api.get("/providers")
        def get_providers(authorization: str | None = Header(default=None)) -> dict[str, Any]:
            if local_auth is not None and local_auth.authenticate(authorization) is None:
                raise HTTPException(status_code=401, detail="Sign in is required")
            ocr_default = retrieval_runtime._settings.values.get("DOCLING_OCR_ENGINE", "rapidocr").lower() != "disabled"
            return {
                "providers": retrieval_runtime.list_providers(),
                "ocr_default_enabled": ocr_default,
            }
    if retrieval_runtime is not None and resolve_retrieval_context is not None:
        attach_retrieval_route(
            api,
            retrieval_runtime,
            resolve_retrieval_context,
            conversation_connection_factory=configuration_connection_factory,
            upload_directory=upload_directory,
        )
    if authorize_configuration is not None:
        if configuration_connection_factory is None:
            raise ValueError("Retrieval configuration routes require a connection factory")
        attach_retrieval_configuration_routes(
            api,
            connection_factory=configuration_connection_factory,
            authorize_configuration=authorize_configuration,
            refine_configuration=refine_configuration,
        )
    if local_auth is not None:
        attach_local_auth_routes(api, local_auth)
        if configuration_connection_factory is not None:
            from app.api.conversations import attach_conversation_routes
            from app.api.custom_tools import attach_custom_tool_routes
            from app.api.workspaces import attach_workspace_routes

            attach_workspace_routes(
                api,
                connection_factory=configuration_connection_factory,
                authenticate=local_auth.authenticate,
                delete_workspace=delete_workspace,
            )
            attach_custom_tool_routes(
                api,
                connection_factory=configuration_connection_factory,
                authenticate=local_auth.authenticate,
                resolve_scope=(
                    lambda authorization, collection_id, data_scope:
                    resolve_retrieval_context(authorization, collection_id, data_scope)[0]
                ) if resolve_retrieval_context is not None else None,
            )
            attach_conversation_routes(
                api,
                connection_factory=configuration_connection_factory,
                authenticate=local_auth.authenticate,
            )
        if configuration_connection_factory is not None:
            @api.get("/admin/schema-status")
            def schema_status(authorization: str | None = Header(default=None)) -> dict[str, Any]:
                principal = local_auth.authenticate(authorization)
                if principal is None:
                    raise HTTPException(status_code=401, detail="Sign in is required")
                if not principal.has_role("Admin"):
                    raise HTTPException(status_code=403, detail="Admin role is required")
                from app.services.retrieval_configuration_store import get_latest_published

                try:
                    with configuration_connection_factory() as connection:
                        published = get_latest_published(connection, workspace_collection_id)
                        with connection.cursor() as cursor:
                            cursor.execute(
                                "SELECT data_scope, graph_schema FROM ingestion_jobs "
                                "WHERE collection_id=%s AND status='published' AND graph_schema IS NOT NULL "
                                "ORDER BY updated_at DESC LIMIT 1",
                                (workspace_collection_id,),
                            )
                            graph_schema = cursor.fetchone()
                except Exception as error:
                    raise HTTPException(status_code=503, detail="Schema status is unavailable") from error
                metadata_schema = published[1].get("metadata_schema") if published else None
                fields = metadata_schema.get("fields", []) if isinstance(metadata_schema, dict) else []
                metadata_configured = isinstance(fields, list) and bool(fields)
                return {
                    "metadata_schema": {"configured": metadata_configured,
                                        "fields": [item.get("name") for item in fields
                                                   if isinstance(item, dict) and isinstance(item.get("name"), str)]},
                    "graph_schema": {"configured": graph_schema is not None,
                                     "data_scope": graph_schema[0] if graph_schema else None},
                    "guidance": (None if metadata_configured else
                                 "No metadata schema is published. Ask a Platform Manager to publish one before narrative ingestion. A graph schema can be suggested during ingestion."),
                }
    if authorize_evaluation is not None:
        if (
            retrieval_runtime is None
            or resolve_retrieval_context is None
            or evaluation_connection_factory is None
            or evaluation_judge_client_factory is None
            or evaluation_judge_model is None
        ):
            raise ValueError("Evaluation routes require retrieval, persistence, judge, and host authorization")
        attach_evaluation_routes(
            api,
            runtime=retrieval_runtime,
            resolve_context=resolve_retrieval_context,
            authorize_evaluation=authorize_evaluation,
            connection_factory=evaluation_connection_factory,
            judge_client_factory=evaluation_judge_client_factory,
            judge_model=evaluation_judge_model,
            index_version=evaluation_index_version,
            maximum_dataset_bytes=maximum_upload_bytes,
        )
    return attach_worker_lifecycle(api, worker, worker_poll_seconds, cleanup_worker, cleanup_poll_seconds)
