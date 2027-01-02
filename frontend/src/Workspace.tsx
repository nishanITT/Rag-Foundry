import { useCallback, useEffect, useState, type FormEvent } from "react";
import { type Page, type Session, type WorkspaceItem, API, nav, roleShort, canOpen, SESSION_STORAGE_KEY, loadStoredSession, fetchDefaultWorkspace } from "./workspaceShared";
import ConfigurationPage from "./ConfigurationPage";
import LoginPortal from "./LoginPortal";
import Overview from "./Overview";
import Ingestion from "./Ingestion";
import Retrieval from "./Retrieval";
import Evaluations from "./Evaluations";
import Access from "./AccessPage";
import "./Workspace.css";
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

  const sessionToken = session?.token;
  useEffect(() => {
    if (!sessionToken) return;
    let active = true;
    fetchDefaultWorkspace(sessionToken)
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
  }, [sessionToken]);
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
              key={collection}
              canUpload={roles.includes("Admin")}
              dataScopes={session.dataScopes ?? ["shared"]}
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

export default App;
