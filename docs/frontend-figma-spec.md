# RAG Foundry frontend — Figma-ready product specification

## Purpose and design boundary

Design an operator workspace for configuring ingestion and retrieval, testing the single retrieval agent, reviewing evaluation runs, and managing user access. The project report defines three roles: **Platform Manager**, **Admin**, and **End User**. A React frontend prototype now exists under `frontend/`; the repository still has no backend role model, identity provider, prompt publication store, or host authorization provider, so the role permissions below are product-design intent and must be enforced by the host.

The user-visible agent has one agent and a code-owned tool registry. Frontend configuration may publish prompts, tool descriptions, enabled tool names, domain knowledge JSON, and filterable fields. It cannot author tool handlers, schemas, SQL policy, document scope, or access decisions. The host authenticates users and resolves permitted documents and active revisions before retrieval.

## Figma file setup

- File: `RAG Foundry — Product Console`
- Pages: `00 Cover`, `01 Foundations`, `02 App Shell`, `03 Ingestion`, `04 Retrieval Setup`, `05 Playground`, `06 Evaluation`, `07 Access`, `08 Prototype Flows`
- Desktop frame: 1440 × 960; content max width 1200 px; 12-column grid; 24 px gutters.
- Tablet frame: 1024 × 900; 8-column grid; collapse secondary navigation into a drawer.
- Mobile frame: 390 × 844; 4-column grid; tables become stacked cards; keep upload and chat actions reachable.
- Use Auto Layout for all panels, forms, tables and navigation. Create component variants for state and role access instead of duplicating screens.

## App information architecture

```mermaid
flowchart LR
  App[RAG Foundry] --> Overview[Overview]
  App --> Ingestion[Ingestion]
  Ingestion --> Upload[Upload files]
  Ingestion --> Jobs[Ingestion jobs]
  Ingestion --> Catalog[Document and table catalog]
  App --> Retrieval[Retrieval]
  Retrieval --> Config[Agent configuration]
  Retrieval --> Playground[Playground]
  App --> Eval[Evaluations]
  Eval --> Datasets[Datasets]
  Eval --> Runs[Runs and comparisons]
  App --> Access[Access and roles]
  App --> Settings[Workspace settings]
```

Desktop shell: 240 px left navigation, 64 px top bar, workspace selector, environment badge, notifications, current user menu. The page header contains breadcrumb, title, concise description, and one primary action. Use a persistent unsaved-changes bar only on configuration pages.

## Screen specifications

### 1. Overview

**Goal:** show workspace health and direct operators to the next meaningful action.

- Header: workspace name and collection selector.
- KPI cards: active documents, latest ingestion status, published retrieval configuration version, latest evaluation result. Show “Not connected” or “No runs yet” instead of fabricated values.
- Main panel: recent ingestion jobs with filename, type, status, extracted tables, and updated time.
- Side panel: retrieval configuration status, enabled tools, last published by, and “Open playground”.
- Empty states: no documents → upload CTA; no configuration → configure retrieval CTA; no evaluations → create or upload dataset CTA.

### 2. Ingestion upload and job detail

**Upload screen:** drag/drop plus file picker for PDF, DOC/DOCX, XLS/XLSX. Show accepted file list, size, type, remove action, and upload progress. Advanced area includes collection, optional document metadata, graph schema JSON upload/preview, metadata extraction schema, and chunking summary read from backend settings. Never present environment-only settings as editable unless the host exposes them.

**Job detail:** top status stepper (queued, parsing, extracting, indexing, publishing, complete/failed); source filename and type; parsed page/sheet count; extracted table list with PostgreSQL destination; narrative/vector status; graph status; warnings and retry state. Provide preview panels for extracted text, chart/table rows and catalog metadata where authorized. Keep source, revision and status identity visible.

### 3. Retrieval configuration

Use tabs: **Agent prompt**, **Tools**, **Domain knowledge**, **Metadata filters**, **Versions**.

**Agent prompt tab:**

