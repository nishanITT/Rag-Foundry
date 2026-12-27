import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type DragEvent,
  type FormEvent,
  type ReactNode,
} from "react";
import ConfigurationPage from "./ConfigurationPage";
import "./Workspace.css";

type Page =
  | "Overview"
  | "Ingestion"
  | "Retrieval"
  | "Configuration"
  | "Evaluations"
  | "Access";
type Role = "Platform Manager" | "Admin" | "End User";
const ALL_ROLES: Role[] = ["Admin", "Platform Manager", "End User"];
type Session = {
  token: string;
  userId: string;
  role: Role;
  roles: Role[];
  dataScopes: Array<"shared" | "confidential">;
  expiresAt: number;
};
const configuredApiBase = import.meta.env.VITE_API_BASE_URL ?? "";
const API = configuredApiBase.endsWith("/")
  ? configuredApiBase.slice(0, -1)
  : configuredApiBase;
const nav: { label: Page; icon: string; group: string }[] = [
  { label: "Overview", icon: "▦", group: "WORKSPACE" },
  { label: "Ingestion", icon: "↥", group: "DATA" },
  { label: "Retrieval", icon: "⌕", group: "ASSISTANT" },
  { label: "Configuration", icon: "⚙", group: "ASSISTANT" },
  { label: "Evaluations", icon: "◫", group: "QUALITY" },
  { label: "Access", icon: "♙", group: "WORKSPACE" },
];
function normalizeRoles(input: unknown, fallback: Role): Role[] {
  if (!Array.isArray(input)) return [fallback];
  const valid = input.filter(
    (item): item is Role =>
      item === "Admin" || item === "Platform Manager" || item === "End User",
  );
  if (!valid.length) return [fallback];
  return ALL_ROLES.filter((role) => valid.includes(role));
}
function roleShort(role: Role): string {
  if (role === "Platform Manager") return "PM";
  if (role === "Admin") return "AD";
  return "EU";
}
function canRoleOpen(role: Role, page: Page) {
  if (role === "End User") return ["Overview", "Retrieval"].includes(page);
  if (role === "Platform Manager")
    return ["Overview", "Ingestion", "Retrieval", "Configuration"].includes(
      page,
    );
  return page !== "Configuration";
}
function canOpen(roles: Role[], page: Page) {
  return roles.some((role) => canRoleOpen(role, page));
}

type ProviderOption = {
  provider: "local" | "groq" | "gemini";
  label: string;
  configured: boolean;
  default_model: string;
  is_default: boolean;
};

const FALLBACK_PROVIDERS: ProviderOption[] = [
  {
    provider: "local",
    label: "Local Qwen",
    configured: true,
    default_model: "rag-foundry-local",
    is_default: true,
  },
  {
    provider: "groq",
    label: "Groq",
    configured: true,
    default_model: "openai/gpt-oss-120b",
    is_default: false,
  },
  {
    provider: "gemini",
    label: "Gemini",
    configured: true,
    default_model: "gemini-2.5-flash",
    is_default: false,
  },
];

function useProviders(token: string): ProviderOption[] {
  const [providers, setProviders] =
    useState<ProviderOption[]>(FALLBACK_PROVIDERS);
  useEffect(() => {
    if (!token) return;
    let active = true;
    fetch(`${API}/providers`, { headers: { Authorization: token } })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!active || !data || !Array.isArray(data.providers)) return;
        setProviders(data.providers as ProviderOption[]);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [token]);
  return providers;
}

type WorkspaceItem = {
  collection_id: string;
  name: string;
  description?: string;
};

const SESSION_STORAGE_KEY = "rag_foundry_session_v1";

