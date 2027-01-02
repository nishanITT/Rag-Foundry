import { useCallback, useEffect, useState, type DragEvent, type FormEvent } from "react";
import { type TrackedIngestionJob, API, useProviders, mergeTrackedJobs } from "./workspaceShared";
import { Heading, Panel, Banner } from "./workspaceComponents";
import JobMonitor from "./JobMonitor";
export default function Ingestion({
  collection,
  token,
  canUpload,
  dataScopes,
}: {
  collection: string;
  token: string;
  canUpload: boolean;
  dataScopes: Array<"shared" | "confidential">;
}) {
  const [files, setFiles] = useState<File[]>([]);
  const [dragOver, setDragOver] = useState(false);
  const [skipOcr, setSkipOcr] = useState(true);
  const { providers, status: providerStatus } = useProviders(token);
  const [modelProvider, setModelProvider] = useState<string>("");
  const [metadata, setMetadata] = useState("");
  const [graph, setGraph] = useState("");
  const [dataScope, setDataScope] = useState<"shared" | "confidential">(
    dataScopes.includes("shared") ? "shared" : "confidential",
  );
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [messageKind, setMessageKind] = useState<"success" | "error" | "">("");
  const [jobs, setJobs] = useState<TrackedIngestionJob[]>([]);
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
                {dataScopes.map((scope) => (
                  <label key={scope}>
                    <input
                      type="radio"
                      name="ingestion-scope"
                      checked={dataScope === scope}
                      onChange={() => setDataScope(scope)}
                    />{" "}
                    {scope === "shared" ? "Shared" : "Confidential"}
                  </label>
                ))}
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
                  {providerStatus !== "ready" && (
                    <option disabled>
                      {providerStatus === "loading" ? "Loading providers…" : "Provider list unavailable"}
                    </option>
                  )}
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
