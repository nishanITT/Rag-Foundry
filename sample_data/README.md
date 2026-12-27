# Rural Health Pilot test sample

This fictional, two-page PDF contains narrative facts, a graph relationship, and a bordered district budget table. It contains no real patient or personal health data.

## Ingest it

1. Sign in as an Admin and open **Ingestion**.
2. Upload `Rural_Health_Pilot_demo.pdf` and select **Shared**.
3. The workspace's published metadata schema (configuration version 4) is already available to ingestion. The optional graph schema is included in `Rural_Health_Pilot_graph_schema.json`.
4. Wait for the job to show **Published**. Open its catalog and confirm a table with District, Clinics, and Equipment budget (INR) was extracted before testing table questions.

## Questions

- **Narrative/Qdrant:** When does the Rural Health Pilot begin, how many clinics does it cover, and in which state?
- **Graph + Qdrant:** Which region does the Rural Health Pilot operate in? Ask for the relationship and its source evidence.
- **PostgreSQL catalog/table:** List each district and its clinic count from the budget table.
- **PostgreSQL catalog/table:** What is the total equipment budget, and how many clinics does it cover?
- **Combined retrieval:** Which district has the largest equipment budget, and what is the pilot's total clinic count?
- **Grounding check:** What exact day does the pilot begin? The source gives only the year, so the app should say that the exact day is not available.

Expected facts: start year 2025; 12 clinics; Karnataka; Belagavi 5 / INR 250000, Mysuru 4 / INR 200000, Udupi 3 / INR 150000; total INR 600000. The graph schema describes `PilotProject -[OPERATES_IN]-> Region`.

## Current configuration snapshot

`Rural_Health_Pilot_demo_config.json` contains the full currently published retrieval configuration, graph schema, and non-secret runtime settings. It is a reference snapshot, not an import file for the graph schema picker. Current metadata fields are `pilot_year` (integer), `site_count` (integer), and `pilot_region` (string); all three are filterable. All five tools are enabled: narrative search, graph search, table query, document narrowing, and domain lookup.

Current runtime settings include top K 30, candidate limit 40, a 4-call agent budget, 512-character chunks with 50-character overlap, Gemini `gemini-2.5-flash`, and local `BAAI/bge-m3` embeddings at 1024 dimensions. Provider keys are not included in these files.
