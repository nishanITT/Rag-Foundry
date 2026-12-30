"""Build the ingestion application from deployment environment settings."""

from contextlib import ExitStack, asynccontextmanager
from math import isfinite
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Mapping
import hashlib
import json
from uuid import UUID

from fastapi import HTTPException

from app.core.settings import Settings
from app.core.model_clients import extraction_client
from app.api.evaluation import EvaluationAuthorizer
from app.api.retrieval import RetrievalContextResolver
from app.retrieval.scope import RequestScope, RevisionScope
from app.main import create_app
from app.services.checkpointer import postgres_checkpointer
from app.services.job_repository import JobRepository
from app.services.local_auth import LocalAuthenticator
from app.services.local_user_store import PostgresLocalUserStore
from app.services.retrieval_configuration_store import get_latest_published
from app.services.retrieval_runtime import PublishedRetrievalConfig
from app.services.revision_cleanup import RevisionCleanupRunner, build_store_cleanup
from app.services.retrieval_runtime import RetrievalRuntime
from app.services.runtime_factory import RuntimeDependencies


class _LazyClient:
    """Create an external store client only when its branch first uses it."""

    def __init__(self, factory: Callable[[], Any]):
        self._factory = factory
        self._client: Any | None = None
        self._lock = Lock()

    def _get(self) -> Any:
        if self._client is None:
            with self._lock:
                if self._client is None:
                    self._client = self._factory()
        return self._client

    def __getattr__(self, name: str) -> Any:
        return getattr(self._get(), name)

    def close(self) -> None:
        client = self._client
        if client is not None:
            client.close()


def _required(values: Mapping[str, str], name: str) -> str:
    value = values.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} is required to build the ingestion application")
    return value


def _positive_float(values: Mapping[str, str], name: str, default: float) -> float:
    try:
        result = float(values.get(name, str(default)))
    except ValueError as error:
        raise ValueError(f"{name} must be a number") from error
    if not isfinite(result) or result <= 0:
        raise ValueError(f"{name} must be positive")
    return result


def _positive_int(values: Mapping[str, str], name: str, default: int) -> int:
    try:
        result = int(values.get(name, str(default)))
    except ValueError as error:
        raise ValueError(f"{name} must be an integer") from error
    if result <= 0:
        raise ValueError(f"{name} must be positive")
    return result


def _public_snapshot(values: Mapping[str, str]) -> dict[str, str]:
    sensitive_markers = ("key", "secret", "password", "token", "dsn", "credential", "users")
    return {name: value for name, value in values.items()
            if not any(marker in name.lower() for marker in sensitive_markers)}


