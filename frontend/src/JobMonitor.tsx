import { useCallback, useEffect, useState } from "react";
import { API } from "./workspaceShared";
import { Panel } from "./workspaceComponents";
export type Job = {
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
export default function JobMonitor({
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