- Large system prompt editor with line numbers, character count, reset-to-published, and save draft.
- Dedicated graph-planning and table-planning prompt editors.
- Right preview panel: resolved prompt sections and validation feedback. Clearly state prompts guide model behavior but do not grant access.
- Buttons: `Save draft`, `Preview`, `Publish`. Publish opens a confirmation summary showing changed prompt sections, enabled tools and version label.

**Tools tab:** render the backend registry as a fixed catalog, not a custom code editor. Rows: `search_narrative`, `search_graph`, `query_tables`, `narrow_documents`, `domain_lookup`; fields: enabled toggle, frontend-configurable description, short behavior summary, required inputs, and source stores. Show unavailable/permission-disabled state when host policy disallows a tool. The user may configure descriptions and enablement only; schemas and handlers are read-only.

**Domain knowledge tab:** JSON editor and validated form view for term, aliases and definition; upload/download JSON; schema validation errors by line/field; preview matching terms. Version and publish state shown.

**Metadata filters tab:** list configured filterable metadata fields, type, source schema, and current index availability. This surface cannot create authorization filters or claim an index exists unless backend reports it.

**Versions tab:** draft/published timeline, author, timestamp, version, summary of changed fields, view diff, restore as draft. Publishing requires explicit confirmation.

### 4. Retrieval playground

Two-column layout: left request controls (35%), right answer/evidence (65%).

- Header controls: collection, use case, authorized document scope selector, configuration version selector defaulted to published, and `New conversation`.
- Chat area: user/assistant messages, status badge (complete/partial/insufficient/unavailable), streaming indicator only if host streaming exists.
- Citation chips open a source drawer showing filename, page/sheet/table, revision, evidence ID and excerpt. Keep graph evidence visually distinct and show graph nodes/relationship plus linked source chunk.
- Tool trace drawer: tool name, duration, result count and status. Hide raw prompts and sensitive payload by default; only show safe, authorized trace data returned by host.
- Input supports multiline question, send, stop if streaming is implemented, and keyboard shortcut hint.
- Scope is displayed as server-resolved and read-only. The UI must never submit user-controlled authorization scope as trusted data.
- Empty state includes example question cards. Failure states explain unavailable source, empty scope, or changed access without suggesting a wider search.

### 5. Evaluation datasets

- Table columns: dataset name, item count, format, hash/identity summary, last run, owner, status.
- Upload `.jsonl` or `.xlsx`; show required columns (`id`, `question`) and optional answer key points, golden answer, expected docs/pages, must-not claims, answerability and grading notes.
- Preflight validation panel: duplicate IDs, missing answerable key points, unsupported values, malformed rows. Allow download of row-level validation report.
- Dataset detail shows item table and a side inspector for expected answer, key points, expected docs/pages, and answerability. Respect role permissions for sensitive benchmark contents.

### 6. Evaluation runs and comparison

**Run setup:** choose dataset, published prompt/config version, authorized collection/scope, runtime/search variant supplied by host, judge model, corpus/index identity, and comparison group. Show an explicit compatibility checklist before enabling paired comparison. `Start evaluation` confirms estimated item count and provider use.

**Run detail:** summary cards for correctness, key-point coverage, must-not violations, document/page recall and precision, citation presence, median latency. Charts: metric by question type and latency distribution. Table rows show item, status, correctness, retrieval score, citation state and latency. Selecting a row opens answer, expected key points, judge verdict, retrieved evidence and citations.

**Compare runs:** select baseline and candidate. Block comparison if dataset, config, judge, corpus or index identities differ. Show paired item count, mean metric delta, 90% bootstrap interval, uncertainty marker and median latency percent change. Explain metric direction and sample size in a tooltip. Do not label a small or uncertain difference as a win.

### 7. Access and roles

The role names come from the project report. Design the role screen so the host supplies effective grants and workspace/source scope; do not infer permissions from role labels in the frontend.