def create_app_from_environment(
    *,
    authorize_collection: Callable[[str, str | None], bool] | None = None,
    resolve_retrieval_context: RetrievalContextResolver | None = None,
    authorize_evaluation: EvaluationAuthorizer | None = None,
    authorize_configuration: Callable[[str | None, str, str], bool] | None = None,
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Any:
    """Compose PostgreSQL, Qdrant, Neo4j, and LangGraph from environment.

    The app owns these connections for its ASGI lifespan. Collection identity
    and authorization remain decisions of the embedding host application.
    Apply SQL migrations separately with ``python -m app.services.migrations``.
    """
    settings = Settings.load(env_file=env_file or Path(".env"), environ=environ)
    values = settings.values
    workspace_collection_id = values.get("WORKSPACE_COLLECTION_ID", "workspace").strip()
    if not workspace_collection_id:
        raise ValueError("WORKSPACE_COLLECTION_ID must not be blank")
    postgres_dsn = _required(values, "POSTGRES_DSN")
    local_auth = LocalAuthenticator.from_environment(values)
    connection_factory = None

    host_collection_authorizer = authorize_collection
    allowed_data_scopes = None
    authorize_collection_read: Callable[[str, str | None], bool] | None = None
    host_evaluation_authorizer = authorize_evaluation
    host_configuration_authorizer = authorize_configuration
    if local_auth is not None:
        def is_valid_collection(collection_id: str) -> bool:
            if collection_id == workspace_collection_id:
                return True
            if connection_factory is None:
                return False
            try:
                from app.services import workspace_store
                with connection_factory() as conn:
                    return workspace_store.workspace_exists(conn, collection_id)
            except Exception:
                return False

        def principal_data_scopes(authorization: str | None) -> tuple[str, ...]:
            principal = local_auth.authenticate(authorization)
            return tuple(sorted(principal.data_scopes)) if principal is not None else ()

        allowed_data_scopes = principal_data_scopes

        def authorize_collection(collection_id: str, authorization: str | None) -> bool:
            principal = local_auth.authenticate(authorization)
            return (principal is not None and principal.has_role("Admin")
                    and is_valid_collection(collection_id)
                    and (host_collection_authorizer is None
                         or host_collection_authorizer(collection_id, authorization)))

        def authorize_collection_read(collection_id: str, authorization: str | None) -> bool:
            principal = local_auth.authenticate(authorization)
            return (principal is not None and (principal.has_role("Admin") or principal.has_role("Platform Manager"))
                    and is_valid_collection(collection_id)
                    and (host_collection_authorizer is None
                         or host_collection_authorizer(collection_id, authorization)))

        def authorize_evaluation(authorization: str | None, collection_id: str) -> bool:
            principal = local_auth.authenticate(authorization)
            return (principal is not None and principal.has_role("Admin")
                    and is_valid_collection(collection_id)
                    and (host_evaluation_authorizer is None
                         or host_evaluation_authorizer(authorization, collection_id)))

        def authorize_configuration(authorization: str | None, collection_id: str, action: str) -> bool:
            principal = local_auth.authenticate(authorization)
            allowed = principal is not None and (
                principal.has_role("Platform Manager") or (action == "read" and principal.has_role("Admin"))
            )
            return (allowed
                    and is_valid_collection(collection_id)
                    and (host_configuration_authorizer is None
                         or host_configuration_authorizer(authorization, collection_id, action)))

        def resolve_local_context(authorization: str | None, collection_id: str, data_scope: str = "shared"):
            principal = local_auth.authenticate(authorization)
            if principal is None:
                raise HTTPException(status_code=401, detail="Sign in is required")
            if not is_valid_collection(collection_id):
                raise HTTPException(status_code=404, detail="Collection not found")
            if data_scope not in {"shared", "confidential"}:
                raise HTTPException(status_code=422, detail="Data scope must be shared or confidential")
            if data_scope == "shared" and "shared" not in principal.data_scopes:
                raise HTTPException(status_code=403, detail="Shared data access is not granted")
            if data_scope == "confidential" and "confidential" not in principal.data_scopes:
                raise HTTPException(status_code=403, detail="Confidential data access is not granted")
            if host_resolver is not None:
                scope, fallback_configuration = host_resolver(authorization, collection_id)
                permitted = tuple(
                    revision for revision in scope.revisions
                    if revision.data_scope == "shared"
                    or (data_scope == "confidential" and revision.data_scope == "confidential")
                )
                scope = RequestScope(scope.principal_id, scope.workspace_id, permitted, data_scope)
            else:
                if connection_factory is None:
                    raise HTTPException(status_code=503, detail="PostgreSQL is unavailable")
                with connection_factory() as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "SELECT collection_id, document_id::text, active_revision_id::text, data_scope "
                            "FROM ingestion_documents WHERE collection_id = %s "
                            "AND (data_scope = 'shared' OR (%s = 'confidential' AND data_scope = 'confidential')) "
                            "ORDER BY document_id",
                            (collection_id, data_scope),
                        )
                        revisions = tuple(RevisionScope(*row) for row in cursor.fetchall())
                scope = RequestScope(principal.user_id, collection_id, revisions, data_scope)
                fallback_configuration = None
            if connection_factory is None:
                raise HTTPException(status_code=503, detail="PostgreSQL is unavailable")
            with connection_factory() as connection:
                published = get_latest_published(connection, collection_id)
            if published is None:
                if fallback_configuration is None:
                    raise HTTPException(status_code=409, detail="Publish a retrieval configuration before use")
                return scope, fallback_configuration
            version, configuration = published
            try:
                return scope, PublishedRetrievalConfig(
                    version=str(version),
                    system_prompt=configuration["system_prompt"],
                    graph_planning_prompt=configuration["graph_planning_prompt"],
                    table_planning_prompt=configuration["table_planning_prompt"],
                    tool_descriptions=configuration["tool_descriptions"],
                    domain_configuration=configuration["domain_configuration"],
                    enabled_tools=frozenset(configuration["enabled_tools"]),
                    filterable_fields=frozenset(configuration["filterable_fields"]),
                )
            except (KeyError, TypeError, ValueError) as error:
                raise HTTPException(status_code=503, detail="Published retrieval configuration is invalid") from error

        host_resolver = resolve_retrieval_context
        resolve_retrieval_context = resolve_local_context
        if not all(values.get(name) for name in (
            "QDRANT_URL", "QDRANT_COLLECTION", "NEO4J_URI", "NEO4J_USERNAME",
            "NEO4J_PASSWORD", "NEO4J_DATABASE",
        )):
            resolve_retrieval_context = None

    if local_auth is None:
        if authorize_collection is None:
            raise ValueError("A host collection authorization callback or local auth users are required")
        authorize_configuration = host_configuration_authorizer
        if authorize_collection is not None:
            host_authorize_collection = authorize_collection
            authorize_collection = lambda collection_id, authorization: (
                collection_id == workspace_collection_id
                and host_authorize_collection(collection_id, authorization)
            )
        if authorize_evaluation is not None:
            host_authorize_evaluation = authorize_evaluation
            authorize_evaluation = lambda authorization, collection_id: (
                collection_id == workspace_collection_id
                and host_authorize_evaluation(authorization, collection_id)
            )
        if authorize_configuration is not None:
            host_authorize_configuration = authorize_configuration
            authorize_configuration = lambda authorization, collection_id, action: (
                collection_id == workspace_collection_id
                and host_authorize_configuration(authorization, collection_id, action)
            )

    resources = ExitStack()
    try:
        import psycopg
        from neo4j import GraphDatabase
        from qdrant_client import QdrantClient

        connection_factory = lambda: psycopg.connect(postgres_dsn)
        postgres = resources.enter_context(connection_factory())
        if local_auth is not None and hasattr(postgres, "cursor"):
            local_auth.bind_user_store(PostgresLocalUserStore(connection_factory))
        checkpointer = resources.enter_context(postgres_checkpointer(postgres_dsn))

        def create_qdrant() -> Any:
            return QdrantClient(
                url=_required(values, "QDRANT_URL"),
            )

        def create_neo4j() -> Any:
            return GraphDatabase.driver(
                _required(values, "NEO4J_URI"),
                auth=(_required(values, "NEO4J_USERNAME"), _required(values, "NEO4J_PASSWORD")),
            )

        qdrant = _LazyClient(create_qdrant)
        resources.callback(qdrant.close)
        neo4j_driver = _LazyClient(create_neo4j)
        resources.callback(neo4j_driver.close)

        repository = JobRepository(connection_factory)

        def cleanup_revision(revision: dict[str, Any]) -> None:
            with connection_factory() as cleanup_postgres:
                cleanup = build_store_cleanup(
                    cleanup_postgres,
                    qdrant if values.get("QDRANT_URL") and values.get("QDRANT_COLLECTION") else None,
                    values.get("QDRANT_COLLECTION", ""),
                    neo4j_driver if all(values.get(name) for name in (
                        "NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD", "NEO4J_DATABASE"
                    )) else None,
                    values.get("NEO4J_DATABASE", ""),
                )
                cleanup(revision)

        def delete_document(collection_id: str, document_id: Any) -> bool:
            from app.indexing.graph_store.neo4j_store import delete_revision as delete_graph_revision
            from app.indexing.vector_store.qdrant_store import delete_revision as delete_vector_revision

            revisions = repository.list_document_revisions(collection_id, document_id)
            if not revisions:
                return False
            qdrant_collection = values.get("QDRANT_COLLECTION", "")
            neo4j_database = values.get("NEO4J_DATABASE", "")
            has_qdrant = bool(values.get("QDRANT_URL") and qdrant_collection)
            has_neo4j = all(values.get(name) for name in (
                "NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD", "NEO4J_DATABASE",
            ))
            doc_text = str(document_id)
            for revision_id in revisions:
                if has_qdrant:
                    delete_vector_revision(qdrant, qdrant_collection, collection_id, doc_text, revision_id)
                if has_neo4j:
                    delete_graph_revision(neo4j_driver, neo4j_database, collection_id, doc_text, revision_id)
            return repository.delete_document_records(collection_id, document_id)

        def delete_workspace(collection_id: str) -> bool:
            from app.services import workspace_store
            if collection_id == workspace_collection_id:
                raise ValueError("The default workspace cannot be deleted")
            from app.indexing.graph_store.neo4j_store import delete_revision as delete_graph_revision
            from app.indexing.vector_store.qdrant_store import delete_revision as delete_vector_revision

            with repository.storage_guard():
                with connection_factory() as connection, connection.transaction(), connection.cursor() as cursor:
                    cursor.execute("SELECT deleting FROM workspaces WHERE collection_id = %s FOR UPDATE", (collection_id,))
                    if cursor.fetchone() is None:
                        return False
                    cursor.execute(
                        "SELECT 1 FROM ingestion_jobs WHERE collection_id = %s "
                        "AND status IN ('queued', 'running', 'waiting_for_schema_review') LIMIT 1",
                        (collection_id,),
                    )
                    if cursor.fetchone() is not None:
                        raise RuntimeError("Workspace has active ingestion jobs")
                    cursor.execute("UPDATE workspaces SET deleting = TRUE WHERE collection_id = %s", (collection_id,))
                    cursor.execute("SELECT DISTINCT document_id::text, revision_id::text, source_path FROM ingestion_jobs WHERE collection_id = %s", (collection_id,))
                    revisions = cursor.fetchall()

                if revisions and not (values.get("QDRANT_URL") and values.get("QDRANT_COLLECTION") and all(
                    values.get(name) for name in ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD", "NEO4J_DATABASE")
                )):
                    raise RuntimeError("Both vector and graph stores must be configured for cleanup")
                for document_id, revision_id, _ in revisions:
                    delete_vector_revision(qdrant, values["QDRANT_COLLECTION"], collection_id, document_id, revision_id)
                    delete_graph_revision(neo4j_driver, values["NEO4J_DATABASE"], collection_id, document_id, revision_id)

                uploads_root = Path(values.get("UPLOAD_DIRECTORY", "./uploads")).resolve()
                for raw_path in {row[2] for row in revisions if row[2]}:
                    source_path = Path(raw_path).resolve()
                    try:
                        source_path.relative_to(uploads_root)
                    except ValueError as error:
                        raise RuntimeError("Workspace source path is outside the upload directory") from error
                    with connection_factory() as connection, connection.cursor() as cursor:
                        cursor.execute("SELECT DISTINCT source_path FROM ingestion_jobs WHERE collection_id <> %s", (collection_id,))
                        still_referenced = any(Path(row[0]).resolve() == source_path for row in cursor.fetchall() if row[0])
                    if not still_referenced:
                        source_path.unlink(missing_ok=True)

                for document_id in {row[0] for row in revisions}:
                    repository.delete_document_records(collection_id, UUID(document_id))
                with connection_factory() as connection, connection.cursor() as cursor:
                    cursor.execute("DELETE FROM eval_runs WHERE collection_id = %s", (collection_id,))
                    cursor.execute("DELETE FROM retrieval_config_drafts WHERE collection_id = %s", (collection_id,))
                    cursor.execute("DELETE FROM retrieval_config_versions WHERE collection_id = %s", (collection_id,))
                    cursor.execute("DELETE FROM workspace_graph_schemas WHERE collection_id = %s", (collection_id,))
                    return workspace_store.delete_workspace(connection, collection_id)

        cleanup_worker = RevisionCleanupRunner(repository, cleanup_revision)
        retrieval_runtime = None
        if resolve_retrieval_context is not None:
            retrieval_runtime = RetrievalRuntime(
                settings=settings,
                postgres_connection_factory=connection_factory,
                qdrant=qdrant,
                qdrant_collection=_required(values, "QDRANT_COLLECTION"),
                neo4j=neo4j_driver,
                neo4j_database=_required(values, "NEO4J_DATABASE"),
            )
            resources.callback(retrieval_runtime.close)
        evaluation_enabled = bool(
            authorize_evaluation and settings.extraction_model.strip() and retrieval_runtime is not None
        )
        def refine_configuration(
            connection: Any, collection_id: str, configuration: dict[str, Any], model_provider: str | None = None,
            authorization: str | None = None,
        ) -> dict[str, Any]:
            from app.api.retrieval_configuration import validate_configuration
            from app.core.model_selection import resolve_provider_settings
            from app.services.configuration_refiner import (
                collect_workspace_context,
                refine_configuration_with_llm,
            )

            chosen = model_provider
            if not chosen and values.get("GEMINI_API_KEY", "").strip():
                chosen = "gemini"
            effective = resolve_provider_settings(settings, chosen)
            client = extraction_client(effective)
            try:
                principal = local_auth.authenticate(authorization) if local_auth is not None else None
                if principal is None:
                    data_scopes = ("shared",)
                else:
                    data_scopes = tuple(sorted(principal.data_scopes))
                ctx = collect_workspace_context(connection, collection_id, data_scopes=data_scopes)
                return refine_configuration_with_llm(
                    responses_client=client,
                    model=effective.extraction_model,
                    configuration=configuration,
                    workspace_context=ctx,
                    validate_fn=validate_configuration,
                )
            finally:
                close = getattr(client, "close", None)
                if close is not None:
                    close()

        api = create_app(
            repository=repository,
            runtime_dependencies=RuntimeDependencies(
                settings=settings,
                postgres=postgres,
                qdrant=qdrant,
                qdrant_collection=values.get("QDRANT_COLLECTION", ""),
                neo4j_driver=neo4j_driver,
                checkpointer=checkpointer,
            ),
            upload_directory=Path(values.get("UPLOAD_DIRECTORY", "./uploads")),
            settings_snapshot=_public_snapshot(values),
            authorize_collection=authorize_collection,
            authorize_collection_read=authorize_collection_read,
            allowed_data_scopes=allowed_data_scopes,
            delete_document=delete_document,
            delete_workspace=delete_workspace,
            worker_poll_seconds=_positive_float(values, "INGESTION_WORKER_POLL_SECONDS", 1.0),
            cleanup_worker=cleanup_worker,
            cleanup_poll_seconds=_positive_float(values, "REVISION_CLEANUP_POLL_SECONDS", 30.0),
            maximum_upload_bytes=_positive_int(values, "MAXIMUM_UPLOAD_BYTES", 50 * 1024 * 1024),
            workspace_collection_id=workspace_collection_id,
            retrieval_runtime=retrieval_runtime,
            resolve_retrieval_context=resolve_retrieval_context if retrieval_runtime is not None else None,
            evaluation_judge_client_factory=(lambda: extraction_client(settings)) if evaluation_enabled else None,
            evaluation_judge_model=settings.extraction_model
            if evaluation_enabled else None,
            authorize_configuration=authorize_configuration,
            configuration_connection_factory=connection_factory if authorize_configuration else None,
            refine_configuration=refine_configuration if authorize_configuration else None,
            local_auth=local_auth,
            evaluation_index_version=hashlib.sha256(json.dumps({
                "collection": values.get("QDRANT_COLLECTION", ""),
                "embedding_provider": settings.embedding_provider,
                "embedding_model": settings.embedding_model,
                "embedding_base_url": values.get("EMBEDDING_BASE_URL", ""),
                "embedding_dimensions": settings.embedding_dimensions,
                "hnsw_m": settings.qdrant_hnsw_m,
                "hnsw_ef_construct": settings.qdrant_hnsw_ef_construct,
            }, sort_keys=True).encode("utf-8")).hexdigest(),
            authorize_evaluation=authorize_evaluation if evaluation_enabled else None,
            evaluation_connection_factory=connection_factory if evaluation_enabled else None,
        )
    except Exception:
        resources.close()
        raise

    previous_lifespan = api.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application: Any):
        try:
            async with previous_lifespan(application):
                yield
        finally:
            resources.close()

    api.router.lifespan_context = lifespan
    api.state.ingestion_resources = resources
    return api
