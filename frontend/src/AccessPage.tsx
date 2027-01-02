import { useEffect, useState, type FormEvent } from "react";
import { type Role, ALL_ROLES, API, normalizeRoles } from "./workspaceShared";
import { Heading, Panel, Banner } from "./workspaceComponents";
export default function Access({ token }: { token: string }) {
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
