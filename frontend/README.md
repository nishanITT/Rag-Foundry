# RAG Foundry frontend

React and TypeScript workspace UI built with Vite.

## Run locally

```powershell
pnpm install
Copy-Item .env.example .env.local
pnpm dev
```

Set `VITE_API_BASE_URL` to the FastAPI host.

With a blank API base URL, Vite proxies the collection, retrieval, evaluation, authentication, workspace, provider, and admin routes to `VITE_API_PROXY_TARGET` (default `http://127.0.0.1:8000`). Set it to the RAG Foundry API origin if another service occupies port 8000. In deployment, point `VITE_API_BASE_URL` to the API origin and configure the host’s same-origin proxy or CORS policy.

The login screen submits a user ID and password to `POST /auth/login`. The backend seeds PostgreSQL from `LOCAL_AUTH_USERS_JSON`, verifies PBKDF2 hashes and checks current roles and data scopes. The browser keeps the signed session in localStorage and sends a bearer token. Sign out on shared devices. Admins manage accounts, ingest documents and run evaluations. Platform Managers edit and publish configuration. End Users can retrieve documents within their assigned scope.

The ingestion screen accepts one or more supported documents, polls backend jobs, and surfaces loading and error states. Retrieval calls the host-authorized answer route. Configuration drafts save to the collection-scoped PostgreSQL store and can be published into numbered immutable versions used by retrieval and evaluation. Evaluation history can compare compatible runs; the backend checks dataset, config, judge, corpus, and index identity and returns paired metric results. The Access page lists users imported into PostgreSQL from the backend environment; administrators can add accounts and update roles and data scopes directly in the UI.

## Checks

```powershell
pnpm build
pnpm lint
pnpm format:check
```
