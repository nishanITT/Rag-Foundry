"""Compose the configured ingestion stages into a durable LangGraph runner."""

from dataclasses import dataclass, replace
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from typing import Any, Callable

from app.core.model_clients import embedding_api_key, embedding_client, extraction_client
from app.core.settings import Settings
from app.indexing.graph_store.writer import build_graph_writer
from app.indexing.load.parser_router import parse_file
from app.indexing.load.parser_adapters import build_parser_adapters
from app.services.langgraph_runner import LangGraphJobRunner
from app.services.revision_manifest import manifests_from_state
from app.workflow.connected_ingestion import build_connected_workflow


def _parse_source(source_path: str, original_filename: str, collection_id: str,
                  document_id: str, revision_id: str, settings: Settings,
                  parsers: dict[str, Callable[..., Any]]) -> Any:
    path = Path(source_path)
    suffix = Path(original_filename).suffix.lower()
    if not suffix or path.suffix.lower() == suffix:
        return parse_file(path, collection_id, document_id, revision_id, settings, parsers)
    with TemporaryDirectory(prefix="rag-foundry-parse-", dir=path.parent) as directory:
        parse_path = Path(directory) / f"source{suffix}"
        copyfile(path, parse_path)
        return parse_file(parse_path, collection_id, document_id, revision_id, settings, parsers)


@dataclass(frozen=True)
class RuntimeDependencies:
    """Host-owned stores and checkpointing; parser overrides are optional."""

    settings: Settings
    postgres: Any
    qdrant: Any
    qdrant_collection: str
    neo4j_driver: Any
    checkpointer: Any
    parsers: dict[str, Callable[..., Any]] | None = None


def build_runtime_runner(
    dependencies: RuntimeDependencies,
    *,
    repository: Any | None = None,
    response_client: Any | None = None,
    extraction_client_factory: Callable[..., Any] | None = None,
    embedding_client_factory: Callable[..., Any] | None = None,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Build real provider/store adapters and return the resumable job runner.

    PostgreSQL, Qdrant, Neo4j storage, and the checkpointer are constructed by
    the host and passed explicitly. Parser adapters are built from settings by
    default, with optional host overrides. Graphiti schema discovery has its
    own Neo4j driver so discovery episodes cannot be mistaken for the published
    graph store.
    """
    def run_job(job: dict[str, Any]) -> dict[str, Any]:
        snapshot = job.get("settings_snapshot", {})
        if not isinstance(snapshot, dict):
            raise ValueError("Job settings snapshot must be an object")
        values = dict(dependencies.settings.values)
        values.update({key: str(value) for key, value in snapshot.items()})
        settings = Settings.load(environ=values)
        responses = response_client
        embeddings = None
        sparse_embeddings = None

        def get_responses() -> Any:
            nonlocal responses
            if responses is None:
                responses = extraction_client(settings, extraction_client_factory)
            return responses

        def get_embeddings() -> Any:
            nonlocal embeddings
            if embeddings is None:
                embeddings = embedding_client(settings, embedding_client_factory)
            return embeddings

        def get_sparse_embeddings() -> Any:
            nonlocal sparse_embeddings
            if sparse_embeddings is None:
                from app.indexing.vector_store.lexical_client import Bm25Encoder
                sparse_embeddings = Bm25Encoder(settings.lexical_model)
            return sparse_embeddings

        def suggest_schema(chunks: list[Any]) -> dict[str, Any]:
            graphiti_values = {
                "uri": values.get("GRAPHITI_NEO4J_URI", ""),
                "username": values.get("GRAPHITI_NEO4J_USERNAME", ""),
                "password": values.get("GRAPHITI_NEO4J_PASSWORD", ""),
                "database": values.get("GRAPHITI_NEO4J_DATABASE", ""),
            }
            missing = [name for name, value in graphiti_values.items() if not value]
            if missing:
                raise ValueError("Graphiti discovery requires " + ", ".join(missing))

            from graphiti_core import Graphiti
            from graphiti_core.cross_encoder.client import CrossEncoderClient
            from graphiti_core.driver.neo4j_driver import Neo4jDriver
            from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig
            from graphiti_core.llm_client import LLMRuntime, LLMTransport
            from graphiti_core.nodes import EpisodeType
            from app.indexing.graph_store.graphiti_responses_client import ResponsesGraphitiClient
            from app.indexing.graph_store.schema_suggester import GraphitiSchemaSuggester

            class _DiscoveryCrossEncoder(CrossEncoderClient):
                """Avoid Graphiti defaulting to OpenAIRerankerClient when no OpenAI key is set."""

                async def rank(self, query: str, passages: list[str]) -> list[tuple[str, float]]:
                    del query
                    return [(passage, 1.0) for passage in passages]

            graphiti_driver = Neo4jDriver(
                uri=graphiti_values["uri"], user=graphiti_values["username"],
                password=graphiti_values["password"], database=graphiti_values["database"],
            )
            graphiti = Graphiti(
                graph_driver=graphiti_driver,
                llm_runtime=LLMRuntime(model=LLMTransport(
                    ResponsesGraphitiClient(get_responses(), settings.extraction_model)
                ).model(settings.extraction_model)),
                embedder=OpenAIEmbedder(OpenAIEmbedderConfig(
                    embedding_model=settings.embedding_model,
                    embedding_dim=settings.embedding_dimensions,
                    api_key=embedding_api_key(settings),
                    base_url=values.get("EMBEDDING_BASE_URL") or None,
                )),
                cross_encoder=_DiscoveryCrossEncoder(),
            )
            return GraphitiSchemaSuggester(
                graphiti, get_responses(), settings.extraction_model, EpisodeType.text,
                driver=graphiti_driver,
            )(chunks)

        def write_graph(*args: Any) -> list[str]:
            writer = build_graph_writer(
                responses_client=get_responses(), model=settings.extraction_model,
                neo4j_driver=dependencies.neo4j_driver,
                neo4j_database=values.get("NEO4J_DATABASE", ""),
            )
            return writer(*args)

        def parse(state: dict[str, Any]) -> Any:
            job_snapshot = job.get("settings_snapshot")
            effective_settings = settings
            if isinstance(job_snapshot, dict) and job_snapshot.get("DOCLING_OCR_ENGINE") in {"disabled", "rapidocr"}:
                effective_settings = replace(
                    settings,
                    values={**settings.values, "DOCLING_OCR_ENGINE": job_snapshot["DOCLING_OCR_ENGINE"]},
                )
            parsers = build_parser_adapters(
                effective_settings, dependencies.parsers, repository=repository,
                ingestion_job_id=job["job_id"], worker_id=job.get("worker_id"),
            )
            document = _parse_source(
                state["source_path"], state["original_filename"], state["collection_id"],
                state["document_id"], state["revision_id"], effective_settings, parsers,
            )
            return replace(document, data_scope=state.get("data_scope", "shared"))

        def publish(state: dict[str, Any]) -> None:
            # IngestionWorker persists outcomes and activates the revision transactionally.
            manifests_from_state(state)

        workflow = build_connected_workflow(
            settings=settings, metadata_schema=job.get("metadata_schema"), parse=parse,
            postgres=dependencies.postgres, qdrant=dependencies.qdrant,
            qdrant_collection=dependencies.qdrant_collection,
            get_extraction_client=get_responses, get_embedding_client=get_embeddings,
            get_sparse_embedding_client=get_sparse_embeddings,
            suggest_schema=suggest_schema, write_graph=write_graph, publish=publish,
            checkpointer=dependencies.checkpointer,
        )
        return LangGraphJobRunner(workflow)(job)

    return run_job
