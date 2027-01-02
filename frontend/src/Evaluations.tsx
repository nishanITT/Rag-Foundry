import { useCallback, useEffect, useState } from "react";
import { API } from "./workspaceShared";
import { Heading, Panel, Banner } from "./workspaceComponents";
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

export default function Evaluations({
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