- Users table: name, email, role, workspace membership, status, last active, actions.
- Invite dialog: email, role, collection/workspace scope where supported, expiry; confirm before sending.
- Role matrix: columns are Platform Manager, Admin, End User. Suggested product-intent grants: Platform Manager configures assistants, models, prompts, data sources, tools and data structure, and approves configuration/schema changes; Admin tests quality, uploads confidential data, manages access and runs test questions; End User asks questions and sees only permitted answers and sources. Rows: view ingestion status, upload/manage ingestion, view catalog, edit/publish retrieval configuration, use playground, create/review evaluations, view evidence, manage users. Show effective grants returned by the host and label pending/unconfigured grants clearly.
- Use explicit lock/read-only markers for controls that are backend-owned. Role changes require confirmation and show their effective scope.
- States: invite pending, expired invite, disabled user, insufficient permission, last-admin protection (only if enforced by host).
- UI is not an authorization boundary; backend enforces all permissions on every endpoint.

## Core reusable components

| Component | Variants and states |
|---|---|
| Button | Primary, secondary, tertiary, destructive; default, hover, disabled, loading |
| Status badge | Queued, processing, complete, partial, failed, unavailable, draft, published |
| Tool row | Enabled, disabled, policy locked, unavailable; description expanded/collapsed |
| Version card | Draft, published, archived; clean/dirty; diff available |
| Evidence card | Narrative, graph, table, narrowing; cited/uncited; page known/unknown |
| Data table | Loading, populated, empty, error; sortable; responsive card layout |
| Prompt editor | Default, dirty, invalid, read-only; validation and character count |
| JSON editor | Valid, invalid, modified; line-level errors; raw/form view |
| Confirmation dialog | Publish, role change, user invite, destructive action |
| Toast | Success, warning, error; concise and actionable |

## Visual system

- Style: calm technical workspace, high information clarity, neutral surfaces, restrained accent color, no decorative gradients behind data.
- Spacing: 4 px base scale; common gaps 8/12/16/24/32 px. Panel radius 8 px; input/button radius 6 px.
- Typography: Inter or system sans; 12 px metadata, 14 px body, 16 px section title, 24–28 px page title. Use tabular numerals for metrics.
- Color tokens: `canvas`, `surface`, `surface-raised`, `border`, `text-primary`, `text-secondary`, `accent`, `success`, `warning`, `danger`, `info`. Status must include text/icon, not color alone.
- Accessibility: WCAG AA contrast; visible keyboard focus; semantic heading order; labels and errors associated with inputs; keyboard-operable menus/dialogs; reduced-motion variant; charts have data-table alternative.

## Prototype flows to link in Figma

1. **Configure and publish:** Overview → Retrieval configuration → edit prompt → enable allowed tool → preview → publish confirmation → published version.
2. **Upload and inspect:** Ingestion → upload supported file → choose optional schemas → submit → job detail → inspect extracted table/catalog entry.
3. **Ask and verify:** Playground → choose published config → ask question → inspect citations → open evidence drawer → view tool trace.
4. **Evaluate and compare:** Datasets → upload/validate → create run → run detail → choose compatible baseline/candidate → compare paired quality and latency.
5. **Invite a user:** Access → invite → choose role/scope → confirm → pending invite in users table.

## Content and integration rules

- Prompt values and tool descriptions are editable only in draft and become active only after publish.
- Tool input schemas, backend handlers, retrieval authorization and data-store destinations are display-only facts from backend contracts.
- Label environment settings as deployment-managed. Do not mock an editable model/embedding setting unless a backend API exists.
- Never expose secrets, raw provider errors, unauthorized evidence, or hidden document scope in UI traces.
- Preserve exact filename, collection/document/revision identity and unknown page values; show “Page not available” rather than guessing.
- Show empty, partial, unavailable and failed as different states.

## Handoff acceptance checklist

- Desktop, tablet and mobile frames exist for configuration, playground, ingestion, evaluation and access.
- Components have variants for permissions and loading/error/empty states.
- Prototype links cover the five flows above.
- Platform Manager, Admin and End User labels match the project report; host permissions and workspace/source scopes still require implementation and review.
- API fields, publish semantics, role permissions and session behavior are reviewed with the host team; the current backend does not provide these frontend contracts.
- Figma strings and components do not imply the UI itself enforces authorization or changes code-owned tool schemas.
