import { useState, type FormEvent } from "react";
import { type Session, API, normalizeRoles } from "./workspaceShared";
export default function LoginPortal({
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
