# Qdrant named-vector backfill

The backfill copies chunks from an existing dense-vector collection into a new staging collection with the configured named `dense` HNSW vector and BM25 `lexical` sparse vector. PostgreSQL `ingestion_documents` and the published `vectors` stage manifests define the only revisions and chunk IDs that may be copied.

Run with the deployment environment configured for PostgreSQL, Qdrant, embedding dimensions, BM25 model and HNSW settings:

```powershell
python -m app.services.qdrant_backfill --source rag_foundry_chunks --target rag_foundry_chunks_v2 --batch-size 128
```

The command is repeatable while active manifests remain stable. It verifies every active manifest chunk, both named vectors, target collection membership and the active manifest snapshot after copying. It never changes `QDRANT_COLLECTION` or deletes the source. If active revisions change during the run, it fails and refuses to certify the staging collection. Create a fresh staging collection if the changed active manifests make the previous target contain stale points.

Pause ingestion publication during the final verification and collection switch so a new revision cannot become active after the backfill's final manifest check. Review the reported revision/chunk counts, run scoped retrieval smoke checks against the staging collection, then set `QDRANT_COLLECTION` to the target and restart the application. Keep the old collection until post-switch checks pass. This command does not measure retrieval quality or replace live PostgreSQL, Qdrant and provider acceptance tests.
