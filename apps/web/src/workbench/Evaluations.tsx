import { useEffect, useState } from "react";
import type { WorkbenchRun } from "../../../../packages/contracts-codegen/generated/typescript/index";
import { loadConfig, loadRuns, request } from "./client";
import { workflowOf } from "./useRunSession";
import { PageBar } from "../shell/PageBar";
interface Score {
  run_id: string;
  passed: boolean;
  sample_count: number;
  evaluator_version: string;
  tier: string;
  quadrant: string;
  checks: Record<string, boolean>;
  documents_count: number;
  findings_count: number;
  config_hash: string;
  judgments: { rubric: string; score: number | null; explanation: string }[];
}
export function Evaluations() {
  const [runs, setRuns] = useState<WorkbenchRun[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [suite, setSuite] = useState("research");
  const [judge, setJudge] = useState(false);
  const [results, setResults] = useState<Score[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [langfuse, setLangfuse] = useState("http://127.0.0.1:3000");
  useEffect(() => {
    void request<{ results: Score[] }>("/evaluations")
      .then((value) => setResults(value.results))
      .catch((cause) => setError(cause.message));
    void loadRuns()
      .then(setRuns)
      .catch((cause) => setError(cause.message));
    void loadConfig().then((value) => setLangfuse(value.langfuse_url)).catch((cause) => setError(cause.message));
  }, []);
  async function evaluate() {
    setBusy(true);
    setError("");
    try {
      const value = await request<{ results: Score[] }>("/evaluations", {
        run_ids: [...selected],
        suite,
        judge,
      });
      setResults(value.results);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const byRun = new Map(results.map((result) => [result.run_id, result]));
  const selectable = (run: WorkbenchRun) =>
    ["completed", "partial", "failed", "cancelled"].includes(run.status);
  const toggle = (run: WorkbenchRun) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(run.run_id)) next.delete(run.run_id);
      else next.add(run.run_id);
      return next;
    });
  const visible = runs.filter((run) => workflowOf(run) === suite);
  return (
    <main className="workbench-screen">
      <PageBar section="Admin" title="Evaluations">
        <a className="button" href={langfuse} target="_blank" rel="noreferrer">
          Open Langfuse ↗
        </a>
      </PageBar>
      <div className="screen-scroll">
        <div className="screen-body">
          <div className="screen-intro">
            <div>
              <h1>Evaluations</h1>
              <p>
                Deterministic checks gate behaviour. Judge scores are advisory until calibrated.
                Hidden answers stay protected.
              </p>
            </div>
            <div className="eval-controls">
              <div className="segmented-control" role="group" aria-label="Evaluation suite">
                {([["research", "Research agent"], ["brain", "Company Brain"]] as const).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={suite === id}
                    onClick={() => {
                      setSuite(id);
                      setSelected(new Set());
                    }}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <label className="switch">
                <input
                  type="checkbox"
                  role="switch"
                  checked={judge}
                  onChange={(e) => setJudge(e.target.checked)}
                />
                <span className="switch-track" aria-hidden="true" />
                Include independent rubric judge
              </label>
              <button
                className="primary"
                disabled={selected.size === 0 || busy}
                onClick={() => void evaluate()}
              >
                {busy
                  ? "Evaluating…"
                  : selected.size === 0
                    ? "Select runs to evaluate"
                    : `Evaluate ${selected.size} selected`}
              </button>
            </div>
          </div>
          {error && (
            <p className="notice error" role="alert">
              {error}
            </p>
          )}
          <div className="table-card">
            <table>
              <thead>
                <tr>
                  <th style={{ width: 36 }}>
                    <span className="visually-hidden">Select</span>
                  </th>
                  <th>Investigation</th>
                  <th>Strategy · model</th>
                  <th>Status</th>
                  <th>Last checks</th>
                  <th>Configuration</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((run) => {
                  const score = byRun.get(run.run_id);
                  const passed = score ? Object.values(score.checks).filter(Boolean).length : 0;
                  const total = score ? Object.keys(score.checks).length : 0;
                  return (
                    <tr
                      key={run.run_id}
                      className={selected.has(run.run_id) ? "selected" : ""}
                      onClick={(event) => {
                        if ((event.target as HTMLElement).closest("input") === null && selectable(run)) toggle(run);
                      }}
                    >
                      <td>
                        <input
                          aria-label={`Evaluate ${run.request.question}`}
                          type="checkbox"
                          disabled={!selectable(run)}
                          checked={selected.has(run.run_id)}
                          onChange={() => toggle(run)}
                        />
                      </td>
                      <td style={{ fontWeight: 500 }}><span className="evaluation-question" title={run.request.question}>{run.request.question}</span></td>
                      <td style={{ color: "var(--ink2)" }}>
                        {run.request.strategy === "deep" ? "Deep" : "Focused"} · {run.request.model_id}
                      </td>
                      <td>
                        <span className={`status ${run.status}`}>{run.status}</span>
                      </td>
                      <td>
                        <span className={`check-count ${score === undefined ? "none" : passed === total ? "ok" : "warn"}`}>
                          {score === undefined ? "—" : `${passed} / ${total} passed`}
                        </span>
                      </td>
                      <td>
                        <code className="hash" title={run.config_hash}>
                          {run.config_hash.slice(0, 12)}
                        </code>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {visible.length === 0 && (
              <p className="empty-state">
                Complete an investigation to compare its results here.
              </p>
            )}
          </div>
          <div className="score-grid">
            {results.map((result) => {
              const run = runs.find((item) => item.run_id === result.run_id);
              return (
                <article className="panel score-card" key={result.run_id}>
                  <div className="section-heading">
                    <div>
                      <h2>{result.passed ? "Checks passed" : "Checks need attention"}</h2>
                      {run ? <p>{run.request.question}</p> : null}
                    </div>
                    <span className={`pill ${result.passed ? "green" : "amber"}`}>
                      {result.tier} · {result.quadrant}
                    </span>
                  </div>
                  <p>
                    {result.documents_count} documents · {result.findings_count}{" "}
                    findings · {result.sample_count} checks
                  </p>
                  <ul className="check-results">
                    {Object.entries(result.checks).map(([name, passed]) => (
                      <li key={name}>
                        <span className={passed ? "pass" : "fail"}>
                          {passed ? "✓" : "×"}
                        </span>
                        {name.replaceAll("_", " ")}
                      </li>
                    ))}
                  </ul>
                  {result.judgments.map((item) => (
                    <div className="rubric" key={item.rubric}>
                      <strong>
                        {item.rubric}: {item.score ?? "Unable to grade"}
                      </strong>
                      <p>{item.explanation}</p>
                    </div>
                  ))}
                  <small>
                    {result.evaluator_version} · Passing process checks does not
                    establish answer correctness.
                  </small>
                </article>
              );
            })}
          </div>
        </div>
      </div>
    </main>
  );
}
export function DataHealth() {
  const [health, setHealth] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const load = () =>
      request<Record<string, unknown>>("/health")
        .then((value) => {
          setHealth(value);
          setError("");
        })
        .catch((cause) => setError(cause.message));
    void load();
    const timer = setInterval(() => void load(), 5000);
    return () => clearInterval(timer);
  }, []);
  // Readiness flags become service cards; every other reported value is a figure.
  const { checked_at: checkedAt, ...reported } = health ?? {};
  const entries = Object.entries(reported);
  const ready = (value: unknown) => value === true ? "Ready" : value === false ? "Unavailable" : "Unknown";
  const services = [
    { name: "API", value: error ? "Unavailable" : health ? "Ready" : "Checking…", meta: typeof checkedAt === "string" ? `Last checked ${new Date(checkedAt).toLocaleTimeString()}` : "Waiting for a health response" },
    { name: "Research worker", value: ready(reported.worker_ready), meta: typeof reported.running === "number" ? `${reported.running} runs active${typeof reported.queued === "number" ? ` · ${reported.queued} queued` : ""}` : "Run activity unknown" },
    { name: "PostgreSQL", value: ready(reported.database_ready), meta: readiness("database_configured", reported.database_configured) },
    { name: "Neo4j projection", value: typeof reported.projection_freshness === "string" ? reported.projection_freshness.replaceAll("_", " ") : "Unknown", meta: "Rebuildable projection of accepted knowledge" },
  ];
  const figures = entries.filter(([key, value]) => typeof value !== "boolean" && key !== "projection_freshness");
  return (
    <main className="workbench-screen">
      <PageBar section="Admin" title="Data health">
        <span>
          Refreshes every 5 s
          {typeof checkedAt === "string" ? ` · checked ${new Date(checkedAt).toLocaleTimeString()}` : ""}
        </span>
      </PageBar>
      <div className="screen-scroll">
        <div className="screen-body">
          <div className="screen-intro">
            <div>
              <h1>Data health</h1>
              <p>Ingestion, worker availability and the freshness of accepted knowledge.</p>
            </div>
          </div>
          {error && (
            <p role="alert" className="notice error">
              {error}
            </p>
          )}
          <div className="health-grid">
            {services.map(service => (
              <article key={service.name} className="service-card">
                <span>
                  <i className={`dot ${service.value === "Ready" ? "ok" : service.value === "Unavailable" ? "bad" : "warn"}`} aria-hidden="true" />
                  {service.name}
                </span>
                <strong className="health-value">{service.value}</strong>
                <small>{service.meta}</small>
              </article>
            ))}
          </div>
          {figures.length > 0 && (
            <div className="count-strip">
              {figures.map(([key, value]) => (
                <div key={key}>
                  <span>{key.replaceAll("_", " ")}</span>
                  <strong>{typeof value === "number" ? value.toLocaleString() : String(value ?? "Unknown")}</strong>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </main>
  );
}

function readiness(key: string, value: unknown): string {
  if (typeof value !== "boolean") return "Configuration unknown";
  if (key.endsWith("_configured")) return value ? "Configured" : "Not configured";
  if (key.endsWith("_ready")) return value ? "Ready" : "Unavailable";
  return value ? "Yes" : "No";
}
