import { useEffect, useState } from "react";
import type { WorkbenchRun } from "../../../../packages/contracts-codegen/generated/typescript/index";
import { cancelRun, startRun, request } from "./client";
import {
  ResearchSettingsFields,
  researchPayload,
  useResearchSettings,
} from "./ResearchSettings";
import { ResearchResult, RunActivityLog, researchQuestionLabel } from "./RunViews";
import { terminal, useRunSession } from "./useRunSession";
import { PageBar } from "../shell/PageBar";
import { AddFromLink } from "./AddFromLink";
import { formatWhen } from "../shell/format";

export function Research() {
  const session = useRunSession("research");
  const { config, runs, active, events, error, setError } = session;
  const [settings, setSettings] = useResearchSettings(config, "web");
  const [question, setQuestion] = useState(
    new URLSearchParams(location.search).get("question") ?? "",
  );
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const type = params.get("type");
    const ref = params.get("entity_ref");
    if (type === "Person" || type === "Company") setSettings(current => ({ ...current,
      target_entity_type: type,
      source_mode: "web",
      target_entity_ref: ref && /^[0-9a-f-]{36}$/i.test(ref) ? ref : null,
      research_focus: params.get("focus") === "sanctions,enforcement" ? ["sanctions", "enforcement"] : ["identity", "roles", "ownership"],
    }));
  }, []);
  const [busy, setBusy] = useState(false);
  const [addingLink, setAddingLink] = useState(false);
  const [parent, setParent] = useState<WorkbenchRun | null>(null);
  useEffect(() => {
    let live = true;
    setParent(null);
    if (active?.request.parent_run_id)
      void request<WorkbenchRun>(`/runs/${active.request.parent_run_id}`)
        .then((value) => {
          if (live) setParent(value);
        })
        .catch((cause) => {
          if (live) setError(cause.message);
        });
    return () => {
      live = false;
    };
  }, [active?.request.parent_run_id]);
  useEffect(() => {
    if (active) setSettings(active.request);
  }, [active?.run_id]);
  async function launch(researchQuestion: string, retryAfterTimeout = false) {
    setBusy(true);
    setError("");
    try {
      const run = await startRun({
        ...researchPayload(settings),
        // A run that ran out of time gets twice as long on retry instead of failing identically.
        ...(retryAfterTimeout
          ? { max_seconds: Math.min(3600, Math.max(300, settings.max_seconds * 2)) }
          : {}),
        question: researchQuestion,
        workflow: "research",
        idempotency_key: crypto.randomUUID(),
        parent_run_id: active?.run_id ?? null,
        conversation_id: active?.request.conversation_id ?? crypto.randomUUID(),
      });
      session.started(run);
      setQuestion("");
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Could not start research",
      );
    } finally {
      setBusy(false);
    }
  }
  const running = !!active && !terminal.has(active.status);
  const missingEvidence = !!active && active.request.question.startsWith("Find the missing evidence for this database proposal.");
  return (
    <main className="workbench-screen">
      <PageBar section="Research" title="Research studio" titleIsHeading>
        <i className={`dot ${config === null ? "" : config.worker_ready ? "ok" : "bad"}`} aria-hidden="true" />
        <span>
          {config === null
            ? "Checking worker…"
            : config.worker_ready
              ? `Worker connected · ${config.models.filter((item) => item.available).length} of ${config.models.length} models available`
              : "Worker unavailable"}
        </span>
      </PageBar>
      <div className="split-screen">
        <aside className="run-history" aria-label="Research runs">
          <div className="section-heading">
            <h2>Runs</h2>
            <span className="run-rail-actions">
              <button onClick={() => setAddingLink(true)}>Add from a link</button>
              <button
                onClick={() => {
                  session.select(null);
                  setQuestion("");
                }}
              >
                + New
              </button>
            </span>
          </div>
          {runs.length === 0 && (
            <p className="muted">Direct and delegated research appears here.</p>
          )}
          {runs.map((run) => (
            <button
              className={active?.run_id === run.run_id ? "selected" : ""}
              key={run.run_id}
              onClick={() => session.select(run)}
            >
              <strong>{researchQuestionLabel(run.request.question)}</strong>
              <span className="run-meta">
                <span className={`status ${run.status}`}>{run.status}</span>
                <time dateTime={run.created_at} title={new Date(run.created_at).toLocaleString()}>{formatWhen(run.created_at)}</time>
                {run.request.parent_run_id ? <span>· Follow-up</span> : null}
              </span>
            </button>
          ))}
        </aside>
        <section className="run-column">
          <div className="run-content">
            {error && (
              <p role="alert" className="notice error">
                {error}
              </p>
            )}
            {!active && (
              <div className="run-heading">
                <h2>What should we find out?</h2>
                <p>
                  Choose sources, strategy and focus. Only independently adjudicated evidence can
                  become a fact.
                </p>
              </div>
            )}
            {active && (
              <div className="run-heading">
                <span className="run-meta">
                  <span className={`status ${active.status}`}>{active.status}</span>
                  <time dateTime={active.created_at} title={new Date(active.created_at).toLocaleString()}>{formatWhen(active.created_at)}</time>
                  <span>·</span>
                  <span>
                    {active.request.strategy === "deep" ? "Deep" : "Focused"} ·{" "}
                    {active.request.source_mode === "web"
                      ? "web search"
                      : active.request.source_mode === "urls"
                        ? "supplied URLs"
                        : "URLs + web search"}{" "}
                    · {active.request.model_id} extractor · {active.request.judge_model_id} judge
                  </span>
                </span>
                {missingEvidence && parent ? (
                  <div className="notice">
                    <strong>Missing-information follow-up</strong>
                    <p>This older follow-up used the proposal metadata as a search query. Restart it with focused searches and source leads.</p>
                    <button disabled={busy} onClick={async () => {
                      setBusy(true); setError("");
                      try {
                        const run = await request<WorkbenchRun>(`/runs/${parent.run_id}/research-missing-information`, {});
                        session.started(run);
                      } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not restart focused research"); }
                      finally { setBusy(false); }
                    }}>Restart focused follow-up</button>
                  </div>
                ) : <h2>{active.request.question}</h2>}
                <div className="run-heading-actions">
                  {terminal.has(active.status) && !missingEvidence && (
                    <button
                      disabled={busy}
                      onClick={() => void launch(active.request.question, /\(timeout\)/.test(active.error ?? ""))}
                    >
                      Retry with these settings
                    </button>
                  )}
                  {parent && (
                    <a
                      className="button"
                      href={`/${parent.request.workflow === "brain" ? "brain" : "research"}?run=${parent.run_id}`}
                    >
                      {parent.request.workflow === "brain"
                        ? "Open Company Brain investigation ↗"
                        : "Open previous research ↗"}
                    </a>
                  )}
                  {runs
                    .filter((item) => item.request.parent_run_id === active.run_id)
                    .map((item) => (
                      <a className="button" key={item.run_id} href={`/research?run=${item.run_id}`}>
                        Open follow-up result · {item.status} ↗
                      </a>
                    ))}
                </div>
              </div>
            )}
            {active && (active.result || terminal.has(active.status)) && (
              <section
                className="panel research-outcome"
                aria-label="Research result and database action"
              >
                <ResearchResult key={active.run_id} run={active} />
              </section>
            )}
            {active && <section className="panel activity">
              <div className="section-heading">
                <h2>Live activity</h2>
                {running ? (
                  <button
                    onClick={() => {
                      void cancelRun(active.run_id)
                        .then(session.select)
                        .catch((cause) => setError(cause.message));
                    }}
                  >
                    Stop run
                  </button>
                ) : (
                  <span>{events.length} event{events.length === 1 ? "" : "s"}</span>
                )}
              </div>
              {!active && (
                <div className="empty-state">
                  <span className="empty-symbol">⌁</span>
                  <h3>Every finding starts with a source</h3>
                  <p>Start research or open a task delegated by Company Brain.</p>
                </div>
              )}
              {active && terminal.has(active.status) ? (
                <details open>
                  <summary>Research activity · {events.length} events</summary>
                  <RunActivityLog events={events} />
                </details>
              ) : (
                <RunActivityLog events={events} live={running} />
              )}
            </section>}
            <form
              className="composer research-form"
              onSubmit={(event) => {
                event.preventDefault();
                void launch(question);
              }}
            >
              <label>
                <span className="visually-hidden">{active ? "Follow-up research question" : "Research question"}</span>
                <textarea
                  required
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  placeholder={active ? "Ask a follow-up about this run…" : "Investigate a person or company: identity, roles, ownership, transactions and official findings…"}
                  rows={3}
                />
              </label>
              <ResearchSettingsFields
                settings={settings}
                onChange={setSettings}
                config={config}
                submitControl={
                <button
                  className="primary"
                  disabled={
                    busy || !config || running
                  }
                >
                  {busy
                    ? "Starting…"
                    : active
                      ? "Ask follow-up"
                      : "Start research"}
                </button>
                }
              />
            </form>
          </div>
        </section>
      </div>
      {addingLink && <AddFromLink settings={settings} onClose={() => setAddingLink(false)} />}
    </main>
  );
}
