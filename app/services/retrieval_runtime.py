"""Compose one request-scoped retrieval graph from host-owned context."""

from dataclasses import dataclass
import logging
from threading import Lock
from typing import Any, Callable

logger = logging.getLogger(__name__)

from app.core.model_clients import embedding_client, extraction_client
from app.core.settings import Settings
from app.retrieval.reranker import CrossEncoderReranker
from app.retrieval.scope import RequestScope
from app.retrieval.toolset import build_tool_registry
from app.workflow.retrieval_pipeline import build_retrieval_graph


@dataclass(frozen=True)
class PublishedRetrievalConfig:
    """Validated host-published prompts and per-use-case tool settings."""

    version: str
    system_prompt: str
    graph_planning_prompt: str
    table_planning_prompt: str
    tool_descriptions: dict[str, str]
    domain_configuration: dict[str, Any]
    enabled_tools: frozenset[str]
    filterable_fields: frozenset[str]

    def __post_init__(self) -> None:
        if (not self.version.strip() or not self.system_prompt.strip()
                or not self.graph_planning_prompt.strip() or not self.table_planning_prompt.strip()):
            raise ValueError("Published retrieval configuration needs a version and prompts")


class RetrievalRuntime:
    """Build and execute retrieval with server-resolved scope and configuration.

    The runtime does not accept authorization, tool enablement, prompts, or
    document scope from model arguments. The host resolves and pins them before
    calling ``answer``. PostgreSQL connections are opened per request.
    """

    def __init__(self, *, settings: Settings, postgres_connection_factory: Callable[[], Any],
                 qdrant: Any, qdrant_collection: str, neo4j: Any, neo4j_database: str,
                 extraction_client_factory: Callable[[Settings], Any] = extraction_client,
                 embedding_client_factory: Callable[[Settings], Any] = embedding_client):
        if not qdrant_collection or not neo4j_database:
            raise ValueError("Retrieval requires configured Qdrant collection and Neo4j database")
        self._settings = settings
        self._postgres_connection_factory = postgres_connection_factory
        self._qdrant = qdrant
        self._qdrant_collection = qdrant_collection
        self._neo4j = neo4j
        self._neo4j_database = neo4j_database
        self._extraction_client_factory = extraction_client_factory
        self._embedding_client_factory = embedding_client_factory
        self._responses: Any | None = None
        self._provider_clients: dict[str, tuple[Any, str]] = {}
        self._embeddings: Any | None = None
        self._lexical_encoder: Any | None = None
        self._reranker: Any | None = None
        self._lock = Lock()

    def _clients(self) -> tuple[Any, Any, Any, Any | None]:
        with self._lock:
            if self._responses is None:
                self._responses = self._extraction_client_factory(self._settings)
            if self._embeddings is None:
                self._embeddings = self._embedding_client_factory(self._settings)
            if self._lexical_encoder is None:
                from app.indexing.vector_store.lexical_client import Bm25Encoder
                self._lexical_encoder = Bm25Encoder(self._settings.lexical_model)
            if self._settings.reranker_enabled and self._reranker is None:
                self._reranker = CrossEncoderReranker(self._settings.reranker_model)
            return self._responses, self._embeddings, self._lexical_encoder, self._reranker

    def list_providers(self) -> list[dict[str, Any]]:
        from app.core.model_selection import list_available_providers
        return list_available_providers(self._settings)

    def _resolve_provider_client(
        self, default_client: Any, model_provider: str | None,
    ) -> tuple[Any, str, str]:
        """Return (responses_client, provider_name, model_name), caching per-provider clients."""
        default_provider = self._settings.extraction_provider
        if not model_provider or model_provider.strip().lower() == default_provider:
            return default_client, default_provider, self._settings.extraction_model
        from app.core.model_selection import resolve_provider_settings

        chosen = model_provider.strip().lower()
        with self._lock:
            cached = self._provider_clients.get(chosen)
            if cached is None:
                override_settings = resolve_provider_settings(self._settings, chosen)
                cached = (
                    self._extraction_client_factory(override_settings),
                    override_settings.extraction_model,
                )
                self._provider_clients[chosen] = cached
        responses, effective_model = cached
        return responses, chosen, effective_model

    @staticmethod
    def _load_custom_tools(postgres: Any, workspace_id: str) -> tuple[Any, ...]:
        """Load enabled custom SQL/HTTP/MCP tools, falling back cleanly in minimal test DBs."""
        try:
            from app.retrieval.custom_tools import build_custom_tool_definitions
            from app.services import custom_tool_store

            custom_records = custom_tool_store.list_custom_tools(
                postgres, workspace_id, only_enabled=True, sanitize=False,
            )
            return build_custom_tool_definitions(postgres, custom_records)
        except Exception as error:
            logger.debug("Skipping custom tools for workspace %s: %s", workspace_id, error)
            return ()

    @staticmethod
    def _build_citation_sources(
        postgres: Any,
        workspace_id: str,
        citations: list[str],
        evidence_records: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Enrich cited evidence IDs with deduplicated report names and page numbers."""
        if not citations or not evidence_records:
            return []
        evidence_by_id: dict[str, dict[str, Any]] = {}
        for record in evidence_records:
            if isinstance(record, dict) and isinstance(record.get("evidence_id"), str):
                evidence_by_id.setdefault(record["evidence_id"], record)

        unresolved_ids = [eid for eid in citations if eid not in evidence_by_id]
        if unresolved_ids:
            try:
                with postgres.cursor() as cur:
                    cur.execute(
                        "SELECT table_id, document_id::text, title FROM ingestion_table_catalog "
                        "WHERE collection_id = %s AND table_id = ANY(%s)",
                        (workspace_id, unresolved_ids),
                    )
                    for table_id, doc_id, title in cur.fetchall():
                        evidence_by_id[str(table_id)] = {
                            "evidence_id": str(table_id),
                            "document_id": str(doc_id) if doc_id else None,
                            "source": {"table_title": title} if title else {},
                        }
            except Exception as error:
                logger.warning("Unable to resolve table metadata for citations: %s", error)

        doc_ids = sorted({
            str(evidence_by_id[eid]["document_id"])
            for eid in citations
            if eid in evidence_by_id and evidence_by_id[eid].get("document_id")
        })
        doc_names: dict[str, str] = {}
        if doc_ids:
            try:
                with postgres.cursor() as cur:
                    cur.execute(
                        "SELECT document_id::text, original_filename FROM ingestion_jobs "
                        "WHERE collection_id = %s AND document_id::text = ANY(%s)",
                        (workspace_id, doc_ids),
                    )
                    for doc_id, filename in cur.fetchall():
                        if doc_id and filename:
                            doc_names[str(doc_id)] = str(filename)
            except Exception as error:
                logger.warning("Unable to resolve document filenames for citations: %s", error)

        citation_sources: list[dict[str, Any]] = []
        seen_sources: set[tuple[str | None, int | None, str | None]] = set()
        for evidence_id in citations:
            record = evidence_by_id.get(evidence_id) or {}
            doc_id = str(record["document_id"]) if record.get("document_id") else None
            source = record.get("source") if isinstance(record.get("source"), dict) else {}
            location = source.get("location") if isinstance(source.get("location"), dict) else {}
            page_number = source.get("page_number") if isinstance(source.get("page_number"), int) else (
                location.get("page_number") if isinstance(location.get("page_number"), int) else None
            )
            table_title = (
                source.get("table_title") if isinstance(source.get("table_title"), str)
                else source.get("title") if isinstance(source.get("title"), str)
                else None
            )
            doc_name = doc_names.get(doc_id) if doc_id else None
            if not doc_name and evidence_id.startswith("domain:"):
                doc_name = f"Domain glossary · {evidence_id[len('domain:'):]}"
            if table_title and doc_name:
                doc_name = f"{doc_name} ({table_title})"
            elif table_title and not doc_name:
                doc_name = table_title

            dedup_key = (doc_id or evidence_id, page_number, table_title)
            if dedup_key in seen_sources:
                continue
            seen_sources.add(dedup_key)
            citation_sources.append({
                "evidence_id": evidence_id,
                "document_id": doc_id,
                "document_name": doc_name,
                "page_number": page_number,
            })
        return citation_sources

    def answer(self, *, question: str, scope: RequestScope,
               configuration: PublishedRetrievalConfig,
               history: list[dict[str, str]] | None = None,
               model_provider: str | None = None,
               on_event: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        """Run one request using host-authorized scope and pinned config."""
        if not question.strip():
            raise ValueError("Retrieval question is required")
        default_responses, embeddings, lexical, reranker = self._clients()
        responses, effective_provider, effective_model = self._resolve_provider_client(
            default_responses, model_provider,
        )
        with self._postgres_connection_factory() as postgres:
            extra_tools = self._load_custom_tools(postgres, scope.workspace_id)
            registry_kwargs: dict[str, Any] = dict(
                postgres=postgres,
                responses_client=responses,
                extraction_model=effective_model,
                qdrant=self._qdrant,
                qdrant_collection=self._qdrant_collection,
                neo4j=self._neo4j,
                neo4j_database=self._neo4j_database,
                embedding_client=embeddings,
                embedding_model=self._settings.embedding_model,
                embedding_dimensions=self._settings.embedding_dimensions,
                lexical_encoder=lexical,
                graph_planning_prompt=configuration.graph_planning_prompt,
                table_planning_prompt=configuration.table_planning_prompt,
                tool_descriptions=configuration.tool_descriptions,
                domain_configuration=configuration.domain_configuration,
                enabled=configuration.enabled_tools,
                filterable_fields=configuration.filterable_fields,
                maximum_results=self._settings.retrieval_max_results,
                reranker=reranker,
                candidate_limit=self._settings.retrieval_candidate_limit,
                reranker_candidate_limit=self._settings.reranker_candidate_limit,
                document_narrow_scan_limit=self._settings.document_narrow_scan_limit,
                hnsw_ef_search=self._settings.qdrant_hnsw_ef_search,
            )
            if extra_tools:
                registry_kwargs["extra_tools"] = extra_tools
            registry = build_tool_registry(**registry_kwargs)
            if on_event is not None:
                graph = build_retrieval_graph(
                    responses, effective_model, registry,
                    configuration.system_prompt, self._settings.retrieval_max_tool_calls,
                    on_event=on_event,
                )
            else:
                graph = build_retrieval_graph(
                    responses, effective_model, registry,
                    configuration.system_prompt, self._settings.retrieval_max_tool_calls,
                )
            messages: list[dict[str, str]] = []
            if history:
                for msg in history[-6:]:
                    role = msg.get("role")
                    content = msg.get("content")
                    if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
                        messages.append({"role": role, "content": content})
            messages.append({"role": "user", "content": question})
            result = graph.invoke({
                "question": question,
                "scope": scope,
                "messages": messages,
            })
            if isinstance(result, dict):
                result["model_provider"] = effective_provider
                result["model"] = effective_model
                citation_sources = self._build_citation_sources(
                    postgres,
                    scope.workspace_id,
                    result.get("citations") or [],
                    result.get("retrieved_evidence") or [],
                )
                if citation_sources:
                    result["citation_sources"] = citation_sources
            return result

    def close(self) -> None:
        """Close provider clients created by this runtime during app shutdown."""
        with self._lock:
            cached_overrides = [client for client, _model in self._provider_clients.values()]
            for client in (self._responses, self._embeddings, *cached_overrides):
                close = getattr(client, "close", None)
                if close is not None:
                    close()
            self._responses = None
            self._provider_clients.clear()
            self._embeddings = None
            self._lexical_encoder = None
            self._reranker = None
