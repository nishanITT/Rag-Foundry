# RAG Foundry frontend

React and TypeScript workspace UI built with Vite.

## Run locally

```powershell
pnpm install
Copy-Item .env.example .env.local
pnpm dev
```

Set `VITE_API_BASE_URL` to the FastAPI host. The UI currently calls the existing ingestion upload and retrieval answer endpoints. Supply an authorization header in the local form while developing against a host that requires one; the app does not persist the token.

With a blank API base URL, Vite proxies the collection, retrieval, evaluation, authentication, workspace, provider, and admin routes to `VITE_API_PROXY_TARGET` (default `http://127.0.0.1:8000`). Set it to the RAG Foundry API origin if another service occupies port 8000. In deployment, point `VITE_API_BASE_URL` to the API origin and configure the host’s same-origin proxy or CORS policy.

The login screen authenticates a local user ID and password through `POST /auth/login`. The backend validates a PBKDF2 password hash from `LOCAL_AUTH_USERS_JSON`, returns an expiring signed session, and assigns the role from server-side configuration. The browser keeps the session in memory and sends it as a bearer token. The UI does not let a user choose or change their role. Platform Managers can edit and publish retrieval configuration; Admins can ingest and evaluate; End Users can retrieve only. The local user directory is read from the API and is configured in the backend environment.

The ingestion screen accepts one or more supported documents, polls backend jobs, and surfaces loading and error states. Retrieval calls the host-authorized answer route. Configuration drafts save to the collection-scoped PostgreSQL store and can be published into numbered immutable versions used by retrieval and evaluation. Evaluation history can compare compatible runs; the backend checks dataset, config, judge, corpus, and index identity and returns paired metric results. The Access page lists users imported into PostgreSQL from the backend environment; administrators can add accounts and update roles and data scopes directly in the UI.

## Checks

```powershell
pnpm build
pnpm lint
pnpm format:check
```