function loadStoredSession(): Session | null {
  try {
    const raw = localStorage.getItem(SESSION_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<Session>;
    if (!parsed || typeof parsed.token !== "string" || !parsed.token.trim()) {
      return null;
    }
    return parsed as Session;
  } catch {
    return null;
  }
}

function App() {
  const [page, setPage] = useState<Page>("Overview");
  const [session, setSession] = useState<Session | null>(() => loadStoredSession());
  useEffect(() => {
    try {
      if (session) {
        localStorage.setItem(SESSION_STORAGE_KEY, JSON.stringify(session));
      } else {
        localStorage.removeItem(SESSION_STORAGE_KEY);
      }
    } catch {
      // Ignore storage quota or privacy-mode errors.
    }
  }, [session]);
  const [collection, setCollection] = useState("workspace");
  const [workspaces, setWorkspaces] = useState<WorkspaceItem[]>([
    { collection_id: "workspace", name: "Current workspace" },
  ]);
  const [wsMenuOpen, setWsMenuOpen] = useState(false);
  const [wsModalOpen, setWsModalOpen] = useState(false);
  const [newWsId, setNewWsId] = useState("");
  const [newWsName, setNewWsName] = useState("");
  const [newWsDesc, setNewWsDesc] = useState("");
  const [wsError, setWsError] = useState("");
  const [wsBusy, setWsBusy] = useState(false);

  const loadWorkspaces = useCallback(async (authToken: string) => {
    try {
      const response = await fetch(`${API}/workspaces`, {
        headers: authToken ? { Authorization: authToken } : {},
      });
      if (!response.ok) return;
      const data = await response.json().catch(() => ({}));
      if (Array.isArray(data.workspaces) && data.workspaces.length > 0) {
        setWorkspaces(data.workspaces);
      }
    } catch {
      // Keep default workspace list if API is temporarily unavailable.
    }
  }, []);

  useEffect(() => {
    let active = true;
    fetch(`${API}/workspace`)
      .then((response) => (response.ok ? response.json() : null))
      .then((data: unknown) => {
        if (
          active &&
          data &&
          typeof data === "object" &&
          "collection_id" in data &&
          typeof data.collection_id === "string" &&
          data.collection_id.trim()
        )
          setCollection(data.collection_id);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);
  useEffect(() => {
    if (!session) return;
    const timer = window.setTimeout(
      () => void loadWorkspaces(session.token),
      0,
    );
    return () => window.clearTimeout(timer);
  }, [session, loadWorkspaces]);
  useEffect(() => {
    if (!session) return;
    const remaining = session.expiresAt * 1000 - Date.now();
    const timer = window.setTimeout(
      () => setSession(null),
      Math.max(0, remaining),
    );
    return () => window.clearTimeout(timer);
  }, [session]);

  async function createWorkspace(event: FormEvent) {
    event.preventDefault();
    if (!session) return;
    setWsError("");
    setWsBusy(true);
    try {
      const response = await fetch(`${API}/workspaces`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: session.token,
        },
        body: JSON.stringify({
          collection_id: newWsId.trim().toLowerCase(),
          name: newWsName.trim(),
          description: newWsDesc.trim(),
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail ?? `Create failed (${response.status})`);
      }
      setWorkspaces((current) => [...current, data as WorkspaceItem]);
      setCollection(data.collection_id);
      setWsModalOpen(false);
      setWsMenuOpen(false);
      setNewWsId("");
      setNewWsName("");
      setNewWsDesc("");
    } catch (error) {
      setWsError(
        error instanceof Error ? error.message : "Could not create workspace.",
      );
    } finally {
      setWsBusy(false);
    }
  }

  if (!session) {
    return (
      <LoginPortal
        onSignedIn={(nextSession) => {
          const endUserOnly =
            nextSession.roles.length === 1 &&
            nextSession.roles[0] === "End User";
          setPage(endUserOnly ? "Retrieval" : "Overview");
          setSession(nextSession);
        }}
      />
    );
  }
  const { role, roles, token } = session;
  const isEndUserOnly = roles.length === 1 && roles[0] === "End User";
  const canCreateWorkspace =
    roles.includes("Admin") || roles.includes("Platform Manager");
  const activeWorkspace =
    workspaces.find((item) => item.collection_id === collection) ??
    workspaces[0];
  const activePage: Page = isEndUserOnly ? "Retrieval" : page;
  function navigate(next: Page) {
    if (canOpen(roles, next)) setPage(next);
  }
  const userPages = nav.filter((item) => canOpen(roles, item.label));

  return (
    <div className={`shell ${isEndUserOnly ? "user-shell" : ""}`}>
      {!isEndUserOnly && (
        <aside className="rail">
          <div className="logo-lockup">
            <span className="logo-square">R</span>
            <span>
              <b>RAG Foundry</b>
              <small>Knowledge workspace</small>
            </span>
          </div>
          <div className="workspace-switcher-wrap">
            <button
              type="button"
              className="workspace-picker"
              onClick={() => setWsMenuOpen((open) => !open)}
              aria-expanded={wsMenuOpen}
            >
              <span className="workspace-mark">
                {(activeWorkspace?.name || "W").slice(0, 1).toUpperCase()}
              </span>
              <span>
                <small>WORKSPACE</small>
                <b>{activeWorkspace?.name ?? collection}</b>
              </span>
              <span className="down">⌄</span>
            </button>
            {wsMenuOpen && (
              <div className="workspace-menu" role="menu">
                {workspaces.map((item) => (
                  <button
                    key={item.collection_id}
                    type="button"
                    className={`workspace-menu-item ${
                      item.collection_id === collection ? "active" : ""
                    }`}
                    onClick={() => {
                      setCollection(item.collection_id);
                      setWsMenuOpen(false);
                    }}
                  >
                    <b>{item.name}</b>
                    <small>{item.collection_id}</small>
                  </button>
                ))}
                {canCreateWorkspace && (
                  <button
                    type="button"
                    className="workspace-menu-create"
                    onClick={() => {
                      setWsMenuOpen(false);
                      setWsError("");
                      setWsModalOpen(true);
                    }}
                  >
                    ＋ New workspace / use case
                  </button>
                )}
              </div>
            )}
          </div>
          {wsModalOpen && (
            <div className="ws-modal-backdrop" role="dialog" aria-modal="true">
              <form
                className="ws-modal-card"
                onSubmit={(event) => void createWorkspace(event)}
              >
                <h3>Create workspace / use case</h3>
                <p>Each workspace has isolated documents, config, and chats.</p>
                {wsError && (
                  <div className="access-notice error" role="alert">
                    {wsError}
                  </div>
                )}
                <label className="access-field">
                  <span>Display name</span>
                  <input
                    value={newWsName}
                    onChange={(event) => setNewWsName(event.target.value)}
                    placeholder="e.g. HR Policy Assistant"
                    required
                  />
                </label>
                <label className="access-field">
                  <span>Workspace ID (slug)</span>
                  <input
                    value={newWsId}
                    onChange={(event) => setNewWsId(event.target.value)}
                    placeholder="e.g. hr-assistant"
                    required
                  />
                </label>
                <label className="access-field">
                  <span>Description (optional)</span>
                  <input
                    value={newWsDesc}
                    onChange={(event) => setNewWsDesc(event.target.value)}
                    placeholder="Short purpose for this assistant"
                  />
                </label>
                <div className="saved-schema-editor-actions">
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => setWsModalOpen(false)}
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    className="primary"
                    disabled={wsBusy || !newWsId.trim() || !newWsName.trim()}
                  >
                    {wsBusy ? "Creating…" : "Create workspace"}
                  </button>
                </div>
              </form>
            </div>
          )}
          {["WORKSPACE", "DATA", "ASSISTANT", "QUALITY"].map((group) => {
            const items = userPages.filter((item) => item.group === group);
            if (!items.length) return null;
            return (
              <div className="rail-group" key={group}>
                <small>{group}</small>
                {items.map((item) => (
                  <button
                    key={item.label}
                    className={`rail-item ${activePage === item.label ? "current" : ""}`}
                    onClick={() => setPage(item.label)}
                  >
                    <span>{item.icon}</span>
                    {item.label}
                  </button>
                ))}
              </div>
            );
          })}
          <div className="rail-bottom">
            <span className="green-dot" /> Signed in
            <span className="rail-muted">· local account</span>
          </div>
        </aside>
      )}
      <main className="workspace-main">
        <header className="bar">
          <div className="breadcrumbs">
            {isEndUserOnly ? (
              <>
                <span className="logo-square">R</span> <b>RAG Foundry</b>
              </>
            ) : (
              <>
                Workspace <span>/</span> <b>{activePage}</b>
              </>
            )}
          </div>
          <div className="bar-right">
            <span className="preview-badge">
              <i /> {session.userId}
            </span>
            <span className="avatar" title={roles.join(", ")}>
              {roles.length > 1 ? `+${roles.length}` : roleShort(role)}
            </span>
            <button
              className="exit-preview"
              onClick={() => {
                setPage("Overview");
                setSession(null);
              }}
            >
              Sign out
            </button>
          </div>
        </header>
        <div className="canvas">
          {activePage === "Overview" && (
            <Overview
              role={role}
              roles={roles}
              collection={collection}
              token={token}
              onNavigate={navigate}
            />
          )}
          {activePage === "Ingestion" && (
            <Ingestion
              collection={collection}
              token={token}
              canUpload={roles.includes("Admin")}
            />
          )}
          {activePage === "Retrieval" && (
            <Retrieval
              collection={collection}
              token={token}
              userId={session.userId}
              role={role}
              dataScopes={session.dataScopes}
            />
          )}
          {activePage === "Configuration" &&
            roles.includes("Platform Manager") && (
              <Configuration
                collection={collection}
                token={token}
                canPublish={roles.includes("Platform Manager")}
              />
            )}
          {activePage === "Evaluations" && roles.includes("Admin") && (
            <Evaluations collection={collection} token={token} />
          )}
          {activePage === "Access" && roles.includes("Admin") && (
            <Access token={token} />
          )}
          <footer className="foot">
            <span>RAG Foundry</span>
            <span>Single agent · Responses API</span>
            <span>Authorization is checked by the backend</span>
          </footer>
        </div>
      </main>
    </div>
  );
}

type TrackedIngestionJob = { jobId: string; collection: string };
const trackedJobsKey = "rag-foundry.ingestion-jobs.v1";

function loadTrackedJobs(): TrackedIngestionJob[] {
  try {
    const value: unknown = JSON.parse(
      localStorage.getItem(trackedJobsKey) ?? "[]",
    );
    if (!Array.isArray(value)) return [];
    return value.filter((item): item is TrackedIngestionJob => {
      if (!item || typeof item !== "object") return false;
      const job = item as Record<string, unknown>;
      return (
        typeof job.jobId === "string" && typeof job.collection === "string"
      );
    });
  } catch {
    return [];
  }
}

function mergeTrackedJobs(
  current: TrackedIngestionJob[],
  added: TrackedIngestionJob[],
): TrackedIngestionJob[] {
  const known = new Set(
    current.map((job) => `${job.collection}\u0000${job.jobId}`),
  );
  const unique = added.filter((job) => {
    const key = `${job.collection}\u0000${job.jobId}`;
    if (known.has(key)) return false;
    known.add(key);
    return true;
  });
  return [...unique, ...current];
}

function LoginPortal({
  onSignedIn,
}: {
  onSignedIn: (session: Session) => void;
}) {
  const [userId, setUserId] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  async function signIn(event: FormEvent) {
    event.preventDefault();
    setNotice("");
    setBusy(true);
    try {
      const response = await fetch(`${API}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: userId.trim(), password }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(
          response.status === 404
            ? "Local sign-in is not configured on the backend."
            : response.status === 502
              ? "The backend API is not responding. Start the API at the configured proxy target, then try again."
              : (data.detail ?? `Sign-in failed (${response.status})`),
        );
      }
      if (
        typeof data.access_token !== "string" ||
        !["Platform Manager", "Admin", "End User"].includes(data.role) ||
        typeof data.user_id !== "string" ||
        typeof data.expires_at !== "number"
      ) {
        throw new Error("The sign-in response is incomplete.");
      }
      setPassword("");
      onSignedIn({
        token: `Bearer ${data.access_token}`,
        userId: data.user_id,
        role: data.role,
        roles: normalizeRoles(data.roles, data.role),
        dataScopes: Array.isArray(data.data_scopes)
          ? data.data_scopes.filter(
              (scope: unknown): scope is "shared" | "confidential" =>
                scope === "shared" || scope === "confidential",
            )
          : ["shared"],
        expiresAt: data.expires_at,
      });
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Sign-in failed.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="login-page">
      <section className="login-story">
        <div className="login-brand">
          <span className="logo-square">R</span>
          <span>RAG Foundry</span>
        </div>
        <div className="login-story-copy">
          <div className="eyebrow">YOUR KNOWLEDGE WORKSPACE</div>
          <h1>Your knowledge workspace</h1>
          <p>
            Search trusted documents, structured data and knowledge graph
            evidence through one assistant.
          </p>
          <div className="login-feature-list">
            <span>✓ Authorized evidence and source citations</span>
            <span>✓ Documents, tables and graph knowledge</span>
            <span>✓ One workspace with role-aware experiences</span>
          </div>
        </div>
        <small className="login-story-foot">
          RAG Foundry · Knowledge workspace
        </small>
      </section>
      <section className="login-side">
        <div className="login-card">
          <div className="eyebrow">WELCOME BACK</div>
          <h2>Sign in to your workspace</h2>
          <p className="login-intro">Sign in with a local account.</p>
          <form onSubmit={(event) => void signIn(event)}>
            <label className="login-field">
              User ID
              <input
                autoComplete="username"
                value={userId}
                onChange={(event) => setUserId(event.target.value)}
                required
                maxLength={256}
                placeholder="Your configured user ID"
              />
            </label>
            <label className="login-field">
              Password
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                required
                maxLength={4096}
                placeholder="Enter your password"
              />
            </label>
            <button
              className="primary login-submit"
              type="submit"
              disabled={busy || !userId.trim() || !password}
            >
              {busy ? "Signing in…" : "Sign in"}
            </button>
          </form>
          {notice && (
            <div className="login-notice" role="status">
              {notice}
            </div>
          )}
          <p className="login-preview-note">
            Accounts and roles are configured by the local backend
            administrator.
          </p>
        </div>
        <div className="login-help">
          Need access? Contact your workspace administrator.
        </div>
      </section>
    </main>
  );
}

function Heading({
  eyebrow,
  title,
  text,
  action,
}: {
  eyebrow: string;
  title: string;
  text: string;
  action?: ReactNode;
}) {
  return (
    <div className="heading">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
        <p>{text}</p>
      </div>
      {action}
    </div>
  );
}
function Panel({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return <section className={`panel ${className}`}>{children}</section>;
}
function Banner({
  title,
  text,
  status = "BACKEND STATUS",
}: {
  title: string;
  text: string;
  status?: string;
}) {
  return (
    <div className="banner">
      <span>i</span>
      <div>
        <b>{title}</b>
        <p>{text}</p>
      </div>
      <small>{status}</small>
    </div>
  );
}

function Overview({
  role,
  roles,
  collection,
  token,
  onNavigate,
}: {
  role: Role;
  roles: Role[];
  collection: string;
  token: string;
  onNavigate: (page: Page) => void;
}) {
  const isAdmin = roles.includes("Admin");
  const isEndUserOnly = roles.length === 1 && roles[0] === "End User";
  const [pulse, setPulse] = useState<{
    loading: boolean;
    documents: number | null;
    jobsTotal: number | null;
    jobsPublished: number;
    jobsFailed: number;
    jobsPending: number;
    latestConfigVersion: number | null;
    evalRuns: number | null;
    recentJobs: Job[];
  }>({
    loading: true,
    documents: null,
    jobsTotal: null,
    jobsPublished: 0,
    jobsFailed: 0,
    jobsPending: 0,
    latestConfigVersion: null,
    evalRuns: null,
    recentJobs: [],
  });

  useEffect(() => {
    if (!collection.trim() || isEndUserOnly) return;
    let active = true;
    const headers: HeadersInit = token ? { Authorization: token } : {};
    const encoded = encodeURIComponent(collection.trim());
    void (async () => {
      const [jobsRes, versionsRes, evalsRes] = await Promise.allSettled([
        fetch(`${API}/collections/${encoded}/ingestion-jobs`, { headers }),
        fetch(
          `${API}/collections/${encoded}/retrieval-configuration/versions`,
          {
            headers,
          },
        ),
        isAdmin
          ? fetch(`${API}/evaluation/runs?collection_id=${encoded}`, {
              headers,
            })
          : Promise.resolve(null),
      ]);
      if (!active) return;
      let documents: number | null = null;
      let jobsTotal: number | null = null;
      let jobsPublished = 0;
      let jobsFailed = 0;
      let jobsPending = 0;
      let recentJobs: Job[] = [];
      if (jobsRes.status === "fulfilled" && jobsRes.value.ok) {
        const data = await jobsRes.value.json().catch(() => ({}));
        const list = Array.isArray(data.jobs) ? (data.jobs as Job[]) : [];
        jobsTotal = list.length;
        const publishedDocs = new Set<string>();
        for (const item of list) {
          if (item.status === "published") {
            jobsPublished += 1;
            const docId = (item as { document_id?: unknown }).document_id;
            if (typeof docId === "string" && docId) publishedDocs.add(docId);
          } else if (item.status === "failed" || item.status === "rejected") {
            jobsFailed += 1;
          } else {
            jobsPending += 1;
          }
        }
        documents = publishedDocs.size;
        recentJobs = list.slice(0, 6);
      }
      let latestConfigVersion: number | null = null;
      if (versionsRes.status === "fulfilled" && versionsRes.value.ok) {
        const data = await versionsRes.value.json().catch(() => ({}));
        const versions = Array.isArray(data.versions) ? data.versions : [];
        const maxVer = versions.reduce(
          (best: number | null, item: { version?: unknown }) => {
            if (typeof item.version !== "number") return best;
            return best === null || item.version > best ? item.version : best;
          },
          null,
        );
        latestConfigVersion = maxVer;
      }
      let evalRuns: number | null = null;
      if (
        evalsRes.status === "fulfilled" &&
        evalsRes.value !== null &&
        evalsRes.value.ok
      ) {
        const data = await evalsRes.value.json().catch(() => ({}));
        evalRuns = Array.isArray(data.runs) ? data.runs.length : null;
      }
      if (!active) return;
      setPulse({
        loading: false,
        documents,
        jobsTotal,
        jobsPublished,
        jobsFailed,
        jobsPending,
        latestConfigVersion,
        evalRuns,
        recentJobs,
      });
    })();
    return () => {
      active = false;
    };
  }, [collection, isAdmin, isEndUserOnly, token]);

  const roleText: Record<Role, string> = {
    "Platform Manager":
      "Publish retrieval prompts, tools, filters and domain knowledge.",
    Admin: "Upload data, review ingestion, evaluate quality and manage users.",
    "End User": "Ask questions and see permitted answers and sources.",
  };
  const jobBreakdown =
    pulse.jobsTotal === null
      ? "Collection-scoped status"
      : `${pulse.jobsPublished} published · ${pulse.jobsFailed} failed${pulse.jobsPending ? ` · ${pulse.jobsPending} active` : ""}`;
  return (
    <>
      <Heading
        eyebrow="YOUR WORKSPACE"
        title="Workspace overview"
        text="A clear view of ingestion, retrieval and evaluation."
        action={
          isAdmin ? (
            <button className="primary" onClick={() => onNavigate("Ingestion")}>
              ＋ Upload documents
            </button>
          ) : undefined
        }
      />
      <div className="welcome">
        <span className="welcome-star">✦</span>
        <div>
          <b>Welcome to your RAG workspace</b>
          <p>
            Your workspace is configured automatically. Upload a document, then
            try a question in the retrieval playground.
          </p>
        </div>
        <button className="link-button" onClick={() => onNavigate("Retrieval")}>
          Open playground →
        </button>
      </div>
      <div className="section-head">
        <div>
          <h2>Workspace pulse</h2>
          <p>Live status is loaded for the configured workspace.</p>
        </div>
        <span className="subtle-tag">
          {pulse.loading ? "LOADING…" : "LIVE STATUS"}
        </span>
      </div>
      <div className="stat-row">
        {[
          [
            "Documents",
            pulse.documents === null ? "—" : String(pulse.documents),
            pulse.documents === null
              ? "Open ingestion to track jobs"
              : "Published unique documents",
          ],
          [
            "Ingestion jobs",
            pulse.jobsTotal === null ? "—" : String(pulse.jobsTotal),
            jobBreakdown,
          ],
          [
            "Published config",
            pulse.latestConfigVersion === null
              ? "None"
              : `v${pulse.latestConfigVersion}`,
            pulse.latestConfigVersion === null
              ? "Publish a config before retrieval"
              : "Active collection version",
          ],
          [
            "Evaluation runs",
            pulse.evalRuns === null ? "—" : String(pulse.evalRuns),
            pulse.evalRuns === null
              ? "Collection-scoped history"
              : "Saved evaluation runs",
          ],
        ].map(([label, value, hint]) => (
          <Panel className="stat" key={label}>
            <div>
              {label}
              <span>◌</span>
            </div>
            <strong>{value}</strong>
            <small>{hint}</small>
          </Panel>
        ))}
      </div>
      <div className="overview-bottom">
        <Panel>
          <div className="panel-title">
            <div>
              <h2>Recent activity</h2>
              <p>Latest persisted ingestion jobs</p>
            </div>
            <button
              className="link-button"
              onClick={() => onNavigate("Ingestion")}
            >
              View ingestion →
            </button>
          </div>
          {pulse.recentJobs.length > 0 ? (
            <div className="evaluation-run-list">
              {pulse.recentJobs.map((job) => (
                <div className="evaluation-run-row" key={job.job_id}>
                  <div>
                    <b>{job.original_filename ?? "Submitted document"}</b>
                    <small>
                      {job.data_scope ? `${job.data_scope} · ` : ""}
                      {job.updated_at || job.created_at
                        ? new Date(
                            (job.updated_at ?? job.created_at)!,
                          ).toLocaleString()
                        : job.job_id}
                    </small>
                  </div>
                  <span className={`job-status ${job.status}`}>
                    {job.status.replaceAll("_", " ")}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <div className="empty">
              <span>◷</span>
              <b>
                {pulse.loading ? "Loading activity…" : "No activity available"}
              </b>
              <p>
                {pulse.loading
                  ? "Fetching persisted workspace status."
                  : "Ingest a document to see activity here."}
              </p>
            </div>
          )}
        </Panel>
        <Panel>
          <div className="panel-title">
            <div>
              <h2>{roles.length > 1 ? "Signed-in roles" : "Signed-in role"}</h2>
              <p>Verified by the backend session</p>
            </div>
          </div>
          <div className="role-line">
            <span className="avatar large">
              {roles.length > 1 ? `+${roles.length}` : roleShort(role)}
            </span>
            <div>
              <b>{roles.join(" · ")}</b>
              <p>{roles.map((item) => roleText[item]).join(" ")}</p>
            </div>
          </div>
          <div className="note">
            {roles.length > 1
              ? "These roles are assigned by the backend and cannot be changed in the browser."
              : "This role is assigned by the backend and cannot be changed in the browser."}
          </div>
          {isAdmin ? (
            <button
              className="link-button"
              onClick={() => onNavigate("Access")}
            >
              Review roles →
            </button>
          ) : (
            <span className="access-hint">User access is managed by Admin</span>
          )}
        </Panel>
      </div>
    </>
  );
}

function Ingestion({
  collection,
  token,
  canUpload,
}: {
  collection: string;
  token: string;
  canUpload: boolean;
}) {
  const [files, setFiles] = useState<File[]>([]);
  const [dragOver, setDragOver] = useState(false);
  const [skipOcr, setSkipOcr] = useState(true);
  const providers = useProviders(token);
  const [modelProvider, setModelProvider] = useState<string>("");
  const [metadata, setMetadata] = useState("");
  const [graph, setGraph] = useState("");
  const [dataScope, setDataScope] = useState<"shared" | "confidential">(
    "shared",
  );
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [messageKind, setMessageKind] = useState<"success" | "error" | "">("");
  const [jobs, setJobs] = useState<TrackedIngestionJob[]>(loadTrackedJobs);
  const [jobsLoading, setJobsLoading] = useState(false);
  const [jobsError, setJobsError] = useState("");
  const [savedGraphSchema, setSavedGraphSchema] = useState<Record<
    string,
    unknown
  > | null>(null);
  const [schemaBusy, setSchemaBusy] = useState(false);
  const [editingSavedSchema, setEditingSavedSchema] = useState(false);
  const [savedSchemaDraft, setSavedSchemaDraft] = useState("");
  const [schemaNotice, setSchemaNotice] = useState("");
  const [schemaNoticeKind, setSchemaNoticeKind] = useState<
    "success" | "error" | ""
  >("");
  const [apiStatus, setApiStatus] = useState<
    "checking" | "connected" | "unavailable"
  >("checking");
  const loadSavedGraphSchema = useCallback(async () => {
    if (!collection.trim()) return;
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/graph-schema`,
        { headers: token ? { Authorization: token } : {} },
      );
      if (!response.ok) return;
      const data = await response.json().catch(() => ({}));
      setSavedGraphSchema(
        data.graph_schema && typeof data.graph_schema === "object"
          ? data.graph_schema
          : null,
      );
    } catch {
      // Leave current state untouched if the schema check fails temporarily.
    }
  }, [collection, token]);
  function startEditingSavedSchema() {
    setSchemaNotice("");
    setSchemaNoticeKind("");
    setSavedSchemaDraft(
      savedGraphSchema
        ? JSON.stringify(savedGraphSchema, null, 2)
        : JSON.stringify(
            {
              entity_types: [],
              relation_types: [],
            },
            null,
            2,
          ),
    );
    setEditingSavedSchema(true);
  }
  async function saveSavedGraphSchema() {
    setSchemaNotice("");
    setSchemaNoticeKind("");
    let parsed: unknown;
    try {
      parsed = JSON.parse(savedSchemaDraft);
    } catch {
      setSchemaNotice("Graph schema must be valid JSON.");
      setSchemaNoticeKind("error");
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setSchemaNotice("Graph schema must be a JSON object.");
      setSchemaNoticeKind("error");
      return;
    }
    setSchemaBusy(true);
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/graph-schema`,
        {
          method: "PUT",
          headers: {
            "Content-Type": "application/json",
            ...(token ? { Authorization: token } : {}),
          },
          body: JSON.stringify({ graph_schema: parsed }),
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail ?? `Save failed (${response.status})`);
      }
      setSavedGraphSchema(
        data.graph_schema && typeof data.graph_schema === "object"
          ? data.graph_schema
          : (parsed as Record<string, unknown>),
      );
      setEditingSavedSchema(false);
      setSchemaNotice("Saved workspace graph schema updated.");
      setSchemaNoticeKind("success");
    } catch (error) {
      setSchemaNotice(
        error instanceof Error
          ? error.message
          : "Could not save workspace graph schema.",
      );
      setSchemaNoticeKind("error");
    } finally {
      setSchemaBusy(false);
    }
  }
  async function deleteSavedGraphSchema() {
    if (
      !window.confirm(
        "Delete the saved workspace graph schema? Future uploads without a graph schema will run Graphiti schema suggestion again.",
      )
    ) {
      return;
    }
    setSchemaNotice("");
    setSchemaNoticeKind("");
    setSchemaBusy(true);
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/graph-schema`,
        {
          method: "DELETE",
          headers: token ? { Authorization: token } : {},
        },
      );
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail ?? `Delete failed (${response.status})`);
      }
      setSavedGraphSchema(null);
      setEditingSavedSchema(false);
      setSchemaNotice("Saved workspace graph schema deleted.");
      setSchemaNoticeKind("success");
    } catch (error) {
      setSchemaNotice(
        error instanceof Error
          ? error.message
          : "Could not delete saved graph schema.",
      );
      setSchemaNoticeKind("error");
    } finally {
      setSchemaBusy(false);
    }
  }
  useEffect(() => {
    const timer = window.setTimeout(() => void loadSavedGraphSchema(), 0);
    return () => window.clearTimeout(timer);
  }, [loadSavedGraphSchema]);
  const loadPersistedJobs = useCallback(async () => {
    if (!collection.trim()) return;
    setJobsLoading(true);
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/ingestion-jobs`,
        { headers: token ? { Authorization: token } : {} },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(
          data.detail ?? `Could not load ingestion jobs (${response.status})`,
        );
      }
      const list = Array.isArray(data.jobs) ? data.jobs : [];
      const persisted: TrackedIngestionJob[] = list
        .filter(
          (item: unknown): item is { job_id: string } =>
            Boolean(item) &&
            typeof item === "object" &&
            typeof (item as { job_id?: unknown }).job_id === "string",
        )
        .map((item: { job_id: string }) => ({
          jobId: item.job_id,
          collection: collection.trim(),
        }));
      setJobs(persisted);
      setJobsError("");
    } catch (error) {
      setJobsError(
        error instanceof Error
          ? error.message
          : "Could not load persisted ingestion jobs.",
      );
    } finally {
      setJobsLoading(false);
    }
  }, [collection, token]);
  useEffect(() => {
    const timer = window.setTimeout(() => void loadPersistedJobs(), 0);
    return () => window.clearTimeout(timer);
  }, [loadPersistedJobs]);
  useEffect(() => {
    try {
      localStorage.setItem(trackedJobsKey, JSON.stringify(jobs));
    } catch {
      // Tracking remains available in the current page if browser storage is unavailable.
    }
  }, [jobs]);
  useEffect(() => {
    let active = true;
    fetch(`${API}/health`)
      .then(async (response) => {
        if (!response.ok) return false;
        const data = await response.json().catch(() => ({}));
        return data.service === "rag-foundry" && data.status === "ok";
      })
      .then((connected) => {
        if (active) setApiStatus(connected ? "connected" : "unavailable");
      })
      .catch(() => {
        if (active) setApiStatus("unavailable");
      });
    return () => {
      active = false;
    };
  }, []);
  function acceptFiles(candidates: FileList | File[]) {
    const accepted: File[] = [];
    const errors: string[] = [];
    Array.from(candidates).forEach((candidate) => {
      const suffix = candidate.name
        .slice(candidate.name.lastIndexOf("."))
        .toLowerCase();
      if (![".pdf", ".doc", ".docx", ".xls", ".xlsx"].includes(suffix)) {
        errors.push(`${candidate.name}: choose PDF, DOC, DOCX, XLS or XLSX.`);
      } else if (candidate.size > 50 * 1024 * 1024) {
        errors.push(`${candidate.name}: exceeds the 50 MB default limit.`);
      } else {
        accepted.push(candidate);
      }
    });
    setFiles((current) => {
      const added = accepted.filter(
        (candidate) =>
          !current.some(
            (existing) =>
              existing.name === candidate.name &&
              existing.size === candidate.size &&
              existing.lastModified === candidate.lastModified,
          ),
      );
      return [...current, ...added];
    });
    setMessage(errors.join(" "));
    setMessageKind(errors.length ? "error" : "");
  }
  function handleDrop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    setDragOver(false);
    acceptFiles(event.dataTransfer.files);
  }
  async function importSchemaFile(
    candidate: File | undefined,
    kind: "metadata" | "graph",
  ) {
    if (!candidate) return;
    try {
      const parsed: unknown = JSON.parse(await candidate.text());
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed))
        throw new Error("The top-level JSON value must be an object.");
      if (kind === "metadata") setMetadata(JSON.stringify(parsed, null, 2));
      else setGraph(JSON.stringify(parsed, null, 2));
      setMessage(
        `${kind === "metadata" ? "Metadata" : "Graph"} schema loaded from ${candidate.name}.`,
      );
      setMessageKind("success");
    } catch (error) {
      setMessage(
        error instanceof Error
          ? `Could not load ${kind} schema: ${error.message}`
          : `Could not load ${kind} schema.`,
      );
      setMessageKind("error");
    }
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    setMessage("");
    setMessageKind("");
    if (!files.length) {
      setMessage("Choose at least one file to upload.");
      setMessageKind("error");
      return;
    }
    setBusy(true);
    const submitted: { jobId: string; collection: string }[] = [];
    try {
      const parsedMetadata: unknown = JSON.parse(metadata.trim() || "{}");
      if (
        !parsedMetadata ||
        typeof parsedMetadata !== "object" ||
        Array.isArray(parsedMetadata)
      ) {
        throw new Error("Metadata schema JSON must be an object.");
      }
      const parsedGraph: unknown = JSON.parse(graph.trim() || "{}");
      if (
        !parsedGraph ||
        typeof parsedGraph !== "object" ||
        Array.isArray(parsedGraph)
      ) {
        throw new Error("Graph schema JSON must be an object.");
      }
      for (const file of files) {
        const body = new FormData();
        body.append("file", file);
        body.append("data_scope", dataScope);
        body.append("skip_ocr", skipOcr ? "true" : "false");
        if (modelProvider) body.append("model_provider", modelProvider);
        if (metadata.trim()) body.append("metadata_schema", metadata.trim());
        if (graph.trim()) body.append("graph_schema", graph.trim());
        const response = await fetch(
          `${API}/collections/${encodeURIComponent(collection.trim())}/ingestion-jobs`,
          {
            method: "POST",
            headers: token ? { Authorization: token } : {},
            body,
          },
        );
        const data = await response.json().catch(() => ({}));
        if (!response.ok)
          throw new Error(
            `${file.name}: ${data.detail ?? `Request failed (${response.status})`}`,
          );
        if (typeof data.job_id !== "string" || !data.job_id)
          throw new Error(
            `${file.name}: API response did not include a job ID.`,
          );
        submitted.push({
          jobId: data.job_id,
          collection: collection.trim(),
        });
      }
      setJobs((current) => mergeTrackedJobs(current, submitted));
      setMessage(
        `${submitted.length} ingestion job${submitted.length === 1 ? "" : "s"} submitted.`,
      );
      setMessageKind("success");
      setFiles([]);
      if (graph.trim()) {
        setGraph("");
        void loadSavedGraphSchema();
      }
    } catch (error) {
      if (submitted.length)
        setJobs((current) => mergeTrackedJobs(current, submitted));
      setMessage(
        `${submitted.length ? `${submitted.length} file(s) submitted. ` : ""}${error instanceof Error ? error.message : "Could not reach ingestion API."}`,
      );
      setMessageKind("error");
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <Heading
        eyebrow="DATA · INGESTION"
        title={canUpload ? "Upload documents" : "Ingested documents"}
        text={
          canUpload
            ? "Submit PDF, Word or Excel files to an authorized collection."
            : "View documents persisted in the workspace."
        }
      />
      <Panel className="saved-schema-panel">
        <div className="panel-title">
          <div>
            <h2>Saved workspace graph schema</h2>
            <p>
              {savedGraphSchema
                ? `Active — reused automatically on future uploads (${Array.isArray(savedGraphSchema.entity_types) ? savedGraphSchema.entity_types.length : 0} entity types, ${Array.isArray(savedGraphSchema.relation_types) ? savedGraphSchema.relation_types.length : 0} relation types). Skips Graphiti suggestion.`
                : "None saved yet. Add, upload, or approve a graph schema once and it will be persisted for future ingestions."}
            </p>
          </div>
          {canUpload && !editingSavedSchema && (
            <div className="saved-schema-actions">
              <button
                className="secondary"
                type="button"
                disabled={schemaBusy}
                onClick={startEditingSavedSchema}
              >
                {savedGraphSchema ? "Edit schema" : "Add schema"}
              </button>
              {savedGraphSchema && (
                <button
                  className="secondary danger-outline"
                  type="button"
                  disabled={schemaBusy}
                  onClick={() => void deleteSavedGraphSchema()}
                >
                  {schemaBusy ? "Deleting…" : "Delete schema"}
                </button>
              )}
            </div>
          )}
        </div>
        {schemaNotice && (
          <div
            className={`access-notice ${schemaNoticeKind || "info"}`}
            role="status"
          >
            {schemaNotice}
          </div>
        )}
        {editingSavedSchema ? (
          <div className="saved-schema-editor">
            <textarea
              className="json-editor"
              rows={10}
              value={savedSchemaDraft}
              onChange={(event) => setSavedSchemaDraft(event.target.value)}
              spellCheck={false}
              aria-label="Saved workspace graph schema JSON"
            />
            <div className="saved-schema-editor-actions">
              <button
                className="secondary"
                type="button"
                disabled={schemaBusy}
                onClick={() => {
                  setEditingSavedSchema(false);
                  setSchemaNotice("");
                  setSchemaNoticeKind("");
                }}
              >
                Cancel
              </button>
              <button
                className="primary"
                type="button"
                disabled={schemaBusy || !savedSchemaDraft.trim()}
                onClick={() => void saveSavedGraphSchema()}
              >
                {schemaBusy ? "Saving…" : "Save schema"}
              </button>
            </div>
          </div>
        ) : (
          savedGraphSchema && (
            <div className="saved-schema-details">
              <div className="saved-schema-groups">
                {Array.isArray(savedGraphSchema.entity_types) &&
                  savedGraphSchema.entity_types.length > 0 && (
                    <div className="saved-schema-group">
                      <span className="access-control-label">Entity types</span>
                      <div className="saved-schema-chips">
                        {savedGraphSchema.entity_types.map((item, idx) => (
                          <span
                            className="access-role-chip admin"
                            key={`${String(item)}-${idx}`}
                          >
                            {typeof item === "string"
                              ? item
                              : JSON.stringify(item)}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                {Array.isArray(savedGraphSchema.relation_types) &&
                  savedGraphSchema.relation_types.length > 0 && (
                    <div className="saved-schema-group">
                      <span className="access-control-label">
                        Relation types
                      </span>
                      <div className="saved-schema-chips">
                        {savedGraphSchema.relation_types.map((item, idx) => (
                          <span
                            className="access-role-chip pm"
                            key={`${String(item)}-${idx}`}
                          >
                            {typeof item === "string"
                              ? item
                              : JSON.stringify(item)}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
              </div>
              <details className="saved-schema-json">
                <summary>View JSON</summary>
                <pre>{JSON.stringify(savedGraphSchema, null, 2)}</pre>
              </details>
            </div>
          )
        )}
      </Panel>
      {canUpload ? (
        <div className="ingestion-grid">
          <Panel className="form-panel">
            <div className="panel-title">
              <div>
                <h2>New ingestion</h2>
                <p>The upload is sent to the configured backend.</p>
              </div>
              <span className="num-badge">01</span>
            </div>
            <form onSubmit={submit}>
              <p className="context-item">
                Uploads are saved to the configured workspace.
              </p>
              <fieldset className="field">
                <legend>Data access scope</legend>
                <label>
                  <input
                    type="radio"
                    name="ingestion-scope"
                    checked={dataScope === "shared"}
                    onChange={() => setDataScope("shared")}
                  />{" "}
                  Shared
                </label>
                <label>
                  <input
                    type="radio"
                    name="ingestion-scope"
                    checked={dataScope === "confidential"}
                    onChange={() => setDataScope("confidential")}
                  />{" "}
                  Confidential
                </label>
              </fieldset>
              <label className="field checkbox-field">
                <input
                  type="checkbox"
                  checked={skipOcr}
                  onChange={(event) => setSkipOcr(event.target.checked)}
                />{" "}
                Skip OCR (faster for digital text PDFs; skips scanned image
                pages)
              </label>
              <label className="access-field" style={{ marginBottom: 12 }}>
                <span>Ingestion AI model</span>
                <select
                  value={modelProvider}
                  onChange={(event) => setModelProvider(event.target.value)}
                >
                  <option value="">
                    Default (
                    {providers.find((p) => p.is_default)?.label ?? "backend"})
                  </option>
                  {providers.map((item) => (
                    <option
                      key={item.provider}
                      value={item.provider}
                      disabled={!item.configured}
                    >
                      {item.label} ({item.default_model})
                      {item.configured ? "" : " — not configured"}
                    </option>
                  ))}
                </select>
              </label>
              <label
                className={`upload-box ${dragOver ? "drag-over" : ""}`}
                onDragEnter={(event) => {
                  event.preventDefault();
                  setDragOver(true);
                }}
                onDragLeave={(event) => {
                  const bounds = event.currentTarget.getBoundingClientRect();
                  if (
                    event.clientX < bounds.left ||
                    event.clientX > bounds.right ||
                    event.clientY < bounds.top ||
                    event.clientY > bounds.bottom
                  )
                    setDragOver(false);
                }}
                onDragOver={(event) => {
                  event.preventDefault();
                  event.dataTransfer.dropEffect = "copy";
                }}
                onDrop={handleDrop}
              >
                <input
                  type="file"
                  multiple
                  accept=".pdf,.doc,.docx,.xls,.xlsx"
                  onChange={(event) => {
                    if (event.target.files) acceptFiles(event.target.files);
                    event.target.value = "";
                  }}
                />
                <span className="upload-icon">↥</span>
                <b>Drop files here or click to select</b>
                <small>PDF, DOC, DOCX, XLS, XLSX · up to 50 MB per file</small>
              </label>
              {files.length > 0 && (
                <div className="selected-files">
                  <div className="selected-files-head">
                    <b>Selected files ({files.length})</b>
                    <button
                      type="button"
                      className="text-button"
                      onClick={() => setFiles([])}
                    >
                      Clear all
                    </button>
                  </div>
                  {files.map((file) => (
                    <div
                      className="selected-file-row"
                      key={`${file.name}-${file.size}-${file.lastModified}`}
                    >
                      <span className="selected-file-icon">▤</span>
                      <span className="selected-file-copy">
                        <b>{file.name}</b>
                        <small>{(file.size / 1048576).toFixed(2)} MB</small>
                      </span>
                      <button
                        type="button"
                        className="remove-file"
                        aria-label={`Remove ${file.name}`}
                        onClick={() =>
                          setFiles((current) =>
                            current.filter((item) => item !== file),
                          )
                        }
                      >
                        Remove
                      </button>
                    </div>
                  ))}
                </div>
              )}
              <details className="json-fold">
                <summary>
                  Chunk metadata schema{" "}
                  <span>Optional JSON · user-defined fields</span>
                </summary>
                <label className="secondary file-import schema-file-import">
                  Upload metadata JSON
                  <input
                    type="file"
                    accept="application/json,.json"
                    onChange={(event) => {
                      void importSchemaFile(
                        event.target.files?.[0],
                        "metadata",
                      );
                      event.target.value = "";
                    }}
                  />
                </label>
                <textarea
                  value={metadata}
                  onChange={(event) => setMetadata(event.target.value)}
                  rows={5}
                  placeholder={
                    '{ "version": 1, "fields": [{ "name": "department", "type": "string", "cardinality": "one", "definition": "Owning department", "extraction_rule": "Use the department stated in the document", "required": false, "filterable": true }] }'
                  }
                />
              </details>
              <details className="json-fold">
                <summary>
                  Graph schema <span>Optional JSON</span>
                </summary>
                <label className="secondary file-import schema-file-import">
                  Upload graph schema JSON
                  <input
                    type="file"
                    accept="application/json,.json"
                    onChange={(event) => {
                      void importSchemaFile(event.target.files?.[0], "graph");
                      event.target.value = "";
                    }}
                  />
                </label>
                <textarea
                  value={graph}
                  onChange={(event) => setGraph(event.target.value)}
                  rows={5}
                  placeholder="Paste entity and relationship schema JSON"
                />
              </details>
              {message && (
                <div
                  className={
                    messageKind === "success"
                      ? "success-message"
                      : "error-message"
                  }
                  role="status"
                >
                  {message}
                </div>
              )}
              <button
                className="primary stretch"
                disabled={busy || !files.length}
              >
                {busy
                  ? "Submitting files…"
                  : `Submit ${files.length || ""} ingestion job${files.length === 1 ? "" : "s"}`}
              </button>
            </form>
          </Panel>
          <div className="stack">
            <Panel>
              <div className="panel-title">
                <div>
                  <h2>Processing flow</h2>
                  <p>What happens after upload</p>
                </div>
              </div>
              {[
                ["01", "Parse", "Text, page, sheet and chart extraction"],
                ["02", "Index", "Narrative in Qdrant, tables in PostgreSQL"],
                ["03", "Publish", "Active revision becomes searchable"],
              ].map(([num, title, text]) => (
                <div className="process-row" key={num}>
                  <span>{num}</span>
                  <div>
                    <b>{title}</b>
                    <small>{text}</small>
                  </div>
                </div>
              ))}
            </Panel>
            <Panel>
              <div className="panel-title">
                <div>
                  <h2>API connection</h2>
                  <p>
                    {apiStatus === "connected"
                      ? "RAG Foundry API"
                      : API || "Same-origin / Vite proxy"}
                  </p>
                </div>
                <span className={`api-health ${apiStatus}`}>
                  {apiStatus === "checking"
                    ? "Checking"
                    : apiStatus === "connected"
                      ? "Connected"
                      : "Unavailable"}
                </span>
              </div>
              <div className="note">
                {apiStatus === "connected"
                  ? "Upload, job status, schema review and catalog requests can reach this RAG Foundry API."
                  : "Set VITE_API_PROXY_TARGET to the RAG Foundry API. Requests to another service are not accepted as connected."}
              </div>
            </Panel>
          </div>
        </div>
      ) : (
        <Banner
          status="READ ONLY"
          title="Workspace documents"
          text="Documents ingested by Admins are persisted in PostgreSQL and visible here. Only Admins can upload or approve graph schemas."
        />
      )}
      <div className="tracked-jobs-heading">
        <h2>
          Persisted ingestion jobs{jobs.length ? ` (${jobs.length})` : ""}
        </h2>
        <button
          className="text-button"
          disabled={jobsLoading}
          onClick={() => void loadPersistedJobs()}
        >
          {jobsLoading ? "Refreshing…" : "Refresh list"}
        </button>
      </div>
      {jobsError && (
        <div className="error-message" role="alert">
          {jobsError}
        </div>
      )}
      {!jobsLoading && !jobsError && jobs.length === 0 && (
        <Panel>
          <div className="empty">
            <span>▤</span>
            <b>No documents ingested yet</b>
            <p>
              Documents uploaded by an Admin will appear here automatically.
            </p>
          </div>
        </Panel>
      )}
      {jobs.map((job) => (
        <JobMonitor
          key={job.jobId}
          collection={job.collection}
          jobId={job.jobId}
          token={token}
          canReview={canUpload}
          onDeleted={() => void loadPersistedJobs()}
          onSchemaApproved={() => void loadSavedGraphSchema()}
        />
      ))}
    </>
  );
}

type Job = {
  job_id: string;
  document_id?: string;
  data_scope?: string;
  original_filename?: string;
  status: string;
  graph_proposal?: unknown;
  error?: unknown;
  created_at?: string;
  updated_at?: string;
};
type Catalog = {
  tables?: {
    table_id: string;
    postgres_name: string;
    origin: string;
    title?: string;
    row_count: number;
  }[];
  diagnostics?: { diagnostic_id: number; code: string; message: string }[];
};
function JobMonitor({
  collection,
  jobId,
  token,
  canReview = true,
  onDeleted,
  onSchemaApproved,
}: {
  collection: string;
  jobId: string;
  token: string;
  canReview?: boolean;
  onDeleted?: () => void;
  onSchemaApproved?: () => void;
}) {
  const [job, setJob] = useState<Job | null>({
    job_id: jobId,
    status: "queued",
  });
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [schemaText, setSchemaText] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(async () => {
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection)}/ingestion-jobs/${encodeURIComponent(jobId)}`,
        { headers: token ? { Authorization: token } : {} },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok)
        throw new Error(
          data.detail ?? `Status request failed (${response.status})`,
        );
      setJob(data);
      if (data.status === "published") {
        const catalogResponse = await fetch(
          `${API}/collections/${encodeURIComponent(collection)}/ingestion-jobs/${encodeURIComponent(jobId)}/catalog`,
          { headers: token ? { Authorization: token } : {} },
        );
        if (catalogResponse.ok) setCatalog(await catalogResponse.json());
      }
      if (data.status === "waiting_for_schema_review")
        setSchemaText(
          (current) =>
            current || JSON.stringify(data.graph_proposal ?? {}, null, 2),
        );
      setError("");
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Could not load job status.",
      );
    }
  }, [collection, jobId, token]);
  useEffect(() => {
    const immediate = window.setTimeout(() => void refresh(), 0);
    return () => window.clearTimeout(immediate);
  }, [refresh]);
  useEffect(() => {
    if (
      job?.status === "published" ||
      job?.status === "failed" ||
      job?.status === "rejected" ||
      job?.status === "waiting_for_schema_review"
    )
      return;
    const timer = window.setInterval(() => void refresh(), 2500);
    return () => window.clearInterval(timer);
  }, [job?.status, refresh]);
  async function decide(approved: boolean) {
    setBusy(true);
    setError("");
    try {
      const schema = approved ? (JSON.parse(schemaText) as unknown) : null;
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection)}/ingestion-jobs/${encodeURIComponent(jobId)}/graph-schema-decision`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(token ? { Authorization: token } : {}),
          },
          body: JSON.stringify({ approved, graph_schema: schema }),
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok)
        throw new Error(data.detail ?? `Decision failed (${response.status})`);
      if (approved) onSchemaApproved?.();
      await refresh();
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : "Unable to submit schema decision.",
      );
    } finally {
      setBusy(false);
    }
  }
  async function deleteDoc() {
    if (!job?.document_id) return;
    const label = job.original_filename ?? "this document";
    if (
      !window.confirm(
        `Delete "${label}" and all its revisions, tables, vectors, and graph facts? This cannot be undone.`,
      )
    ) {
      return;
    }
    setBusy(true);
    setError("");
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection)}/documents/${encodeURIComponent(job.document_id)}`,
        {
          method: "DELETE",
          headers: token ? { Authorization: token } : {},
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail ?? `Delete failed (${response.status})`);
      }
      onDeleted?.();
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Unable to delete document.",
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <Panel className="job-panel">
      <div className="panel-title">
        <div>
          <div className="eyebrow">INGESTION JOB</div>
          <h2>{job?.original_filename ?? "Submitted document"}</h2>
          <p>Job ID: {jobId}</p>
        </div>
        <div className="actions">
          <button className="secondary" onClick={() => void refresh()}>
            Refresh status
          </button>
          {canReview && job?.document_id && (
            <button
              className="secondary"
              disabled={busy}
              onClick={() => void deleteDoc()}
            >
              Delete document
            </button>
          )}
        </div>
      </div>
      {error && (
        <div className="error-message" role="alert">
          {error}
        </div>
      )}
      {job && (
        <>
          <div className={`job-status ${job.status}`}>
            {job.status.replaceAll("_", " ")}
            {job.data_scope ? ` · ${job.data_scope}` : ""}
          </div>
          <div className="job-progress">
            {[
              "queued",
              "running",
              "waiting for schema review",
              "published",
            ].map((stage) => (
              <span
                key={stage}
                className={
                  job.status.replaceAll("_", " ") === stage ? "active" : ""
                }
              >
                {stage}
              </span>
            ))}
          </div>
          {job.status === "waiting_for_schema_review" && canReview && (
            <div className="schema-review">
              <h3>Review suggested graph schema</h3>
              <p>
                Confirm or reject the proposed schema before ingestion
                continues.
              </p>
              <textarea
                value={schemaText}
                onChange={(event) => setSchemaText(event.target.value)}
                rows={9}
              />
              <div className="actions">
                <button
                  className="secondary"
                  disabled={busy}
                  onClick={() => void decide(false)}
                >
                  Reject schema
                </button>
                <button
                  className="primary"
                  disabled={busy}
                  onClick={() => void decide(true)}
                >
                  {busy ? "Submitting…" : "Approve schema and continue"}
                </button>
              </div>
            </div>
          )}
          {job.error && (
            <div className="error-message">
              {typeof job.error === "string"
                ? job.error
                : JSON.stringify(job.error)}
            </div>
          )}
          {catalog && (
            <div className="catalog-result">
              <h3>Extracted PostgreSQL tables</h3>
              {catalog.tables?.length ? (
                catalog.tables.map((table) => (
                  <div className="catalog-row" key={table.table_id}>
                    <div>
                      <b>{table.title || table.postgres_name}</b>
                      <small>
                        {table.origin} · {table.row_count} rows
                      </small>
                    </div>
                    <code>{table.postgres_name}</code>
                  </div>
                ))
              ) : (
                <p>No structured tables were extracted from this revision.</p>
              )}
              {catalog.diagnostics?.map((item) => (
                <div className="note" key={item.diagnostic_id}>
                  {item.code}: {item.message}
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </Panel>
  );
}

type CitationSource = {
  evidence_id: string;
  document_id?: string | null;
  document_name?: string | null;
  page_number?: number | null;
};

type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  status?: string;
  citations?: string[];
  citationSources?: CitationSource[];
  toolsCalled?: string[];
  configVersion?: string;
  error?: boolean;
  createdAt: number;
};

type ChatThread = {
  id: string;
  title: string;
  messages: ChatMessage[];
  updatedAt: number;
};

const DEFAULT_THREAD_TITLE = "New conversation";
const CHAT_SUGGESTIONS = [
  "When does the Coastal Solar Microgrid Pilot start and how many clinics does it cover?",
  "Compare the Rural Health Pilot and the Coastal Solar Microgrid Pilot.",
  "What is the total monthly patients across active clinics in Karnataka?",
  "Which document mentions cold-chain storage for vaccines?",
];

function chatStorageKey(userId: string, collection: string) {
  return `rag-foundry.chat-threads.v1:${encodeURIComponent(collection)}:${encodeURIComponent(userId)}`;
}

function makeChatId() {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function deriveThreadTitle(text: string): string {
  const cleaned = text.trim().replace(/\s+/g, " ");
  if (!cleaned) return DEFAULT_THREAD_TITLE;
  return cleaned.length > 48 ? `${cleaned.slice(0, 45)}…` : cleaned;
}

function loadChatThreads(userId: string, collection: string): ChatThread[] {
  try {
    const raw = localStorage.getItem(chatStorageKey(userId, collection));
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is ChatThread => {
      if (!item || typeof item !== "object") return false;
      const thread = item as Record<string, unknown>;
      return (
        typeof thread.id === "string" &&
        typeof thread.title === "string" &&
        Array.isArray(thread.messages) &&
        typeof thread.updatedAt === "number"
      );
    });
  } catch {
    return [];
  }
}

function Retrieval({
  collection,
  token,
  userId,
  role,
  dataScopes,
}: {
  collection: string;
  token: string;
  userId: string;
  role: Role;
  dataScopes: Array<"shared" | "confidential">;
}) {
  const isEndUser = role === "End User";
  const [threads, setThreads] = useState<ChatThread[]>(() =>
    loadChatThreads(userId, collection),
  );
  const [activeThreadId, setActiveThreadId] = useState<string>(() => {
    const existing = loadChatThreads(userId, collection);
    return existing[0]?.id ?? "";
  });
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editValue, setEditValue] = useState("");
  const editInputRef = useRef<HTMLInputElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const activeRequestRef = useRef<AbortController | null>(null);

  function cancelActiveRequest() {
    if (activeRequestRef.current) {
      activeRequestRef.current.abort();
      activeRequestRef.current = null;
    }
    setBusy(false);
    setLiveTools([]);
    setLiveStatus("");
  }

  const [question, setQuestion] = useState("");
  const [dataScope, setDataScope] = useState<"shared" | "confidential">(
    "shared",
  );
  const providers = useProviders(token);
  const [modelProvider, setModelProvider] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [liveTools, setLiveTools] = useState<
    Array<{ tool: string; state: "running" | "done" | "error" }>
  >([]);
  const [liveStatus, setLiveStatus] = useState("");

  const activeThread = threads.find((item) => item.id === activeThreadId);
  const messages = activeThread?.messages ?? [];

  const activeDataScope =
    dataScopes.includes("confidential") && !dataScopes.includes("shared")
      ? "confidential"
      : dataScope;

  useEffect(() => {
    try {
      localStorage.setItem(
        chatStorageKey(userId, collection),
        JSON.stringify(threads),
      );
    } catch {
      // Conversations remain available in memory if browser storage is unavailable.
    }
  }, [threads, userId, collection]);

  useEffect(() => {
    if (editingId) editInputRef.current?.focus();
  }, [editingId]);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages.length, busy, activeThreadId]);

  useEffect(() => {
    composerRef.current?.focus();
  }, [activeThreadId, busy]);

  // Load server-side conversation list for the current user & workspace.
  useEffect(() => {
    if (!collection.trim() || !token) return;
    let active = true;
    const encoded = encodeURIComponent(collection.trim());
    fetch(`${API}/collections/${encoded}/conversations`, {
      headers: { Authorization: token },
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!active || !data || !Array.isArray(data.conversations)) return;
        const serverThreads: ChatThread[] = data.conversations.map(
          (row: Record<string, unknown>) => ({
            id: String(row.conversation_id),
            title:
              typeof row.title === "string" && row.title.trim()
                ? row.title
                : DEFAULT_THREAD_TITLE,
            messages: [],
            updatedAt: row.updated_at
              ? Date.parse(String(row.updated_at)) || Date.now()
              : Date.now(),
          }),
        );
        if (serverThreads.length > 0) {
          setThreads((current) => {
            const byId = new Map(current.map((t) => [t.id, t]));
            return serverThreads.map((st) => {
              const local = byId.get(st.id);
              return local && local.messages.length > 0
                ? { ...st, messages: local.messages }
                : st;
            });
          });
          setActiveThreadId((prev) =>
            serverThreads.some((t) => t.id === prev)
              ? prev
              : serverThreads[0].id,
          );
        }
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [collection, token]);

  // Fetch server-side messages when switching to a thread that has none loaded yet.
  useEffect(() => {
    if (!activeThreadId || !collection.trim() || !token) return;
    const target = threads.find((t) => t.id === activeThreadId);
    if (!target || target.messages.length > 0) return;
    if (!/^[0-9a-f-]{36}$/i.test(activeThreadId)) return;
    let active = true;
    const encoded = encodeURIComponent(collection.trim());
    fetch(
      `${API}/collections/${encoded}/conversations/${encodeURIComponent(activeThreadId)}`,
      { headers: { Authorization: token } },
    )
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!active || !data || !Array.isArray(data.messages)) return;
        const loaded: ChatMessage[] = data.messages.map(
          (m: Record<string, unknown>) => ({
            id: String(m.message_id),
            role: m.role === "user" ? "user" : "assistant",
            content: typeof m.content === "string" ? m.content : "",
            status: typeof m.status === "string" ? m.status : undefined,
            citations: Array.isArray(m.citations)
              ? m.citations.filter((c): c is string => typeof c === "string")
              : undefined,
            toolsCalled: Array.isArray(m.tools_called)
              ? m.tools_called.filter((t): t is string => typeof t === "string")
              : undefined,
            configVersion:
              typeof m.config_version === "string"
                ? m.config_version
                : undefined,
            error: Boolean(m.error),
            createdAt: m.created_at
              ? Date.parse(String(m.created_at)) || Date.now()
              : Date.now(),
          }),
        );
        if (loaded.length > 0) {
          setThreads((current) =>
            current.map((t) =>
              t.id === activeThreadId ? { ...t, messages: loaded } : t,
            ),
          );
        }
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [activeThreadId, collection, token]);

  async function ensureServerConversation(
    title: string,
    existingId: string,
  ): Promise<string> {
    if (/^[0-9a-f-]{36}$/i.test(existingId)) return existingId;
    if (!collection.trim() || !token) return existingId;
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/conversations`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: token,
          },
          body: JSON.stringify({ title }),
        },
      );
      if (!response.ok) return existingId;
      const data = await response.json().catch(() => null);
      if (data && typeof data.conversation_id === "string") {
        return data.conversation_id;
      }
    } catch {
      // Fall back to local thread ID if server is offline.
    }
    return existingId;
  }

  function startNewThread() {
    cancelActiveRequest();
    const thread: ChatThread = {
      id: makeChatId(),
      title: DEFAULT_THREAD_TITLE,
      messages: [],
      updatedAt: Date.now(),
    };
    setThreads((current) => [thread, ...current]);
    setActiveThreadId(thread.id);
    setQuestion("");
  }

  function deleteThread(threadId: string) {
    if (activeThreadId === threadId) {
      cancelActiveRequest();
    }
    setThreads((current) => {
      const next = current.filter((item) => item.id !== threadId);
      if (activeThreadId === threadId) {
        setActiveThreadId(next[0]?.id ?? "");
      }
      return next;
    });
    if (/^[0-9a-f-]{36}$/i.test(threadId) && token) {
      void fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/conversations/${encodeURIComponent(threadId)}`,
        { method: "DELETE", headers: { Authorization: token } },
      ).catch(() => undefined);
    }
  }

  function commitRename() {
    if (editingId && editValue.trim()) {
      const nextTitle = editValue.trim();
      const targetId = editingId;
      setThreads((current) =>
        current.map((item) =>
          item.id === targetId
            ? { ...item, title: nextTitle, updatedAt: Date.now() }
            : item,
        ),
      );
      if (/^[0-9a-f-]{36}$/i.test(targetId) && token) {
        void fetch(
          `${API}/collections/${encodeURIComponent(collection.trim())}/conversations/${encodeURIComponent(targetId)}`,
          {
            method: "PATCH",
            headers: {
              "Content-Type": "application/json",
              Authorization: token,
            },
            body: JSON.stringify({ title: nextTitle }),
          },
        ).catch(() => undefined);
      }
    }
    setEditingId(null);
  }

  async function sendQuestion(rawText: string) {
    const trimmed = rawText.trim();
    if (!trimmed || busy) return;

    const now = Date.now();
    let threadId = activeThreadId;
    const derivedTitle = deriveThreadTitle(trimmed);
    if (!threadId || !threads.some((item) => item.id === threadId)) {
      const serverId = await ensureServerConversation(
        derivedTitle,
        makeChatId(),
      );
      const created: ChatThread = {
        id: serverId,
        title: derivedTitle,
        messages: [],
        updatedAt: now,
      };
      threadId = created.id;
      setThreads((current) => [created, ...current]);
      setActiveThreadId(created.id);
    } else if (!/^[0-9a-f-]{36}$/i.test(threadId)) {
      const currentThread = threads.find((item) => item.id === threadId);
      const serverId = await ensureServerConversation(
        currentThread?.title && currentThread.title !== DEFAULT_THREAD_TITLE
          ? currentThread.title
          : derivedTitle,
        threadId,
      );
      if (serverId !== threadId) {
        const oldId = threadId;
        threadId = serverId;
        setThreads((current) =>
          current.map((item) =>
            item.id === oldId ? { ...item, id: serverId } : item,
          ),
        );
        setActiveThreadId(serverId);
      }
    }

    const userMsg: ChatMessage = {
      id: makeChatId(),
      role: "user",
      content: trimmed,
      createdAt: now,
    };
    setThreads((current) =>
      current.map((item) => {
        if (item.id !== threadId) return item;
        const isFirst = item.messages.length === 0;
        return {
          ...item,
          title:
            isFirst && item.title === DEFAULT_THREAD_TITLE
              ? deriveThreadTitle(trimmed)
              : item.title,
          messages: [...item.messages, userMsg],
          updatedAt: now,
        };
      }),
    );
    if (activeRequestRef.current) {
      activeRequestRef.current.abort();
    }
    const controller = new AbortController();
    activeRequestRef.current = controller;
    setQuestion("");
    setBusy(true);
    setLiveTools([]);
    setLiveStatus("Planning tool call…");

    try {
      const requestInit: RequestInit = {
        method: "POST",
        signal: controller.signal,
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: token } : {}),
        },
        body: JSON.stringify({
          collection_id: collection.trim(),
          question: trimmed,
          data_scope: activeDataScope,
          conversation_id: /^[0-9a-f-]{36}$/i.test(threadId) ? threadId : null,
          ...(modelProvider ? { model_provider: modelProvider } : {}),
        }),
      };
      let response = await fetch(`${API}/retrieval/answer/stream`, requestInit);
      if (response.status === 404 || response.status === 405) {
        setLiveStatus("Searching authorized sources…");
        response = await fetch(`${API}/retrieval/answer`, requestInit);
        const fallbackData = await response.json().catch(() => ({}));
        if (!response.ok) {
          throw new Error(
            fallbackData.detail ?? `Request failed (${response.status})`,
          );
        }
        const assistantMsg: ChatMessage = {
          id: makeChatId(),
          role: "assistant",
          content:
            typeof fallbackData.answer === "string" ? fallbackData.answer : "",
          status:
            typeof fallbackData.status === "string"
              ? fallbackData.status
              : "unavailable",
          citations: Array.isArray(fallbackData.citations)
            ? fallbackData.citations.filter(
                (item: unknown): item is string => typeof item === "string",
              )
            : [],
          citationSources: Array.isArray(fallbackData.citation_sources)
            ? (fallbackData.citation_sources as CitationSource[])
            : [],
          toolsCalled: Array.isArray(fallbackData.tools_called)
            ? fallbackData.tools_called.filter(
                (item: unknown): item is string => typeof item === "string",
              )
            : [],
          configVersion:
            typeof fallbackData.configuration_version === "string" ||
            typeof fallbackData.configuration_version === "number"
              ? String(fallbackData.configuration_version)
              : "",
          createdAt: Date.now(),
        };
        setThreads((current) =>
          current.map((item) =>
            item.id === threadId
              ? {
                  ...item,
                  messages: [...item.messages, assistantMsg],
                  updatedAt: Date.now(),
                }
              : item,
          ),
        );
        return;
      }
      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error(
          errData.detail ?? `Request failed (${response.status})`,
        );
      }
      if (!response.body) {
        throw new Error("Streaming response body is unavailable.");
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finalPayload: Record<string, unknown> | null = null;
      const observedTools: string[] = [];

      const handleEvent = (event: Record<string, unknown>) => {
        if (event.type === "tool_start" && typeof event.tool === "string") {
          const toolName = event.tool;
          observedTools.push(toolName);
          setLiveStatus(`Calling ${toolName}…`);
          setLiveTools((current) => [
            ...current,
            { tool: toolName, state: "running" },
          ]);
        } else if (
          event.type === "tool_end" &&
          typeof event.tool === "string"
        ) {
          const toolName = event.tool;
          const ok = Boolean(event.ok);
          setLiveTools((current) => {
            const next = [...current];
            for (let idx = next.length - 1; idx >= 0; idx -= 1) {
              if (
                next[idx].tool === toolName &&
                next[idx].state === "running"
              ) {
                next[idx] = { tool: toolName, state: ok ? "done" : "error" };
                break;
              }
            }
            return next;
          });
        } else if (
          event.type === "status" &&
          typeof event.message === "string"
        ) {
          setLiveStatus(event.message);
        } else if (event.type === "result") {
          finalPayload = event;
        } else if (event.type === "error") {
          throw new Error(
            typeof event.detail === "string"
              ? event.detail
              : "Retrieval failed.",
          );
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";
        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line) continue;
          const parsed = JSON.parse(line) as Record<string, unknown>;
          handleEvent(parsed);
        }
      }
      if (buffer.trim()) {
        handleEvent(JSON.parse(buffer.trim()) as Record<string, unknown>);
      }
      if (!finalPayload) {
        throw new Error("Retrieval stream ended without a final answer.");
      }
      const data = finalPayload as Record<string, unknown>;
      const toolsCalled = Array.isArray(data.tools_called)
        ? data.tools_called.filter(
            (item): item is string => typeof item === "string",
          )
        : observedTools;
      const assistantMsg: ChatMessage = {
        id: makeChatId(),
        role: "assistant",
        content: typeof data.answer === "string" ? data.answer : "",
        status: typeof data.status === "string" ? data.status : "unavailable",
        citations: Array.isArray(data.citations)
          ? data.citations.filter(
              (item): item is string => typeof item === "string",
            )
          : [],
        citationSources: Array.isArray(data.citation_sources)
          ? (data.citation_sources as CitationSource[])
          : [],
        toolsCalled,
        configVersion:
          typeof data.configuration_version === "string" ||
          typeof data.configuration_version === "number"
            ? String(data.configuration_version)
            : "",
        createdAt: Date.now(),
      };
      setThreads((current) =>
        current.map((item) =>
          item.id === threadId
            ? {
                ...item,
                messages: [...item.messages, assistantMsg],
                updatedAt: Date.now(),
              }
            : item,
        ),
      );
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === "AbortError") {
        return;
      }
      const errorMsg: ChatMessage = {
        id: makeChatId(),
        role: "assistant",
        content:
          cause instanceof Error
            ? cause.message
            : "Could not reach retrieval API.",
        error: true,
        createdAt: Date.now(),
      };
      setThreads((current) =>
        current.map((item) =>
          item.id === threadId
            ? {
                ...item,
                messages: [...item.messages, errorMsg],
                updatedAt: Date.now(),
              }
            : item,
        ),
      );
    } finally {
      if (activeRequestRef.current === controller) {
        activeRequestRef.current = null;
        setBusy(false);
        setLiveTools([]);
        setLiveStatus("");
      }
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void sendQuestion(question);
  }

  const orderedThreads = [...threads].sort(
    (left, right) => right.updatedAt - left.updatedAt,
  );

  return (
    <>
      <Heading
        eyebrow={isEndUser ? "ASSISTANT" : "ASSISTANT · PLAYGROUND"}
        title={isEndUser ? "Assistant" : "Ask your knowledge base"}
        text={
          isEndUser
            ? "Ask questions across your authorized documents and data."
            : "Test the single-agent retrieval route and inspect returned citations."
        }
        action={
          !isEndUser ? (
            <span className="published-chip">
              <i /> Host-published config
            </span>
          ) : undefined
        }
      />
      <div className="playground user-mode">
        <Panel className="chat-shell">
          <aside className="thread-sidebar" aria-label="Conversations">
            <button
              type="button"
              className="new-thread-btn"
              onClick={startNewThread}
            >
              <span>＋</span> New conversation
            </button>
            <div className="thread-sidebar-label">Recent</div>
            <nav className="thread-list">
              {orderedThreads.length === 0 ? (
                <div className="thread-empty">No conversations yet.</div>
              ) : (
                orderedThreads.map((thread) => {
                  const isActive = thread.id === activeThreadId;
                  return (
                    <div
                      key={thread.id}
                      className={`thread-row ${isActive ? "active" : ""}`}
                    >
                      {editingId === thread.id ? (
                        <input
                          ref={editInputRef}
                          className="thread-rename-input"
                          value={editValue}
                          onChange={(event) => setEditValue(event.target.value)}
                          onBlur={commitRename}
                          onKeyDown={(event) => {
                            if (event.key === "Enter") commitRename();
                            if (event.key === "Escape") setEditingId(null);
                          }}
                        />
                      ) : (
                        <button
                          type="button"
                          className="thread-select-btn"
                          onClick={() => setActiveThreadId(thread.id)}
                        >
                          <span className="thread-icon">▤</span>
                          <span className="thread-title">{thread.title}</span>
                        </button>
                      )}
                      {editingId !== thread.id && (
                        <div className="thread-actions">
                          <button
                            type="button"
                            aria-label="Rename conversation"
                            title="Rename"
                            onClick={() => {
                              setEditingId(thread.id);
                              setEditValue(thread.title);
                            }}
                          >
                            ✎
                          </button>
                          <button
                            type="button"
                            aria-label="Delete conversation"
                            title="Delete"
                            onClick={() => deleteThread(thread.id)}
                          >
                            ✕
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </nav>
            <div className="thread-storage-note">
              Saved locally in this browser
            </div>
          </aside>
          <div className="chat-main">
            <div className="chat-head">
              <span className="spark">✦</span>
              <div>
                <b>{activeThread?.title ?? "RAG assistant"}</b>
                <small>
                  {isEndUser
                    ? "Grounded answers with citations"
                    : "One agent · configured tool registry"}
                </small>
              </div>
              <span className="ready-chip">{busy ? "Searching" : "Ready"}</span>
            </div>
            <div className="chat-content" ref={scrollRef}>
              {messages.length === 0 && !busy ? (
                <div className="chat-empty">
                  <span className="big-spark">✦</span>
                  <h2>Start with a question</h2>
                  <p>Ask about content in your authorized collection.</p>
                  {CHAT_SUGGESTIONS.map((suggestion) => (
                    <button
                      type="button"
                      key={suggestion}
                      onClick={() => void sendQuestion(suggestion)}
                    >
                      {suggestion}
                      <span>↗</span>
                    </button>
                  ))}
                </div>
              ) : (
                <div className="messages">
                  {messages.map((message) =>
                    message.role === "user" ? (
                      <div className="user-bubble" key={message.id}>
                        {message.content}
                      </div>
                    ) : message.error ? (
                      <div
                        className="error-message chat-msg-gap"
                        key={message.id}
                      >
                        {message.content}
                      </div>
                    ) : (
                      <div className="answer" key={message.id}>
                        <div>
                          <span className="spark">✦</span>
                          <b>Answer</b>
                          {message.status && (
                            <span className={`status-chip ${message.status}`}>
                              {message.status}
                            </span>
                          )}
                          {message.configVersion && (
                            <span className="subtle-tag">
                              v{message.configVersion}
                            </span>
                          )}
                        </div>
                        <p>{message.content}</p>
                        {message.toolsCalled &&
                          message.toolsCalled.length > 0 && (
                            <section className="tool-trace-list">
                              <small>TOOLS CALLED</small>
                              <div className="tool-trace-chips">
                                {message.toolsCalled.map((tool, idx) => (
                                  <span
                                    className="tool-trace-chip"
                                    key={`${tool}-${idx}`}
                                  >
                                    ⚙ {tool}
                                  </span>
                                ))}
                              </div>
                            </section>
                          )}
                        {message.citations && message.citations.length > 0 && (
                          <section className="citation-list">
                            <small>CITED REPORTS</small>
                            {(message.citationSources && message.citationSources.length > 0
                              ? message.citationSources
                              : message.citations.map((id) => ({
                                  evidence_id: id,
                                  document_id: null,
                                  document_name: null,
                                  page_number: null,
                                }))
                            ).map((source) => {
                              const label = source.document_name
                                ? source.page_number
                                  ? `${source.document_name} · p.${source.page_number}`
                                  : source.document_name
                                : source.evidence_id;
                              if (source.document_id) {
                                return (
                                  <button
                                    type="button"
                                    className="citation citation-link"
                                    key={`${source.evidence_id}-${source.page_number ?? ""}`}
                                    title={`Open ${source.document_name ?? source.document_id}`}
                                    onClick={async () => {
                                      try {
                                        const params = new URLSearchParams({
                                          collection_id: collection.trim(),
                                          data_scope: activeDataScope,
                                        });
                                        const resp = await fetch(
                                          `${API}/retrieval/documents/${encodeURIComponent(source.document_id!)}/file?${params.toString()}`,
                                          { headers: token ? { Authorization: token } : {} },
                                        );
                                        if (!resp.ok) {
                                          throw new Error(`Unable to open document (${resp.status})`);
                                        }
                                        const blob = await resp.blob();
                                        const url = URL.createObjectURL(blob);
                                        const pageHash = source.page_number ? `#page=${source.page_number}` : "";
                                        window.open(`${url}${pageHash}`, "_blank", "noopener,noreferrer");
                                        window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
                                      } catch (err) {
                                        console.error(err);
                                      }
                                    }}
                                  >
                                    📄 {label}
                                  </button>
                                );
                              }
                              return (
                                <span className="citation" key={source.evidence_id}>
                                  ▤ {label}
                                </span>
                              );
                            })}
                          </section>
                        )}
                      </div>
                    ),
                  )}
                  {busy && (
                    <div className="pending-answer chat-msg-gap tool-live-box">
                      <div className="tool-live-status">
                        {liveStatus || "Planning tool call…"}
                      </div>
                      {liveTools.length > 0 && (
                        <div className="tool-trace-chips">
                          {liveTools.map((entry, idx) => (
                            <span
                              className={`tool-trace-chip ${entry.state}`}
                              key={`${entry.tool}-${idx}`}
                            >
                              {entry.state === "running"
                                ? "◌"
                                : entry.state === "done"
                                  ? "✓"
                                  : "!"}{" "}
                              {entry.tool}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
            <form className="composer" onSubmit={submit}>
              <div className="composer-options">
                {dataScopes.includes("confidential") &&
                  dataScopes.includes("shared") && (
                    <label className="composer-scope">
                      Search scope
                      <select
                        value={activeDataScope}
                        onChange={(event) =>
                          setDataScope(
                            event.target.value as "shared" | "confidential",
                          )
                        }
                      >
                        <option value="shared">Shared data</option>
                        <option value="confidential">
                          Shared and confidential data
                        </option>
                      </select>
                    </label>
                  )}
                <label className="composer-scope">
                  Model
                  <select
                    value={modelProvider}
                    onChange={(event) => setModelProvider(event.target.value)}
                  >
                    <option value="">
                      Default (
                      {providers.find((p) => p.is_default)?.label ?? "backend"})
                    </option>
                    {providers.map((item) => (
                      <option
                        key={item.provider}
                        value={item.provider}
                        disabled={!item.configured}
                      >
                        {item.label}
                        {item.configured ? "" : " (not configured)"}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <textarea
                ref={composerRef}
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    if (!busy && question.trim()) void sendQuestion(question);
                  }
                }}
                rows={2}
                placeholder="Ask a question about your sources…"
              />
              <div>
                <small>Enter to send · Shift+Enter for newline</small>
                <button className="primary" disabled={busy || !question.trim()}>
                  {busy ? "Searching…" : "Send ↑"}
                </button>
              </div>
              <p className="composer-disclaimer">
                Answers are grounded in your authorized sources. Citations are
                shown for verification.
              </p>
            </form>
          </div>
        </Panel>
      </div>
    </>
  );
}

function Configuration({
  collection,
  token,
  canPublish,
}: {
  collection: string;
  token: string;
  canPublish: boolean;
}) {
  return (
    <ConfigurationPage
      collection={collection}
      token={token}
      canPublish={canPublish}
    />
  );
}

type EvaluationRun = {
  run_id: string;
  created_at?: string;
  dataset_hash?: string;
  config_version?: string;
  corpus_version?: string;
  index_version?: string;
  judge_model?: string;
  summary: Record<string, unknown>;
  item_count?: number;
};

type MetricComparison = {
  paired_items: number;
  mean_delta: number | null;
  ci90: [number, number] | null;
  latency_median_pct_change: number | null;
  uncertain: boolean;
};

type EvaluationComparison = {
  baseline: EvaluationRun;
  candidate: EvaluationRun;
  metrics: Record<string, MetricComparison>;
};

function evaluationMetricValue(
  name: string,
  run: EvaluationRun | null,
): string {
  if (!run) return "—";
  const summary = run.summary;
  if (name === "Correctness") {
    return typeof summary.correctness === "number"
      ? summary.correctness.toFixed(3)
      : "—";
  }
  if (name === "Document / page recall") {
    const docs = summary.doc_recall;
    const pages = summary.page_recall;
    return typeof docs === "number" && typeof pages === "number"
      ? `${docs.toFixed(2)} / ${pages.toFixed(2)}`
      : "—";
  }
  if (name === "Citation presence") {
    return typeof summary.has_citation === "number"
      ? `${summary.has_citation}/${run.item_count ?? "?"}`
      : "—";
  }
  if (name === "Latency") {
    return typeof summary.latency_median_seconds === "number"
      ? `${summary.latency_median_seconds.toFixed(2)} s`
      : "—";
  }
  return "—";
}

function Evaluations({
  collection,
  token,
}: {
  collection: string;
  token: string;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [rows, setRows] = useState<Record<string, unknown>[]>([]);
  const [issues, setIssues] = useState<string[]>([]);
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [runBusy, setRunBusy] = useState(false);
  const [runMessage, setRunMessage] = useState("");
  const [historyError, setHistoryError] = useState("");
  const [runs, setRuns] = useState<EvaluationRun[]>([]);
  const [latestRun, setLatestRun] = useState<EvaluationRun | null>(null);
  const [selectedRunIds, setSelectedRunIds] = useState<string[]>([]);
  const [comparison, setComparison] = useState<EvaluationComparison | null>(
    null,
  );
  const [compareBusy, setCompareBusy] = useState(false);
  const [compareMessage, setCompareMessage] = useState("");
  const loadHistory = useCallback(async () => {
    if (!collection.trim()) return;
    try {
      const response = await fetch(
        `${API}/evaluation/runs?collection_id=${encodeURIComponent(collection.trim())}`,
        { headers: token ? { Authorization: token } : {} },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok)
        throw new Error(
          data.detail ?? `History request failed (${response.status})`,
        );
      const history = Array.isArray(data.runs)
        ? data.runs.map((item: EvaluationRun) => ({
            ...item,
            item_count: Number(item.summary?.items ?? 0),
          }))
        : [];
      setRuns(history);
      setLatestRun(history.at(-1) ?? null);
      setHistoryError("");
    } catch (error) {
      setHistoryError(
        error instanceof Error
          ? error.message
          : "Evaluation history is unavailable.",
      );
      setRuns([]);
    }
  }, [collection, token]);

  async function compareSelectedRuns() {
    if (selectedRunIds.length !== 2 || !collection.trim()) return;
    setCompareBusy(true);
    setCompareMessage("");
    setComparison(null);
    try {
      const response = await fetch(
        `${API}/evaluation/compare?collection_id=${encodeURIComponent(collection.trim())}`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(token ? { Authorization: token } : {}),
          },
          body: JSON.stringify({
            baseline_run_id: selectedRunIds[0],
            candidate_run_id: selectedRunIds[1],
          }),
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok)
        throw new Error(
          data.detail ?? `Comparison failed (${response.status})`,
        );
      setComparison(data as EvaluationComparison);
    } catch (error) {
      setCompareMessage(
        error instanceof Error
          ? error.message
          : "The selected runs could not be compared.",
      );
    } finally {
      setCompareBusy(false);
    }
  }
  useEffect(() => {
    if (!collection.trim()) return;
    let active = true;
    fetch(
      `${API}/evaluation/runs?collection_id=${encodeURIComponent(collection.trim())}`,
      { headers: token ? { Authorization: token } : {} },
    )
      .then(async (response) => {
        const data = await response.json().catch(() => ({}));
        if (!response.ok)
          throw new Error(
            data.detail ?? `History request failed (${response.status})`,
          );
        return Array.isArray(data.runs)
          ? data.runs.map((item: EvaluationRun) => ({
              ...item,
              item_count: Number(item.summary?.items ?? 0),
            }))
          : [];
      })
      .then((history: EvaluationRun[]) => {
        if (!active) return;
        setRuns(history);
        setLatestRun(history.at(-1) ?? null);
        setHistoryError("");
      })
      .catch((error: unknown) => {
        if (!active) return;
        setHistoryError(
          error instanceof Error
            ? error.message
            : "Evaluation history is unavailable.",
        );
        setRuns([]);
      });
    return () => {
      active = false;
    };
  }, [collection, token]);

  async function runEvaluation() {
    if (!file || !collection.trim() || !checked || issues.length) return;
    setRunBusy(true);
    setRunMessage("");
    try {
      const form = new FormData();
      form.append("collection_id", collection.trim());
      form.append("file", file);
      const response = await fetch(`${API}/evaluation/runs`, {
        method: "POST",
        headers: token ? { Authorization: token } : {},
        body: form,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok)
        throw new Error(
          data.detail ?? `Evaluation request failed (${response.status})`,
        );
      const completed: EvaluationRun = {
        run_id: String(data.run_id),
        item_count: Number(data.item_count ?? rows.length),
        summary:
          data.summary && typeof data.summary === "object" ? data.summary : {},
      };
      setLatestRun(completed);
      setRunMessage(`Run completed · ${completed.item_count} items.`);
      await loadHistory();
    } catch (error) {
      setRunMessage(
        error instanceof Error ? error.message : "Evaluation run failed.",
      );
    } finally {
      setRunBusy(false);
    }
  }
  async function validate() {
    if (!file) return;
    setBusy(true);
    setIssues([]);
    setChecked(false);
    try {
      let records: Record<string, unknown>[];
      if (file.name.toLowerCase().endsWith(".jsonl")) {
        const lines = (await file.text())
          .split("\n")
          .map((line) => (line.endsWith("\r") ? line.slice(0, -1) : line));
        records = lines.flatMap((line, index) => {
          if (!line.trim()) return [];
          try {
            const value: unknown = JSON.parse(line);
            if (!value || typeof value !== "object" || Array.isArray(value))
              throw new Error("Each line must be a JSON object.");
            return [value as Record<string, unknown>];
          } catch (error) {
            throw new Error(
              `Line ${index + 1}: ${error instanceof Error ? error.message : "Invalid JSON."}`,
            );
          }
        });
      } else {
        const XLSX = await import("xlsx");
        const workbook = XLSX.read(await file.arrayBuffer(), { type: "array" });
        const sheet = workbook.Sheets[workbook.SheetNames[0]];
        if (!sheet) throw new Error("Workbook has no active sheet.");
        const [header, ...values] = XLSX.utils.sheet_to_json<unknown[]>(sheet, {
          header: 1,
          defval: "",
          raw: false,
        });
        if (!Array.isArray(header))
          throw new Error("Dataset needs a header row.");
        const names = header.map((value) => String(value).trim());
        if (names.some((name) => !name))
          throw new Error("Dataset column names cannot be blank.");
        if (new Set(names).size !== names.length)
          throw new Error("Dataset column names must be unique.");
        if (!names.includes("id") || !names.includes("question"))
          throw new Error("Dataset needs id and question columns.");
        records = values
          .filter((row) => row.some((cell) => String(cell).trim()))
          .map((row) =>
            Object.fromEntries(names.map((name, index) => [name, row[index]])),
          );
      }
      const problems: string[] = [];
      const seen = new Set<string>();
      if (!records.length)
        problems.push("Dataset must contain at least one item.");
      records.forEach((row, index) => {
        const line = index + 1;
        const id = String(row.id ?? "").trim();
        if (!id) problems.push(`Row ${line}: id is required.`);
        else if (seen.has(id))
          problems.push(`Row ${line}: duplicate id “${id}”.`);
        else seen.add(id);
        if (!String(row.question ?? "").trim())
          problems.push(`Row ${line}: question is required.`);
        const presence = String(row.data_present ?? "true")
          .trim()
          .toLowerCase();
        const present = !["false", "no", "0", "n", "none"].includes(presence);
        if (
          !["false", "no", "0", "n", "none", "true", "yes", "1", "y"].includes(
            presence,
          )
        )
          problems.push(`Row ${line}: data_present must express yes or no.`);
        const points = row.answer_key_points;
        const hasPoints = Array.isArray(points)
          ? points.some(
              (point) => typeof point === "string" && point.trim().length > 0,
            )
          : typeof points === "string" && points.trim().length > 0;
        if (
          points !== undefined &&
          !(
            typeof points === "string" ||
            (Array.isArray(points) &&
              points.every((point) => typeof point === "string"))
          )
        )
          problems.push(
            `Row ${line}: answer_key_points must be text or a list of text.`,
          );
        if (present && !hasPoints)
          problems.push(
            `Row ${line}: answerable items need answer_key_points.`,
          );
      });
      setRows(records);
      setIssues(problems);
      setChecked(true);
    } catch (error) {
      setRows([]);
      setIssues([
        error instanceof Error ? error.message : "Unable to read this dataset.",
      ]);
      setChecked(true);
    } finally {
      setBusy(false);
    }
  }
  function downloadReport() {
    const report = new Blob(
      [
        JSON.stringify(
          { file: file?.name, item_count: rows.length, issues },
          null,
          2,
        ),
      ],
      { type: "application/json" },
    );
    const url = URL.createObjectURL(report);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "dataset-validation.json";
    anchor.click();
    URL.revokeObjectURL(url);
  }
  return (
    <>
      <Heading
        eyebrow="QUALITY · BENCHMARKS"
        title="Evaluations"
        text="Validate a golden dataset, run it against the authorized retrieval configuration and inspect persisted results."
      />
      <Banner
        status="COLLECTION SCOPED"
        title="Evaluation history"
        text="Runs use the authorized collection scope and published retrieval configuration."
      />
      <div className="evaluation-grid">
        <Panel>
          <div className="panel-title">
            <div>
              <h2>Golden dataset</h2>
              <p>JSONL or XLSX · expected answers and evidence</p>
            </div>
          </div>

          <label className="upload-box">
            <input
              type="file"
              accept=".jsonl,.xlsx,.xlsm"
              onChange={(event) => {
                setFile(event.target.files?.[0] ?? null);
                setChecked(false);
              }}
            />
            <span className="upload-icon">↥</span>
            <b>{file?.name ?? "Choose evaluation dataset"}</b>
            <small>
              Required: id and question · answerable items also need key points
            </small>
          </label>
          <button
            className="primary stretch"
            disabled={!file || busy}
            onClick={() => void validate()}
          >
            {busy ? "Validating…" : "Validate dataset locally"}
          </button>
          <button
            className="secondary stretch evaluation-run-button"
            disabled={!file || !checked || issues.length > 0 || runBusy}
            onClick={() => void runEvaluation()}
          >
            {runBusy ? "Running retrieval and judge…" : "Run evaluation"}
          </button>
          {runMessage && (
            <div
              className={
                runMessage.startsWith("Run completed")
                  ? "success-message"
                  : "error-message"
              }
              role="status"
            >
              {runMessage}
            </div>
          )}
          {checked && (
            <div
              className={issues.length ? "error-message" : "success-message"}
              role="status"
            >
              {issues.length
                ? `${issues.length} validation issue${issues.length === 1 ? "" : "s"} found.`
                : `${rows.length} valid dataset item${rows.length === 1 ? "" : "s"}.`}
              {issues.length > 0 && (
                <ul>
                  {issues.slice(0, 6).map((issue) => (
                    <li key={issue}>{issue}</li>
                  ))}
                </ul>
              )}
              {issues.length > 6 && <p>And {issues.length - 6} more issues.</p>}
              <button className="text-button" onClick={downloadReport}>
                Download validation report
              </button>
            </div>
          )}
        </Panel>
        <Panel>
          <div className="panel-title">
            <div>
              <h2>Quality metrics</h2>
              <p>
                {latestRun
                  ? `Latest run ${latestRun.run_id}`
                  : "Metrics appear after an evaluation run"}
              </p>
            </div>
          </div>
          {[
            ["Correctness", "Key-point coverage and must-not penalty"],
            [
              "Document / page recall",
              "Expected evidence in retrieved results",
            ],
            ["Citation presence", "Evidence IDs returned in answer"],
            ["Latency", "Per-question request duration"],
          ].map(([name, text]) => (
            <div className="metric-row" key={name}>
              <div>
                <b>{name}</b>
                <small>{text}</small>
              </div>
              <strong>{evaluationMetricValue(name, latestRun)}</strong>
            </div>
          ))}
        </Panel>
      </div>
      {checked && rows.length > 0 && (
        <Panel className="runs-panel">
          <div className="panel-title">
            <div>
              <h2>Dataset preview</h2>
              <p>
                Showing the first {Math.min(rows.length, 8)} of {rows.length}{" "}
                items
              </p>
            </div>
          </div>
          <div className="dataset-preview">
            {rows.slice(0, 8).map((row, index) => (
              <div key={String(row.id ?? index)}>
                <b>{String(row.id || `Row ${index + 1}`)}</b>
                <span>{String(row.question ?? "")}</span>
                <small>
                  {row.data_present === false
                    ? "Unanswerable"
                    : Array.isArray(row.answer_key_points)
                      ? `${row.answer_key_points.length} key points`
                      : String(row.answer_key_points ?? "")
                          .split("\n")
                          .filter(Boolean).length + " key points"}
                </small>
              </div>
            ))}
          </div>
        </Panel>
      )}
      <Panel className="runs-panel">
        <div className="panel-title">
          <div>
            <h2>Run history</h2>
            <p>
              Select two runs with matching dataset, configuration, judge,
              corpus and index.
            </p>
          </div>
          <button
            className="secondary"
            disabled={selectedRunIds.length !== 2 || compareBusy}
            onClick={() => void compareSelectedRuns()}
          >
            {compareBusy ? "Comparing…" : "Compare selected runs"}
          </button>
          <button className="text-button" onClick={() => void loadHistory()}>
            Refresh history
          </button>
        </div>
        {runs.length ? (
          <div className="evaluation-run-list">
            {[...runs].reverse().map((run) => (
              <div className="evaluation-run-row" key={run.run_id}>
                <label className="run-select">
                  <input
                    type="checkbox"
                    aria-label={`Select evaluation run ${run.run_id} for comparison`}
                    checked={selectedRunIds.includes(run.run_id)}
                    onChange={(event) => {
                      setComparison(null);
                      setCompareMessage("");
                      setSelectedRunIds((current) => {
                        if (!event.target.checked)
                          return current.filter((id) => id !== run.run_id);
                        return current.length < 2
                          ? [...current, run.run_id]
                          : [current[1], run.run_id];
                      });
                    }}
                  />
                  <span />
                </label>
                <div>
                  <b>{run.run_id}</b>
                  <small>
                    {run.item_count ?? 0} items · config {run.config_version} ·
                    dataset {run.dataset_hash?.slice(0, 12)} · judge{" "}
                    {run.judge_model ?? "unknown"}
                  </small>
                </div>
                <strong>
                  {typeof run.summary.correctness === "number"
                    ? run.summary.correctness.toFixed(3)
                    : "—"}
                </strong>
              </div>
            ))}
          </div>
        ) : historyError ? (
          <div className="empty">
            <span>◌</span>
            <b>Run history unavailable</b>
            <p>{historyError}</p>
          </div>
        ) : (
          <div className="empty">
            <span>◫</span>
            <b>No evaluation runs yet</b>
            <p>Validate a dataset and run it against this collection.</p>
          </div>
        )}
        {compareMessage && (
          <div className="error-message" role="alert">
            {compareMessage}
          </div>
        )}
        {comparison && (
          <div className="comparison-result" aria-live="polite">
            <div className="panel-title">
              <div>
                <h3>Paired comparison</h3>
                <p>
                  {comparison.baseline.run_id} → {comparison.candidate.run_id}
                </p>
              </div>
            </div>
            {[
              ["Correctness", "correctness"],
              ["Document recall", "doc_recall"],
              ["Page recall", "page_recall"],
              ["Citation presence", "has_citation"],
            ].map(([label, key]) => {
              const metric = comparison.metrics[key];
              return (
                <div className="metric-row" key={key}>
                  <div>
                    <b>{label}</b>
                    <small>{metric?.paired_items ?? 0} paired items</small>
                  </div>
                  <strong>
                    {typeof metric?.mean_delta === "number"
                      ? `${metric.mean_delta >= 0 ? "+" : ""}${metric.mean_delta.toFixed(3)}`
                      : "—"}
                  </strong>
                </div>
              );
            })}
            <div className="metric-row">
              <div>
                <b>Median latency change</b>
                <small>Candidate relative to baseline</small>
              </div>
              <strong>
                {typeof comparison.metrics.latency_seconds
                  ?.latency_median_pct_change === "number"
                  ? `${comparison.metrics.latency_seconds.latency_median_pct_change >= 0 ? "+" : ""}${comparison.metrics.latency_seconds.latency_median_pct_change.toFixed(1)}%`
                  : "—"}
              </strong>
            </div>
            {comparison.metrics.correctness?.ci90 && (
              <small className="comparison-interval">
                Correctness 90% paired interval:{" "}
                {comparison.metrics.correctness.ci90[0].toFixed(3)} to{" "}
                {comparison.metrics.correctness.ci90[1].toFixed(3)}
                {comparison.metrics.correctness.uncertain
                  ? " · interval includes zero"
                  : ""}
              </small>
            )}
          </div>
        )}
      </Panel>
    </>
  );
}

function Access({ token }: { token: string }) {
  type AccessUser = {
    user_id: string;
    role: Role;
    roles: Role[];
    data_scopes: Array<"shared" | "confidential">;
  };
  const [users, setUsers] = useState<AccessUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [schemaStatus, setSchemaStatus] = useState<{
    metadata_schema?: { configured: boolean; fields: string[] };
    graph_schema?: { configured: boolean; data_scope: string | null };
    guidance?: string | null;
  } | null>(null);
  const [newUserId, setNewUserId] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRoles, setNewRoles] = useState<Role[]>(["End User"]);
  const [newScopes, setNewScopes] = useState<Array<"shared" | "confidential">>([
    "shared",
  ]);
  const [notice, setNotice] = useState("");
  const [noticeKind, setNoticeKind] = useState<"success" | "error" | "">("");

  useEffect(() => {
    let active = true;
    fetch(`${API}/auth/users`, {
      headers: token ? { Authorization: token } : {},
    })
      .then(async (response) => {
        const data = await response.json().catch(() => ({}));
        if (!response.ok)
          throw new Error(
            data.detail ?? `Users request failed (${response.status})`,
          );
        return Array.isArray(data.users) ? data.users : [];
      })
      .then((result: Array<Record<string, unknown>>) => {
        if (!active) return;
        const normalized: AccessUser[] = result
          .filter((item) => typeof item.user_id === "string")
          .map((item) => {
            const fallbackRole: Role =
              item.role === "Admin" ||
              item.role === "Platform Manager" ||
              item.role === "End User"
                ? item.role
                : "End User";
            const roles = normalizeRoles(item.roles, fallbackRole);
            const scopes: Array<"shared" | "confidential"> = Array.isArray(
              item.data_scopes,
            )
              ? item.data_scopes.filter(
                  (scope): scope is "shared" | "confidential" =>
                    scope === "shared" || scope === "confidential",
                )
              : ["shared"];
            return {
              user_id: item.user_id as string,
              role: roles[0],
              roles,
              data_scopes: scopes.length ? scopes : ["shared"],
            };
          });
        setUsers(normalized);
        setError("");
      })
      .catch((cause: unknown) => {
        if (!active) return;
        setError(
          cause instanceof Error
            ? cause.message
            : "Member list is unavailable.",
        );
        setUsers([]);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    fetch(`${API}/admin/schema-status`, {
      headers: token ? { Authorization: token } : {},
    })
      .then((response) => (response.ok ? response.json() : null))
      .then((value) => {
        if (active && value) setSchemaStatus(value);
      })
      .catch(() => {
        if (active) setSchemaStatus(null);
      });
    return () => {
      active = false;
    };
  }, [token, refresh]);

  function toggleUserRole(userId: string, target: Role) {
    setUsers((current) =>
      current.map((item) => {
        if (item.user_id !== userId) return item;
        const has = item.roles.includes(target);
        if (has && item.roles.length === 1) return item;
        const nextRoles = has
          ? item.roles.filter((role) => role !== target)
          : ALL_ROLES.filter((role) => [...item.roles, target].includes(role));
        return { ...item, roles: nextRoles, role: nextRoles[0] };
      }),
    );
  }

  function toggleUserScope(userId: string, scope: "shared" | "confidential") {
    setUsers((current) =>
      current.map((item) => {
        if (item.user_id !== userId) return item;
        const has = item.data_scopes.includes(scope);
        if (has && item.data_scopes.length === 1) return item;
        const nextScopes = has
          ? item.data_scopes.filter((value) => value !== scope)
          : [...new Set([...item.data_scopes, scope])];
        return { ...item, data_scopes: nextScopes };
      }),
    );
  }

  function toggleNewRole(target: Role) {
    setNewRoles((current) => {
      const has = current.includes(target);
      if (has && current.length === 1) return current;
      return has
        ? current.filter((role) => role !== target)
        : ALL_ROLES.filter((role) => [...current, target].includes(role));
    });
  }

  function toggleNewScope(scope: "shared" | "confidential") {
    setNewScopes((current) => {
      const has = current.includes(scope);
      if (has && current.length === 1) return current;
      return has
        ? current.filter((value) => value !== scope)
        : [...new Set([...current, scope])];
    });
  }

  function userInitials(userId: string) {
    const clean = userId.trim();
    if (!clean) return "U";
    const parts = clean.split(/[\s._-]+/).filter(Boolean);
    if (parts.length >= 2) {
      return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
    }
    return clean.slice(0, 2).toUpperCase();
  }

  async function saveUser(user: AccessUser) {
    setNotice("");
    setNoticeKind("");
    setSavingId(user.user_id);
    try {
      const response = await fetch(
        `${API}/auth/users/${encodeURIComponent(user.user_id)}`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json", Authorization: token },
          body: JSON.stringify({
            role: user.roles[0],
            roles: user.roles,
            data_scopes: user.data_scopes,
          }),
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok)
        throw new Error(data.detail ?? `Update failed (${response.status})`);
      setNotice(
        `Updated access for ${user.user_id} (${user.roles.join(", ")}).`,
      );
      setNoticeKind("success");
      setRefresh((value) => value + 1);
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : "User update failed.");
      setNoticeKind("error");
    } finally {
      setSavingId(null);
    }
  }

  async function createUser(event: FormEvent) {
    event.preventDefault();
    setNotice("");
    setNoticeKind("");
    setCreating(true);
    try {
      const response = await fetch(`${API}/auth/users`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: token },
        body: JSON.stringify({
          user_id: newUserId.trim(),
          password: newPassword,
          role: newRoles[0],
          roles: newRoles,
          data_scopes: newScopes,
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok)
        throw new Error(data.detail ?? `Create failed (${response.status})`);
      setNotice(
        `Created ${newUserId.trim()} with ${newRoles.join(", ")}. Share the password securely with that user.`,
      );
      setNoticeKind("success");
      setNewUserId("");
      setNewPassword("");
      setNewRoles(["End User"]);
      setNewScopes(["shared"]);
      setRefresh((value) => value + 1);
    } catch (cause) {
      setNotice(
        cause instanceof Error ? cause.message : "User creation failed.",
      );
      setNoticeKind("error");
    } finally {
      setCreating(false);
    }
  }

  const roles: { name: Role; initials: string; details: string }[] = [
    {
      name: "Platform Manager",
      initials: "PM",
      details:
        "Publishes retrieval prompts, tools, filters and domain knowledge.",
    },
    {
      name: "Admin",
      initials: "AD",
      details:
        "Uploads data, reviews ingestion, evaluates quality and manages users.",
    },
    {
      name: "End User",
      initials: "EU",
      details: "Asks questions and sees permitted answers and sources.",
    },
  ];
  return (
    <>
      <Heading
        eyebrow="WORKSPACE · IDENTITY"
        title="Access and roles"
        text="Backend-configured users and role responsibilities."
      />
      <Banner
        status="ROLE ENFORCED"
        title="Backend roles are enforced"
        text="Each user can hold one or more roles along with shared or confidential data access, stored in PostgreSQL and checked by the API."
      />
      <Panel>
        <div className="panel-title">
          <div>
            <h2>Schema status</h2>
            <p>Published metadata schema and ingested graph schema</p>
          </div>
        </div>
        {schemaStatus ? (
          <>
            <div className="responsibility">
              <span>
                {schemaStatus.metadata_schema?.configured ? "✓" : "!"}
              </span>
              <b>Metadata schema</b>
              <small>
                {schemaStatus.metadata_schema?.configured
                  ? schemaStatus.metadata_schema.fields.join(", ") ||
                    "Configured"
                  : "Not configured"}
              </small>
            </div>
            <div className="responsibility">
              <span>{schemaStatus.graph_schema?.configured ? "✓" : "!"}</span>
              <b>Graph schema</b>
              <small>
                {schemaStatus.graph_schema?.configured
                  ? "Configured on a published ingestion"
                  : "Not configured"}
              </small>
            </div>
            {schemaStatus.guidance && (
              <p role="status">{schemaStatus.guidance}</p>
            )}
          </>
        ) : (
          <p>Schema status is currently unavailable.</p>
        )}
      </Panel>
      <div className="role-cards">
        {roles.map((item) => (
          <Panel key={item.name}>
            <span className="role-initials">{item.initials}</span>
            <div className="eyebrow">ROLE</div>
            <h2>{item.name}</h2>
            <p>{item.details}</p>
          </Panel>
        ))}
      </div>
      <Panel>
        <div className="panel-title">
          <div>
            <h2>Role responsibilities</h2>
            <p>Capabilities enforced by the backend</p>
          </div>
        </div>
        {[
          [
            "Publish retrieval prompts, tools and domain configuration",
            "Platform Manager",
          ],
          ["Test answer quality and test questions", "Admin"],
          ["Upload confidential data", "Admin"],
          ["Manage user access", "Admin"],
          ["Ask questions and view permitted sources", "End User"],
        ].map(([action, owner]) => (
          <div className="responsibility" key={action}>
            <span>✓</span>
            <b>{action}</b>
            <small>{owner}</small>
          </div>
        ))}
      </Panel>
      <Panel className="access-users-panel">
        <div className="panel-title">
          <div>
            <h2>Configured users</h2>
            <p>
              Assign one or more roles and grant shared or confidential data
              access per account.
            </p>
          </div>
          <span className="subtle-tag">
            {users.length} {users.length === 1 ? "USER" : "USERS"}
          </span>
        </div>
        {notice && (
          <div
            className={`access-notice ${noticeKind || "info"}`}
            role="status"
          >
            {notice}
          </div>
        )}
        {loading ? (
          <div className="empty">
            <span>◌</span>
            <b>Loading users…</b>
          </div>
        ) : error ? (
          <div className="empty">
            <span>◌</span>
            <b>Member list unavailable</b>
            <p>{error}</p>
          </div>
        ) : users.length ? (
          <div className="access-user-list">
            {users.map((user) => (
              <div className="access-user-card" key={user.user_id}>
                <div className="access-user-head">
                  <div className="access-user-identity">
                    <span className="access-user-avatar">
                      {userInitials(user.user_id)}
                    </span>
                    <div>
                      <b className="access-user-name">{user.user_id}</b>
                      <div className="access-user-chips">
                        {user.roles.map((role) => (
                          <span
                            key={role}
                            className={`access-role-chip ${
                              role === "Admin"
                                ? "admin"
                                : role === "Platform Manager"
                                  ? "pm"
                                  : "eu"
                            }`}
                          >
                            {role}
                          </span>
                        ))}
                        <span className="access-scope-summary">
                          {user.data_scopes
                            .map((s) =>
                              s === "confidential" ? "Confidential" : "Shared",
                            )
                            .join(" + ")}
                        </span>
                      </div>
                    </div>
                  </div>
                  <button
                    className="secondary access-save-btn"
                    type="button"
                    disabled={savingId === user.user_id}
                    onClick={() => void saveUser(user)}
                  >
                    {savingId === user.user_id ? "Saving…" : "Save access"}
                  </button>
                </div>
                <div className="access-user-controls">
                  <div className="access-control-group">
                    <span className="access-control-label">Roles</span>
                    <div className="access-pill-group">
                      {ALL_ROLES.map((role) => {
                        const active = user.roles.includes(role);
                        return (
                          <button
                            key={role}
                            type="button"
                            className={`access-pill ${active ? "active" : ""}`}
                            aria-pressed={active}
                            onClick={() => toggleUserRole(user.user_id, role)}
                          >
                            <span className="access-pill-check">
                              {active ? "✓" : "+"}
                            </span>
                            {role}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                  <div className="access-control-group">
                    <span className="access-control-label">Data scope</span>
                    <div className="access-pill-group">
                      {(["shared", "confidential"] as const).map((scope) => {
                        const active = user.data_scopes.includes(scope);
                        return (
                          <button
                            key={scope}
                            type="button"
                            className={`access-pill scope ${active ? "active" : ""}`}
                            aria-pressed={active}
                            onClick={() => toggleUserScope(user.user_id, scope)}
                          >
                            <span className="access-pill-check">
                              {active ? "✓" : "+"}
                            </span>
                            {scope === "shared" ? "Shared" : "Confidential"}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="empty">
            <span>♙</span>
            <b>No users configured</b>
          </div>
        )}
        <form
          onSubmit={(event) => void createUser(event)}
          className="access-create-card"
        >
          <div className="access-create-head">
            <h3>Add a user</h3>
            <p>
              Create a new local account and choose any combination of roles and
              data scopes.
            </p>
          </div>
          <div className="access-form-grid">
            <label className="access-field">
              <span>User ID</span>
              <input
                value={newUserId}
                onChange={(event) => setNewUserId(event.target.value)}
                required
                placeholder="e.g. ananya.sharma"
              />
            </label>
            <label className="access-field">
              <span>Temporary password</span>
              <input
                type="password"
                minLength={12}
                value={newPassword}
                onChange={(event) => setNewPassword(event.target.value)}
                required
                placeholder="Minimum 12 characters"
              />
            </label>
          </div>
          <div className="access-user-controls">
            <div className="access-control-group">
              <span className="access-control-label">Roles</span>
              <div className="access-pill-group">
                {ALL_ROLES.map((role) => {
                  const active = newRoles.includes(role);
                  return (
                    <button
                      key={role}
                      type="button"
                      className={`access-pill ${active ? "active" : ""}`}
                      aria-pressed={active}
                      onClick={() => toggleNewRole(role)}
                    >
                      <span className="access-pill-check">
                        {active ? "✓" : "+"}
                      </span>
                      {role}
                    </button>
                  );
                })}
              </div>
            </div>
            <div className="access-control-group">
              <span className="access-control-label">Data scope</span>
              <div className="access-pill-group">
                {(["shared", "confidential"] as const).map((scope) => {
                  const active = newScopes.includes(scope);
                  return (
                    <button
                      key={scope}
                      type="button"
                      className={`access-pill scope ${active ? "active" : ""}`}
                      aria-pressed={active}
                      onClick={() => toggleNewScope(scope)}
                    >
                      <span className="access-pill-check">
                        {active ? "✓" : "+"}
                      </span>
                      {scope === "shared" ? "Shared" : "Confidential"}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
          <div className="access-create-actions">
            <button
              className="primary"
              type="submit"
              disabled={
                creating ||
                !newUserId.trim() ||
                newPassword.length < 12 ||
                !newRoles.length ||
                !newScopes.length
              }
            >
              {creating ? "Creating…" : "Create user"}
            </button>
          </div>
        </form>
      </Panel>
    </>
  );
}

export default App;
