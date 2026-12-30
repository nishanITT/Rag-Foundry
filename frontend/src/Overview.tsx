import type { Job } from "./JobMonitor";
import { useState, useEffect } from "react";
import { type Page, type Role, API, roleShort } from "./workspaceShared";
import { Heading, Panel } from "./workspaceComponents";
export default function Overview({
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
              ? (isAdmin ? "Open ingestion to track jobs" : "Published documents")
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
            {isAdmin && (
              <button
                className="link-button"
                onClick={() => onNavigate("Ingestion")}
              >
                View ingestion →
              </button>
            )}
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
