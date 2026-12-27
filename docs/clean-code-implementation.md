# Clean Code application to ingestion

This page maps the relevant Clean Code concepts to the ingestion implementation. The supplied PDF is image-only, so Paddle-backed OCR was used on its contents and selected pages. This is a focused check, not a full chapter-by-chapter transcription of the 462-page book.

## Concepts checked in the supplied copy

- **Meaningful names (Chapter 2):** use names that expose intent and avoid misleading distinctions. Stage, adapter, and contract names should explain their role without relying on the reader to decode abbreviations.
- **Functions (Chapter 3):** keep functions small, descriptive, and responsible for one task. A workflow node coordinates a stage while parser and store adapters own their external details.
- **Error handling (Chapter 7):** use exceptions for failures and keep error handling distinct from normal results. The pipeline distinguishes retryable parser errors, unusable results, invalid input, and empty branch outcomes.
- **Unit tests (Chapter 9):** keep tests convenient to run with the code and assert observable behavior. The suite exercises supported formats, invalid schemas, store adapters, review decisions, and publication contracts.
- **Small classes and cohesion (Chapter 10):** keep related behavior together and split responsibilities when a class accumulates unrelated work. Parser, provider, store, job, and cleanup responsibilities live in separate modules and adapters.
- **Dependency injection (Chapter 11):** separate construction from use. Runtime composition creates clients and injects them into the pipeline; unit tests supply fakes without importing live services into core normalization.
- **Simple design (Chapter 12):** first require passing tests, then remove duplication, express intent, and keep the design as small as practical. The workflow uses one orchestration graph and shared typed contracts across input formats.

OCR confirmed the Functions chapter's guidance to keep functions short and do one thing, the Error Handling chapter's preference for exceptions, the Unit Tests chapter's focus on repeatable automated checks, the Systems chapter's dependency-injection discussion, and the Emergence chapter's ordered simple-design rules. The chapter names and locations were confirmed from the contents pages.

## Names and functions

- Use domain names such as `parse_file`, `normalize_table`, `extract_metadata`, `write_facts`, and `publish_revision` so a caller can follow the stage without decoding abbreviations.
- Keep a function at one level of detail. The LangGraph node coordinates one stage; parsers and stores own their format or persistence details.
- Keep each adapter responsible for one external boundary: parser, Responses API, embedding API, PostgreSQL, Qdrant, Neo4j, or Graphiti.
- Avoid boolean mode flags and generic “manager” classes when a named function or protocol states the operation more clearly.

## Contracts and errors

- Use `ParsedDocument`, `NarrativeChunk`, `StructuredTable`, `GraphFact`, and stage result manifests at boundaries so page, cell, chunk, document, and revision provenance stays explicit.
- Reject malformed schemas and untrusted file contents at intake. Require an entity definition for every entity type and a nonempty directed validation map; keep graph properties optional.
- Keep transient parser errors distinct from invalid input and authorization errors so fallback does not hide a bad request.
- Log a safe error type and job ID. Never log document text, credentials, full provider responses, or extracted table cells.
- Make retries deterministic with revision-scoped IDs and transaction-safe PostgreSQL writes; do not claim publication until every branch returns `complete` or `empty` and the pointer transaction succeeds.

## Dependencies and tests

- Inject clients at composition boundaries. Core normalization and validation should not import provider SDK types.
- Use the existing FastAPI, LangGraph, LlamaIndex, store clients, and file-specific libraries. Do not add a second orchestration, parsing, or schema-validation framework.
- Test behavior at the public stage boundary: accepted and rejected files, normalized row values, directed graph validation, store read-back, worker review/resume, and publication after complete/empty outcomes.
- Keep live service claims separate from unit tests. Unit fakes cannot prove OCR quality, chart accuracy, database transaction behavior, or provider compatibility.

## Review checklist for changed code

1. Does each changed function have one clear job and a name that states its output or action?
2. Are parser and provider details kept inside adapters?
3. Are empty outcomes distinguished from missing or failed outcomes?
4. Do errors preserve safe context without exposing source content or secrets?
5. Can a retry repeat the operation without duplicating or activating partial data?
6. Does the test assert the user's observable outcome rather than the implementation's internal call order?
7. Was a new dependency necessary for an explicitly requested format or store?
