# NITI Aayog aligned project layout

The application follows the feature-oriented layout in `niti-aayog-DI/app`. Implemented ingestion code lives in the same functional areas: parsers in `app/indexing/load`, narrative splitting in `app/indexing/chunking`, workbooks in `app/indexing/spreadsheet`, table and metadata handling in `app/indexing/json`, vectors in `app/indexing/vector_store`, graph logic in `app/indexing/graph_store`, and LangGraph orchestration in `app/workflow`.

```text
rag foundry/
├── app/
│   ├── api/                         # upload, status, and schema review endpoints
│   ├── core/                        # settings and model client selection
│   ├── models/                      # shared document and provenance contracts
│   ├── indexing/
│   │   ├── load/                    # PDF and Word parser adapters and router
│   │   ├── chunking/                # narrative-only character chunking
│   │   ├── spreadsheet/             # XLS/XLSX extraction
│   │   ├── json/                    # metadata and PostgreSQL table/catalog stages
│   │   ├── vector_store/            # embeddings and Qdrant
│   │   └── graph_store/             # Canon schema, LlamaIndex and Neo4j
│   ├── workflow/                    # LangGraph pipeline
│   ├── adapters/                    # provider and artifact storage adapters
│   ├── services/                    # job lifecycle and revision publication
│   └── utils/
├── config/
├── docs/
├── migrations/
└── tests/
    ├── fixtures/
    ├── unit/
    └── integration/
```

The feature folders contain the scoped API, job lifecycle, worker/checkpoint integration, parser adapters, workbook/chart extraction, chunking, metadata and graph validation, Qdrant and Neo4j writes, LangGraph orchestration, Graphiti schema suggestions, runtime composition, atomic active-revision publication, and lifespan-scheduled cleanup. Live service-backed manifest verification and deployment-provided authorization and shared upload storage remain release work. Keep each stage in its matching feature folder and keep external clients injectable so unit tests do not require live services.
