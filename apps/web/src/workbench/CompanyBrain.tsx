import { useEffect, useState } from "react";
import type { WorkbenchRun } from "../../../../packages/contracts-codegen/generated/typescript/index";
import { cancelRun, request, startRun } from "./client";
import {
  ResearchSettingsFields,
  researchPayload,
  useResearchSettings,
} from "./ResearchSettings";
import { ResearchResult } from "./RunViews";
import { terminal, useRunSession } from "./useRunSession";
import { PageBar } from "../shell/PageBar";
import { InvestigationChanges } from "./InvestigationChanges";
import { TargetPicker, type InvestigationTarget } from "./InvestigationTarget";
import { formatWhen } from "../shell/format";

export function CompanyBrain() {
  const session = useRunSession("brain");
  const { config, runs, active, events, error, setError } = session;
  const [settings, setSettings] = useResearchSettings(config, "web");
  const [coordinator, setCoordinator] = useState("codex");
  const [maximumTasks, setMaximumTasks] = useState(3);
  const [objective, setObjective] = useState("");
  const [target, setTarget] = useState<InvestigationTarget | null>(null);
  const [busy, setBusy] = useState(false);
  const [children, setChildren] = useState<WorkbenchRun[]>([]);
  useEffect(() => {
    if (
      config &&
      !config.models.some((item) => item.id === coordinator && item.available)
    )
      setCoordinator(config.models.find((item) => item.available)?.id ?? "");
  }, [config]);
  useEffect(() => {
    if (active) {
      setSettings(active.request);
      setCoordinator(
        active.request.coordinator_model_id ?? active.request.model_id,
      );
      setMaximumTasks(active.request.max_tasks ?? 3);
    }
  }, [active?.run_id]);
  const childIds = [
    ...new Set(
      events
        .filter((event) => event.kind === "delegation")
        .map((event) => String(event.data?.child_run_id ?? ""))
        .filter(Boolean),
    ),
  ];
  const childKey = childIds.join(",");
  useEffect(() => {
    let live = true;
    setChildren([]);
    const refresh = () => {
      void Promise.all(
        childIds.map((id) => request<WorkbenchRun>(`/runs/${id}`)),
      )
        .then((values) => {
          if (live) setChildren(values);
        })
        .catch((cause) => {
          if (live) setError(cause.message);
        });
    };
    refresh();
    const timer =
      active && !terminal.has(active.status)
        ? window.setInterval(refresh, 2000)
        : undefined;
    return () => {
      live = false;
      if (timer) clearInterval(timer);
    };
  }, [childKey, active?.run_id, active?.status]);
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const run = await startRun({
        ...researchPayload(settings),
        // Each task needs time to search and then to read; the budget is shared by all tasks.
        max_seconds: brainSeconds(settings.max_seconds, maximumTasks),
        // Findings that name the target company can be linked to it and added to the database.
        ...(target && !active
          ? { target_entity_ref: target.entity_ref, target_entity_type: "Company" as const }
          : active?.request.target_entity_ref
            ? { target_entity_ref: active.request.target_entity_ref, target_entity_type: "Company" as const }
            : {}),
        workflow: "brain",
        output_mode: "preview",
        coordinator_model_id: coordinator,
        max_tasks: maximumTasks,
        question: objective,
        parent_run_id: active?.run_id ?? null,
        conversation_id: active?.request.conversation_id ?? crypto.randomUUID(),
        idempotency_key: crypto.randomUUID(),
      });
      session.started(run);
      setObjective("");
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : "Could not start investigation",
      );
    } finally {
      setBusy(false);
    }
  }
  const running = !!active && !terminal.has(active.status);
  const coverage = ((active?.result as { coverage?: Coverage[] } | null)?.coverage ?? []);
  const missing = coverage.filter((row) => row.state !== "answered");
  const known =
    (active?.result as { knowledge?: { known?: unknown[] } } | null)?.knowledge?.known?.length ?? 0;
  async function continueResearching() {
    if (!active) return;
    setBusy(true);
    setError("");
    try {
      const run = await startRun({
        ...researchPayload(settings),
        max_seconds: brainSeconds(settings.max_seconds, Math.min(3, Math.max(1, missing.length))),
        target_entity_ref: active.request.target_entity_ref ?? null,
        target_entity_type: active.request.target_entity_ref ? "Company" : (active.request.target_entity_type ?? "Any"),
        workflow: "brain",
        output_mode: "preview",
        coordinator_model_id: coordinator,
        max_tasks: Math.min(3, Math.max(1, missing.length)),
        // Only the open questions travel; established facts and read pages are carried by the
        // investigation itself, so the follow-up does not search for them again.
        question:
          "Continue this investigation. Answer only these open questions:\n" +
          missing
            .flatMap((row) => (row.open_questions?.length ? row.open_questions : [row.question]))
            .map((question) => `- ${question}`)
            .join("\n"),
        parent_run_id: active.run_id,
        conversation_id: active.request.conversation_id ?? crypto.randomUUID(),
        idempotency_key: crypto.randomUUID(),
      });
      session.started(run);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not continue");
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="workbench-screen">
      <PageBar section="Research" title="Company Brain" titleIsHeading>
        {active ? (
          <>
            <span className="brain-active-title">{active.request.question}</span>
            <span className={`status ${active.status}`}>{active.status}</span>
          </>
        ) : (
          <>
            <i className={`dot ${config === null ? "" : config.worker_ready ? "ok" : "bad"}`} aria-hidden="true" />
            <span>
              {config === null ? "Checking team…" : config.worker_ready ? "Team connected" : "Worker unavailable"}
            </span>
          </>
        )}
      </PageBar>
      <div className="brain-screen">
        <section className="brain-main">
          <div className="brain-thread">
            <div className="brain-thread-inner brain-conversation">
              {error && (
                <p role="alert" className="notice error">
                  {error}
                </p>
              )}
              <div className="section-heading">
                <h2>Team conversation</h2>
                {running && (
                  <button
                    onClick={() => {
                      void cancelRun(active.run_id)
                        .then(session.select)
                        .catch((cause) => setError(cause.message));
                    }}
                  >
                    Stop investigation
                  </button>
                )}
              </div>
              {!active && (
                <div className="empty-state">
                  <span className="empty-symbol">⌘</span>
                  <h3>What should the team investigate?</h3>
                  <p>
                    Company Brain turns your objective into up to {maximumTasks}{" "}
                    research tasks. Each task has its own sources, activity and
                    report.
                  </p>
                  <button
                    type="button"
                    onClick={() =>
                      setObjective(
                        "Investigate this company’s ownership and recent changes. Identify evidence gaps and the questions that need follow-up.",
                      )
                    }
                  >
                    Start with an ownership investigation
                  </button>
                </div>
              )}
              {active?.request.parent_run_id && (
                <p className="muted">
                  <a href={`/brain?run=${active.request.parent_run_id}`}>
                    ← Previous turn
                  </a>
                </p>
              )}
              <ol
                className="brain-messages"
                aria-label="Team messages"
                aria-live="polite"
              >
                {events
                  .filter(
                    (event) => !["telemetry", "queued"].includes(event.kind),
                  )
                  .map((event) => {
                    const speaker = speakerOf(event.role);
                    return (
                      <li
                        key={event.sequence}
                        className={`brain-message ${event.role}`}
                      >
                        <span className={`agent-avatar ${event.role}`} aria-hidden="true">
                          {speaker.initial}
                        </span>
                        <div className="brain-message-body">
                          <div className="event-meta">
                            <strong>{speaker.name}</strong>
                            <span>·</span>
                            <time>{new Date(event.at).toLocaleTimeString()}</time>
                          </div>
                          <div className="bubble">
                            <p>{event.message}</p>
                            {event.kind === "delegation" && (
                              <p className="muted">
                                {String(event.data?.purpose ?? "")}
                              </p>
                            )}
                            {event.kind === "task_result" && (
                              <p className="muted">
                                {String(event.data?.status)} ·{" "}
                                {String(event.data?.documents ?? 0)} documents ·{" "}
                                {String(event.data?.findings ?? 0)} findings
                              </p>
                            )}
                            {event.kind === "task_result" && event.data?.error ? (
                              <p className="notice error">{String(event.data.error)}</p>
                            ) : null}
                          </div>
                          {event.kind === "knowledge_proposal" && (
                            <div className="bubble-card">
                              <span>
                                <strong>Proposed database changes</strong>
                                <small>Needs your approval</small>
                              </span>
                              <a
                                className="button"
                                href={`/research?run=${String(event.data?.child_run_id)}`}
                              >
                                Review database proposal ↗
                              </a>
                            </div>
                          )}
                          {event.kind === "delegation" && (
                            <div className="bubble-card">
                              <span>
                                <strong>Task delegated to Researcher</strong>
                                <small>Own sources, activity and report</small>
                              </span>
                              <a
                                className="button"
                                href={`/research?run=${String(event.data?.child_run_id)}`}
                              >
                                Open delegated research ↗
                              </a>
                            </div>
                          )}
                        </div>
                      </li>
                    );
                  })}
              </ol>
              {active?.error && (
                <p role="alert" className="notice error">
                  {active.error}
                </p>
              )}
              {coverage.length > 0 && (
                <section className="brain-coverage" aria-label="What was found">
                  <h3>What was found</h3>
                  {known > 0 && (
                    <p className="muted">
                      {known} facts established so far in this investigation. Follow-ups build on them and
                      skip pages already read.
                    </p>
                  )}
                  <ul>
                    {coverage.map((row, index) => (
                      <li key={index} className={`coverage-${row.state}`}>
                        <span className={`pill ${coverageTone[row.state]}`}>{coverageLabel[row.state]}</span>
                        <span>
                          <strong>{row.purpose}</strong>
                          <small>{row.reason}</small>
                          {row.state !== "answered" && row.open_questions && row.open_questions.length > 0 && (
                            <ul className="open-questions">
                              {row.open_questions.map((question) => (
                                <li key={question}>{question}</li>
                              ))}
                            </ul>
                          )}
                        </span>
                        {row.child_run_id && (
                          <a href={`/research?run=${row.child_run_id}`}>Open ↗</a>
                        )}
                      </li>
                    ))}
                  </ul>
                  {!running && missing.length > 0 && (
                    <div className="action-row">
                      <span className="muted">
                        {missing.length} part{missing.length === 1 ? "" : "s"} still open. A follow-up researches only
                        the open questions above, skips pages already read and keeps what is known.
                      </span>
                      <button className="primary" disabled={busy || !config} onClick={() => void continueResearching()}>
                        Continue researching
                      </button>
                    </div>
                  )}
                </section>
              )}
              {active && !running && (
                <InvestigationChanges conversationId={active.request.conversation_id ?? active.run_id} />
              )}
              {children.length > 0 && (
                <section className="brain-deliverables">
                  <h3>Research deliverables</h3>
                  {children.map((child) => (
                    <details className="research-deliverable" key={child.run_id}>
                      <summary>
                        <span>{child.request.question}</span>
                        <span className={`status ${child.status}`}>
                          {child.status}
                        </span>
                      </summary>
                      <p>
                        <a href={`/research?run=${child.run_id}`}>
                          Open full research activity ↗
                        </a>
                      </p>
                      <ResearchResult run={child} />
                    </details>
                  ))}
                </section>
              )}
            </div>
          </div>
          <div className="brain-composer-wrap">
            <form
              className="composer brain-composer research-form"
              onSubmit={submit}
            >
              <label>
                {active ? "Follow-up objective" : "Investigation objective"}
                <textarea
                  required
                  rows={2}
                  value={objective}
                  onChange={(e) => setObjective(e.target.value)}
                  placeholder={active ? "Send a follow-up objective to the team…" : "What do we need to learn about this company, and why?"}
                />
              </label>
              <details className="team-settings">
                <summary>Configure the team</summary>
                {!active && <TargetPicker target={target} onChange={setTarget} />}
                <div className="form-grid">
                  <label>
                    Coordinator model
                    <select
                      value={coordinator}
                      onChange={(e) => setCoordinator(e.target.value)}
                    >
                      {config?.models.map((item) => (
                        <option
                          key={item.id}
                          value={item.id}
                          disabled={!item.available}
                        >
                          {item.model} · {item.provider}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Maximum research tasks
                    <input
                      type="number"
                      required
                      min={1}
                      max={3}
                      value={maximumTasks}
                      onChange={(e) => setMaximumTasks(Number(e.target.value))}
                    />
                  </label>
                </div>
                <h3>Researcher configuration</h3>
                <ResearchSettingsFields
                  settings={settings}
                  onChange={setSettings}
                  config={config}
                  previewOnly
                />
              </details>
              <div className="composer-footer">
                <span className="muted">
                  Coordinator · {coordinator || "none"} · up to {maximumTasks} task
                  {maximumTasks === 1 ? "" : "s"} ·{" "}
                  {settings.strategy === "deep" ? "Deep" : "Focused"} ·{" "}
                  {settings.source_mode === "web"
                    ? "web search"
                    : settings.source_mode === "urls"
                      ? "supplied URLs"
                      : "URLs + web search"}{" "}
                  · evidence preview only
                </span>
                <button className="primary" disabled={busy || !config || running}>
                  {busy
                    ? "Starting…"
                    : active
                      ? "Send follow-up"
                      : "Start investigation"}
                </button>
              </div>
            </form>
          </div>
        </section>
        <aside className="brain-sidebar">
          {children.length > 0 && (
            <section aria-label="Tasks">
              <div className="section-heading">
                <span className="overline">Tasks</span>
                <span>
                  {children.filter((child) => terminal.has(child.status)).length} of {children.length}
                </span>
              </div>
              {children.map((child) => (
                <a className="task-card" key={child.run_id} href={`/research?run=${child.run_id}`}>
                  <strong>{child.request.question}</strong>
                  <span className="run-meta">
                    <span className={`status ${child.status}`}>{child.status}</span>
                  </span>
                </a>
              ))}
            </section>
          )}
          <section className="brain-team">
            <span className="overline">Team</span>
            <div className="team-member">
              <span className="agent-avatar">B</span>
              <div>
                <strong>Company Brain</strong>
                <p>Plans tasks, delegates and tracks completion.</p>
              </div>
            </div>
            <div className="team-member">
              <span className="agent-avatar researcher">R</span>
              <div>
                <strong>Researcher</strong>
                <p>
                  Finds sources, extracts evidence and returns cited reports.{" "}
                  <a href="/research">Use independently ↗</a>
                </p>
              </div>
            </div>
            <div className="team-member">
              <span className="agent-avatar knowledge_steward">K</span>
              <div>
                <strong>Knowledge Steward</strong>
                <p>
                  Proposes database changes, checks evidence readiness and
                  manages approval and correction handoffs.
                </p>
              </div>
            </div>
          </section>
          <section className="run-history">
            <div className="section-heading">
              <span className="overline">Investigations</span>
              <button
                className="link-button"
                onClick={() => {
                  session.select(null);
                  setObjective("");
                }}
              >
                + New
              </button>
            </div>
            {runs.length === 0 && (
              <p className="muted">
                Your team’s investigations will appear here.
              </p>
            )}
            {runs.map((run) => (
              <button
                key={run.run_id}
                className={active?.run_id === run.run_id ? "selected" : ""}
                onClick={() => session.select(run)}
              >
                <strong>{run.request.question}</strong>
                <span className="run-meta">
                  <span className={`status ${run.status}`}>{run.status}</span>
                  <time dateTime={run.created_at} title={new Date(run.created_at).toLocaleString()}>{formatWhen(run.created_at)}</time>
                </span>
              </button>
            ))}
          </section>
        </aside>
      </div>
    </main>
  );
}

/** At least five minutes per research task, never more than the one-hour ceiling. */
function brainSeconds(configured: number, tasks: number): number {
  return Math.min(3600, Math.max(configured, tasks * 300));
}

interface Coverage {
  readonly question: string;
  readonly purpose: string;
  readonly state: "answered" | "partly" | "not_found" | "not_started";
  readonly reason: string;
  readonly open_questions?: readonly string[];
  readonly child_run_id: string | null;
}

const coverageLabel: Record<Coverage["state"], string> = {
  answered: "Answered",
  partly: "Partly",
  not_found: "Not found",
  not_started: "Not started",
};
const coverageTone: Record<Coverage["state"], string> = {
  answered: "green",
  partly: "amber",
  not_found: "red",
  not_started: "",
};

function speakerOf(role: string): { readonly name: string; readonly initial: string } {
  if (role === "user") return { name: "You", initial: "Y" };
  if (role === "knowledge_steward") return { name: "Knowledge Steward", initial: "K" };
  if (role === "researcher") return { name: "Researcher → Company Brain", initial: "R" };
  return { name: "Company Brain", initial: "B" };
}
