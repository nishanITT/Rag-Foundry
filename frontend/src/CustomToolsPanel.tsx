import { useCallback, useEffect, useState, type FormEvent } from "react";

type CustomToolKind = "sql" | "http" | "mcp" | "web_search";

type CustomToolRecord = {
  tool_id: string;
  collection_id: string;
  name: string;
  kind: CustomToolKind;
  description: string;
  config: Record<string, unknown>;
  enabled: boolean;
};

const configuredApiBase = import.meta.env.VITE_API_BASE_URL ?? "";
const API = configuredApiBase.endsWith("/")
  ? configuredApiBase.slice(0, -1)
  : configuredApiBase;

const KIND_LABELS: Record<CustomToolKind, string> = {
  sql: "SQL Query",
  http: "HTTP API",
  mcp: "MCP Server",
  web_search: "Web Search",
};

export default function CustomToolsPanel({
  collection,
  token,
  canEdit,
}: {
  collection: string;
  token: string;
  canEdit: boolean;
}) {
  const [tools, setTools] = useState<CustomToolRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState("");
  const [noticeKind, setNoticeKind] = useState<"success" | "error" | "">("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [testOutput, setTestOutput] = useState<Record<string, string>>({});

  // Create form state
  const [name, setName] = useState("");
  const [kind, setKind] = useState<CustomToolKind>("sql");
  const [description, setDescription] = useState("");
  const [sql, setSql] = useState("SELECT state, sdg_index_score FROM ");
  const [sqlMaxRows, setSqlMaxRows] = useState("25");
  const [sqlParams, setSqlParams] = useState("");
  const [url, setUrl] = useState("");
  const [method, setMethod] = useState<"GET" | "POST">("GET");
  const [mcpEndpoint, setMcpEndpoint] = useState("");
  const [mcpToolName, setMcpToolName] = useState("");
  const [webMaxResults, setWebMaxResults] = useState("5");
  const [creating, setCreating] = useState(false);

  const loadTools = useCallback(async () => {
    if (!collection.trim()) return;
    setLoading(true);
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/custom-tools`,
        { headers: token ? { Authorization: token } : {} },
      );
      if (!response.ok) return;
      const data = await response.json().catch(() => ({}));
      setTools(Array.isArray(data.tools) ? data.tools : []);
    } catch {
      // Keep current list on transient failure.
    } finally {
      setLoading(false);
    }
  }, [collection, token]);

  useEffect(() => {
    const timer = window.setTimeout(() => void loadTools(), 0);
    return () => window.clearTimeout(timer);
  }, [loadTools]);

  async function createTool(event: FormEvent) {
    event.preventDefault();
    setNotice("");
    setNoticeKind("");
    let config: Record<string, unknown>;
    if (kind === "sql") {
      config = {
        sql: sql.trim(),
        max_rows: Number(sqlMaxRows) || 25,
        parameters: sqlParams
          .split(",")
          .map((item) => item.trim())
          .filter(Boolean),
      };
    } else if (kind === "http") {
      config = { url: url.trim(), method, timeout_seconds: 10, headers: {} };
    } else if (kind === "mcp") {
      config = {
        endpoint: mcpEndpoint.trim(),
        tool_name: mcpToolName.trim() || name.trim().toLowerCase(),
        timeout_seconds: 10,
        headers: {},
      };
    } else {
      config = {
        max_results: Number(webMaxResults) || 5,
        timeout_seconds: 10,
      };
    }
    setCreating(true);
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/custom-tools`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(token ? { Authorization: token } : {}),
          },
          body: JSON.stringify({
            name: name.trim().toLowerCase(),
            kind,
            description: description.trim(),
            config,
            enabled: true,
          }),
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail ?? `Create failed (${response.status})`);
      }
      setNotice(`Added custom tool "${data.name}".`);
      setNoticeKind("success");
      setName("");
      setDescription("");
      setUrl("");
      setMcpEndpoint("");
      setMcpToolName("");
      await loadTools();
    } catch (error) {
      setNotice(
        error instanceof Error ? error.message : "Could not create tool.",
      );
      setNoticeKind("error");
    } finally {
      setCreating(false);
    }
  }

  async function toggleTool(tool: CustomToolRecord) {
    setBusyId(tool.tool_id);
    setNotice("");
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/custom-tools/${encodeURIComponent(tool.tool_id)}`,
        {
          method: "PATCH",
          headers: {
            "Content-Type": "application/json",
            ...(token ? { Authorization: token } : {}),
          },
          body: JSON.stringify({ enabled: !tool.enabled }),
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail ?? `Update failed (${response.status})`);
      }
      setTools((current) =>
        current.map((item) =>
          item.tool_id === tool.tool_id ? { ...item, ...data } : item,
        ),
      );
    } catch (error) {
      setNotice(
        error instanceof Error ? error.message : "Could not update tool.",
      );
      setNoticeKind("error");
    } finally {
      setBusyId(null);
    }
  }

  async function removeTool(tool: CustomToolRecord) {
    if (!window.confirm(`Delete custom tool "${tool.name}"?`)) return;
    setBusyId(tool.tool_id);
    setNotice("");
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/custom-tools/${encodeURIComponent(tool.tool_id)}`,
        {
          method: "DELETE",
          headers: token ? { Authorization: token } : {},
        },
      );
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.detail ?? `Delete failed (${response.status})`);
      }
      setTools((current) =>
        current.filter((item) => item.tool_id !== tool.tool_id),
      );
      setNotice(`Deleted custom tool "${tool.name}".`);
      setNoticeKind("success");
    } catch (error) {
      setNotice(
        error instanceof Error ? error.message : "Could not delete tool.",
      );
      setNoticeKind("error");
    } finally {
      setBusyId(null);
    }
  }

  async function testTool(tool: CustomToolRecord) {
    setBusyId(tool.tool_id);
    setTestOutput((prev) => ({ ...prev, [tool.tool_id]: "Running test…" }));
    const args =
      tool.kind === "sql"
        ? {}
        : { query: tool.kind === "web_search" ? "NITI Aayog" : "ping" };
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/custom-tools/${encodeURIComponent(tool.tool_id)}/test`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(token ? { Authorization: token } : {}),
          },
          body: JSON.stringify({ arguments: args }),
        },
      );
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail ?? `Test failed (${response.status})`);
      }
      setTestOutput((prev) => ({
        ...prev,
        [tool.tool_id]: JSON.stringify(data.result, null, 2).slice(0, 600),
      }));
    } catch (error) {
      setTestOutput((prev) => ({
        ...prev,
        [tool.tool_id]:
          error instanceof Error ? error.message : "Tool test failed.",
      }));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="custom-tools-section">
      <div className="custom-tools-head">
        <div>
          <h3>Custom tools (SQL · HTTP · MCP · Web Search)</h3>
          <p>
            Extend this workspace beyond the 6 built-in tools with approved
            read-only SQL queries, external APIs, MCP servers, or web search.
          </p>
        </div>
        <span className="subtle-tag">{tools.length} CUSTOM</span>
      </div>

      {notice && (
        <div className={`access-notice ${noticeKind || "info"}`} role="status">
          {notice}
        </div>
      )}

      {loading ? (
        <p className="custom-tools-muted">Loading custom tools…</p>
      ) : tools.length > 0 ? (
        <div className="custom-tool-list">
          {tools.map((tool) => (
            <div className="custom-tool-card" key={tool.tool_id}>
              <div className="custom-tool-row">
                <div>
                  <div className="custom-tool-title">
                    <code>{tool.name}</code>
                    <span
                      className={`access-role-chip ${tool.kind === "sql" ? "admin" : tool.kind === "mcp" ? "pm" : "eu"}`}
                    >
                      {KIND_LABELS[tool.kind]}
                    </span>
                    <span className="access-scope-summary">
                      {tool.enabled ? "Enabled" : "Disabled"}
                    </span>
                  </div>
                  <p>{tool.description}</p>
                </div>
                {canEdit && (
                  <div className="custom-tool-actions">
                    <button
                      type="button"
                      className="secondary"
                      disabled={busyId === tool.tool_id}
                      onClick={() => void testTool(tool)}
                    >
                      Test
                    </button>
                    <button
                      type="button"
                      className="secondary"
                      disabled={busyId === tool.tool_id}
                      onClick={() => void toggleTool(tool)}
                    >
                      {tool.enabled ? "Disable" : "Enable"}
                    </button>
                    <button
                      type="button"
                      className="secondary danger-outline"
                      disabled={busyId === tool.tool_id}
                      onClick={() => void removeTool(tool)}
                    >
                      Delete
                    </button>
                  </div>
                )}
              </div>
              {testOutput[tool.tool_id] && (
                <pre className="custom-tool-output">
                  {testOutput[tool.tool_id]}
                </pre>
              )}
            </div>
          ))}
        </div>
      ) : (
        <p className="custom-tools-muted">
          No custom tools configured yet for this workspace.
        </p>
      )}

      {canEdit && (
        <form
          className="access-create-card"
          onSubmit={(event) => void createTool(event)}
        >
          <div className="access-create-head">
            <h3>Add a custom tool</h3>
            <p>Choose a tool type and configure its safe parameters.</p>
          </div>
          <div className="access-form-grid">
            <label className="access-field">
              <span>Tool name (snake_case)</span>
              <input
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="e.g. top_states_sql"
                required
              />
            </label>
            <label className="access-field">
              <span>Tool type</span>
              <select
                value={kind}
                onChange={(event) =>
                  setKind(event.target.value as CustomToolKind)
                }
              >
                <option value="sql">SQL Query (read-only)</option>
                <option value="http">HTTP API (GET / POST)</option>
                <option value="mcp">MCP Server Tool</option>
                <option value="web_search">Web Search</option>
              </select>
            </label>
          </div>
          <label className="access-field">
            <span>Description (shown to the AI agent)</span>
            <input
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              placeholder="Explain when the assistant should call this tool"
              required
            />
          </label>

          {kind === "sql" && (
            <>
              <label className="access-field">
                <span>Read-only SELECT query</span>
                <textarea
                  className="json-editor"
                  rows={4}
                  value={sql}
                  onChange={(event) => setSql(event.target.value)}
                  required
                />
              </label>
              <div className="access-form-grid">
                <label className="access-field">
                  <span>Max rows (1–100)</span>
                  <input
                    type="number"
                    min={1}
                    max={100}
                    value={sqlMaxRows}
                    onChange={(event) => setSqlMaxRows(event.target.value)}
                  />
                </label>
                <label className="access-field">
                  <span>Named parameters (comma-separated, optional)</span>
                  <input
                    value={sqlParams}
                    onChange={(event) => setSqlParams(event.target.value)}
                    placeholder="e.g. state_name"
                  />
                </label>
              </div>
            </>
          )}

          {kind === "http" && (
            <div className="access-form-grid">
              <label className="access-field">
                <span>Endpoint URL</span>
                <input
                  value={url}
                  onChange={(event) => setUrl(event.target.value)}
                  placeholder="https://api.example.com/search"
                  required
                />
              </label>
              <label className="access-field">
                <span>Method</span>
                <select
                  value={method}
                  onChange={(event) =>
                    setMethod(event.target.value as "GET" | "POST")
                  }
                >
                  <option value="GET">GET</option>
                  <option value="POST">POST</option>
                </select>
              </label>
            </div>
          )}

          {kind === "mcp" && (
            <div className="access-form-grid">
              <label className="access-field">
                <span>MCP endpoint URL</span>
                <input
                  value={mcpEndpoint}
                  onChange={(event) => setMcpEndpoint(event.target.value)}
                  placeholder="https://mcp.example.com/rpc"
                  required
                />
              </label>
              <label className="access-field">
                <span>Remote MCP tool name</span>
                <input
                  value={mcpToolName}
                  onChange={(event) => setMcpToolName(event.target.value)}
                  placeholder="e.g. lookup_policy"
                />
              </label>
            </div>
          )}

          {kind === "web_search" && (
            <label className="access-field">
              <span>Max results (1–10)</span>
              <input
                type="number"
                min={1}
                max={10}
                value={webMaxResults}
                onChange={(event) => setWebMaxResults(event.target.value)}
              />
            </label>
          )}

          <div className="access-create-actions">
            <button
              className="primary"
              type="submit"
              disabled={creating || !name.trim() || !description.trim()}
            >
              {creating ? "Saving…" : "Add custom tool"}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
