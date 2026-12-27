# Narrative section backfill

New ingestions write each complete narrative block to `ingestion_narrative_sections`. To make cross-chunk literal narrowing available for documents published before that change, run the backfill after applying database migrations:

```sh
python -m app.services.migrations
python -m app.services.section_backfill --batch-size 128
```

The command reads only chunk IDs from active published vector manifests in PostgreSQL and fetches their payloads from the configured `QDRANT_COLLECTION`. It reconstructs each block from the original chunk character offsets, checks overlapping text for consistency, and writes section rows transactionally per revision. Chunk metadata remains grouped by chunk so a multi-field filter must match one source chunk. Before reporting success, the command reads the active vector manifests again and fails if a revision changed during the run.

Run the command during a maintenance window or rerun it if ingestion is active. It does not change active revisions or Qdrant data. A failed command can be rerun safely. Until backfill succeeds for an active revision, `narrow_documents` uses bounded Qdrant chunk matching for that revision; phrases crossing chunk boundaries may be missed and capped scans report partial coverage.

The command requires `POSTGRES_DSN`, `QDRANT_URL`, and `QDRANT_COLLECTION`. Confirm migration `007_narrative_sections.sql` is applied before running it. Live PostgreSQL and Qdrant execution remains an environment-backed deployment check.
