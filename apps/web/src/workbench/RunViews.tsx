import { KnowledgeProposal } from "./KnowledgeProposal";
import type {
  RunActivity,
  WorkbenchRun,
} from "../../../../packages/contracts-codegen/generated/typescript/index";

export function researchQuestionLabel(question: string): string {
  const prefix = "Find the missing evidence for this database proposal.";
  const legacy = question.startsWith(prefix);
  for (let depth = 0; depth < 12 && question.startsWith(prefix); depth++) {
    try {
      const parsed = JSON.parse(question.slice(question.indexOf("\n") + 1));
      if (typeof parsed.question !== "string")
        return "Missing-information follow-up";
      question = parsed.question;
    } catch {
      return "Missing-information follow-up";
    }
  }
  return legacy ? `Find stronger evidence: ${question}` : question;
}

export function RunActivityLog({ events, live = false }: { events: RunActivity[]; live?: boolean }) {
  return (
    <ol className={`event-timeline${live ? " live" : ""}`} aria-label="Run activity" aria-live="polite">
      {events.map((event) => (
        <li key={event.sequence} className={`event ${event.role}`}>
          <span className="event-marker" />
          <div>
            <div className="event-meta">
              <strong>{event.role}</strong>
              <span>{event.kind.replaceAll("_", " ")}</span>
              <time>{new Date(event.at).toLocaleTimeString()}</time>
            </div>
            <p>{event.message}</p>
            {Object.keys(event.data ?? {}).length > 0 && (
              <details>
                <summary>Details</summary>
                <pre>{JSON.stringify(event.data, null, 2)}</pre>
              </details>
            )}
          </div>
        </li>
      ))}
    </ol>
  );
}

export function ResearchResult({ run }: { run: WorkbenchRun }) {
  const result = run.result as Record<string, unknown> | null;
  const progress = result?.research_progress as {
    new_findings: number;
    unchanged_findings: number;
    proposal_run_id: string;
    objectives: { title: string; instruction: string }[];
    status: string;
  } | undefined;
  return (
    <>
      {progress && (
        <section className="panel" aria-label="Follow-up research progress">
          <h3>What this follow-up added</h3>
          <p>
            {progress.new_findings} new supporting passages · {progress.unchanged_findings} repeated passages excluded
          </p>
          <p>{progress.status === "new_evidence"
            ? "Review the new citations, then prepare the proposal to check whether they resolve the evidence gaps. Your earlier database batch is unchanged."
            : "No stronger evidence was found. Add a specific primary source or broaden your source settings before retrying."}</p>
          <details>
            <summary>Evidence we looked for</summary>
            <ul>{progress.objectives.map((item, index) => (
              <li key={index}><strong>{item.title}</strong><p>{item.instruction}</p></li>
            ))}</ul>
          </details>
          <a href={`/research?run=${progress.proposal_run_id}`}>Open original proposal ↗</a>
        </section>
      )}
      {run.error && (
        <p className="notice error" role="alert">
          {run.error}
        </p>
      )}
      {result?.answer ? (
        <article className="research-answer">
          <h3>Findings</h3>
          <p className="muted">
            {String(result.documents_count ?? 0)} documents ·{" "}
            {String(result.wall_seconds ?? "Unknown")} seconds
          </p>
          {(!Array.isArray(result.findings) ||
            result.findings.length === 0) && (
            <p className="notice">
              This answer has no verified citations. Verify its evidence before
              adding any findings to the database.
            </p>
          )}
          <p>{String(result.answer)}</p>
          {Array.isArray(result.findings) &&
            result.findings.map((value, index) => {
              const finding = value as Record<string, string>;
              return (
                <div className="research-finding" key={index}>
                  <span className="finding-number">{index + 1}</span>
                  <div><p>{finding.statement}</p>
                  <q>{finding.quote}</q>
                  <a href={finding.url} target="_blank" rel="noreferrer">
                    Source ↗
                  </a>
                  </div>
                </div>
              );
            })}
          {Array.isArray(result.usage) && (
            <details>
              <summary>Model usage</summary>
              <pre>{JSON.stringify(result.usage, null, 2)}</pre>
            </details>
          )}
        </article>
      ) : null}
      {run.request.output_mode === "preview" && <KnowledgeProposal run={run} />}
      {Array.isArray(result?.authority_coverage) && <section className="panel authority-coverage">
        <h3>Official-source coverage</h3>
        <p>Retrieval coverage is not complete sanctions screening. No finding does not mean clear.</p>
        {result.authority_coverage.map((item, index) => {
          const coverage = item as Record<string, unknown>;
          return <div key={index}><strong>{String(coverage.authority)}</strong> · {String(coverage.status).replaceAll("_", " ")} · {coverage.checked_at ? new Date(String(coverage.checked_at)).toLocaleString() : "Not checked"}
            {Array.isArray(coverage.source_urls) && coverage.source_urls.map(url => <p key={String(url)}>{String(url)}</p>)}
          </div>;
        })}
      </section>}
      {Array.isArray(result?.open_questions) &&
        result.open_questions.length > 0 && (
          <div className="notice">
            <strong>Open questions</strong>
            <ul>
              {result.open_questions.map((value, index) => (
                <li key={index}>{String(value)}</li>
              ))}
            </ul>
          </div>
        )}
    </>
  );
}
