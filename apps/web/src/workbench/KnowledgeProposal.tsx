import { readJsonResponse } from "../api/http";
import { useEffect, useState } from "react";
import type {
  KnowledgeProposal as Proposal,
  KnowledgeProposalDecision,
  WorkbenchRun,
} from "../../../../packages/contracts-codegen/generated/typescript/index";
import { request } from "./client";
import { RegisterCompanySearch, TradeNameForm } from "./Registry";
import { SourcePolicies } from "./SourcePolicies";

export function KnowledgeProposal({ run }: { run: WorkbenchRun }) {
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [review, setReview] = useState(false);
  const [undoReview, setUndoReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    setProposal(null);
    setReview(false);
    setUndoReview(false);
    setError("");
    const load = () => {
      void fetch(`/api/v1/workbench/runs/${run.run_id}/proposal`)
        .then(async (response) => {
          if (response.status === 404) return;
          if (!response.ok)
            throw new Error("Could not load the knowledge proposal");
          const data = await readJsonResponse<Proposal | null>(response);
          if (live) setProposal(data);
        })
        .catch((cause) => {
          if (live) setError(cause.message);
        });
    };
    load();
    const timer = window.setInterval(load, 3000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [run.run_id, run.status]);

  async function decide(action: KnowledgeProposalDecision["action"]) {
    if (!proposal) return;
    setBusy(true);
    setError("");
    try {
      setProposal(
        await request<Proposal>(`/runs/${run.run_id}/proposal`, {
          action,
          proposal_hash: proposal.proposal_hash,
          batch_hash: proposal.transaction?.batch_hash ?? null,
        }),
      );
      setUndoReview(false);
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Proposal action failed",
      );
    } finally {
      setBusy(false);
    }
  }
  async function researchMissingInformation() {
    setBusy(true);
    setError("");
    try {
      const followUp = await request<WorkbenchRun>(
        `/runs/${run.run_id}/research-missing-information`,
        {},
      );
      window.location.assign(`/research?run=${followUp.run_id}`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not start follow-up research");
      setBusy(false);
    }
  }
  if (!proposal) return error ? <p role="alert">{error}</p> : null;
  const hasFindings = proposal.findings.length > 0;
  const pending = ["proposed", "approved", "failed"].includes(proposal.status);
  // A cancelled batch is prepared again from the same evidence, without new research.
  const reprepare = ["cancelled", "undone"].includes(proposal.status) && !!proposal.ingestion_run_id;
  const transaction = proposal.transaction;
  // Facts only link companies the database already knows; say so where it can be fixed.
  const needsEntities = !!transaction?.decisions.some((decision) =>
    (decision as { reason_codes?: string[] }).reason_codes?.includes("entity_resolution_required"),
  );
  const hasGaps = transaction?.decisions.some((decision) =>
    ["abstain", "reject", "follow_up"].includes(String(decision.disposition)),
  );
  const expired =
    !!transaction && Date.parse(transaction.expires_at) <= Date.now();
  const actionError = error || transaction?.error;
  return (
    <section className="knowledge-proposal" aria-label="Database changes">
      <p className="eyebrow">KNOWLEDGE STEWARD</p>
      <div className="section-heading">
        <h3>
          {hasFindings
            ? "Add these findings to company knowledge?"
            : "No verified findings to add yet"}
        </h3>
        <span className={`status ${proposal.status}`}>{proposal.status}</span>
      </div>
      <p>{proposal.decision}</p>
      <p className="muted">
        {proposal.findings.length} supported findings · Prepare → Review →
        Confirm · Undo preserves history
      </p>
      {actionError && (
        <p className="notice error" role="alert">
          {actionError}
        </p>
      )}
      {(pending || reprepare) && (
        <button
          className="primary"
          disabled={!hasFindings || busy}
          onClick={() => {
            setReview(true);
            if (!proposal.blockers.length) void decide("prepare");
          }}
        >
          {busy
            ? "Preparing…"
            : reprepare
              ? "Prepare again"
              : proposal.status === "failed"
                ? "Retry preparation"
                : "Add to database"}
        </button>
      )}
      {proposal.blockers.length > 0 && (
        <div className="notice">
          <strong>
            {hasFindings
              ? "Database ingestion needs setup"
              : "Why adding is unavailable"}
          </strong>
          <ul>
            {proposal.blockers.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
          {proposal.findings.some((finding) => !finding.ingestion_eligible) && (
            <p>
              These sources are available for research previews only. Retaining
              their evidence requires an approved source policy. Approving a
              database change does not approve a source’s retention terms.
            </p>
          )}
        </div>
      )}
      {hasFindings && <SourcePolicies domains={[...new Set(proposal.findings.map((finding) => new URL(finding.url).hostname))]} runId={run.run_id} />}
      {hasFindings && (
        <details className="registry-panel" open={needsEntities}>
          <summary>
            {needsEntities
              ? "The judge could not match these companies to the database"
              : "Company or brand not in the database?"}
          </summary>
          <RegisterCompanySearch />
          <TradeNameForm runId={run.run_id} findings={proposal.findings} />
        </details>
      )}
      {!hasFindings && (
        <p>
          <a
            href={`/research?question=${encodeURIComponent(`Verify the source citations for this question: ${run.request.question}. Copy exact supporting quotes from official sources.`)}`}
          >
            Research supporting evidence ↗
          </a>
        </p>
      )}
      {(review || !pending) && (
        <>
          <ul>
            {proposal.findings.map((finding, index) => (
              <li key={index}>
                <strong>{finding.statement}</strong>
                <p>
                  <a href={finding.url} target="_blank" rel="noreferrer">
                    Source ↗
                  </a>{" "}
                  · Fetched {new Date(finding.fetched_at).toLocaleString()} ·{" "}
                  {finding.published_at
                    ? `Published ${new Date(finding.published_at).toLocaleString()}`
                    : "Publication date unknown"}
                </p>
                <q>{finding.quote}</q>
              </li>
            ))}
          </ul>
          {pending && (
            <div className="action-row">
              <button disabled={busy} onClick={() => void decide("cancel")}>
                Cancel
              </button>
              <button
                className="primary"
                disabled={busy || proposal.blockers.length > 0}
                onClick={() => void decide("prepare")}
              >
                Prepare and validate
              </button>
            </div>
          )}
          {["queued", "preparing"].includes(proposal.status) && (
            <div className="notice" role="status">
              <p>
                Preparing and validating changes. Accepted knowledge is
                unchanged.
              </p>
              <button disabled={busy} onClick={() => void decide("cancel")}>
                Cancel preparation
              </button>
            </div>
          )}
          {transaction && (
            <div className="prepared-changes">
              <h4>Database change preview</h4>
              <p>
                {transaction.changes.length} fact changes ·{" "}
                {transaction.decisions.length} adjudication decisions ·{" "}
                {transaction.follow_up_count} follow-up tasks
              </p>
              <p className="muted">
                Evidence, source records, decisions and audit history are
                retained with the batch. Undo reverses accepted fact changes and
                cancels pending follow-ups; retained provenance stays available.
              </p>
              {transaction.changes.length > 0 ? (
                <table>
                  <thead>
                    <tr>
                      <th>Change</th>
                      <th>Subject</th>
                      <th>Relationship</th>
                      <th>Object</th>
                    </tr>
                  </thead>
                  <tbody>
                    {transaction.changes.map((change) => (
                      <tr key={`${change.fact_id}:${change.version_no}`}>
                        <td>
                          {change.change_op ?? "create"} · v{change.version_no}
                        </td>
                        <td>
                          <span title={change.subject_id}>{typeof change.subject_label === "string" ? change.subject_label : change.subject_id}</span>
                        </td>
                        <td>{change.predicate}{change.identity_state === "candidate" && <small className="muted"> · source-evidenced candidates</small>}</td>
                        <td>
                          <span title={change.object_id}>{typeof change.object_label === "string" ? change.object_label : change.object_id}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <p>
                  No claims were accepted. Confirming records only the
                  adjudication results and any follow-up tasks.
                </p>
              )}
              {transaction.decisions.some(
                (decision) =>
                  Array.isArray(decision.reason_codes) &&
                  decision.reason_codes.includes("entity_resolution_required"),
              ) && (
                <p className="notice">
                  Some nodes in the evidence have not been resolved to database
                  entities. Those claims were not accepted. Research can gather
                  missing identifiers and supporting evidence; identity resolution
                  and independent adjudication must still pass.
                </p>
              )}
              {hasGaps && (
                <div className="notice">
                  <p>
                    Find stronger evidence for the claims that did not pass review.
                    The researcher follows relevant source links and runs focused searches
                    within your source settings and budget, then shows what it added.
                    This starts a new preview and leaves this database batch unchanged.
                  </p>
                  <button disabled={busy} onClick={() => void researchMissingInformation()}>
                    Research missing information
                  </button>
                </div>
              )}
              <details>
                <summary>Full change details and judge decisions</summary>
                <pre>
                  {JSON.stringify(
                    {
                      changes: transaction.changes,
                      decisions: transaction.decisions,
                    },
                    null,
                    2,
                  )}
                </pre>
              </details>
              {proposal.status === "prepared" && (
                <>
                  <p>
                    Database validation passed without publishing changes.
                    Preview expires{" "}
                    {new Date(transaction.expires_at).toLocaleString()}.
                  </p>
                  {expired && (
                    <p role="alert">
                      This preview has expired. Cancel it and prepare a new
                      research run.
                    </p>
                  )}
                  <div className="action-row">
                    <button
                      disabled={busy}
                      onClick={() => void decide("cancel")}
                    >
                      Cancel
                    </button>
                    <button
                      className="primary"
                      disabled={busy || expired || proposal.blockers.length > 0}
                      onClick={() => void decide("confirm")}
                    >
                      {transaction.changes.length > 0
                        ? "Confirm database changes"
                        : "Record decisions only"}
                    </button>
                  </div>
                </>
              )}
              {["confirming", "undoing", "cancelling"].includes(
                proposal.status,
              ) && (
                <p role="status">
                  Waiting for the committer. You can leave this page and return
                  safely.
                </p>
              )}
              {["committed", "undone"].includes(proposal.status) && (
                <p role="status">
                  PostgreSQL: {proposal.status}. Graph:{" "}
                  {transaction.graph_status === "synced"
                    ? "synchronized"
                    : "synchronization pending"}
                  .
                </p>
              )}
              {proposal.status === "committed" && (
                <>
                  {!undoReview ? (
                    <button disabled={busy} onClick={() => setUndoReview(true)}>
                      Undo this batch
                    </button>
                  ) : (
                    <div className="notice">
                      <p>
                        Undo restores the previous accepted knowledge and keeps
                        the audit trail. Later related changes will block undo
                        and require a correction.
                      </p>
                      <div className="action-row">
                        <button onClick={() => setUndoReview(false)}>
                          Keep changes
                        </button>
                        <button
                          disabled={busy}
                          onClick={() => void decide("undo")}
                        >
                          Confirm undo
                        </button>
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
          )}
          <details>
            <summary>Cancellation and undo</summary>
            <p>{proposal.rollback_plan}</p>
          </details>
          {proposal.ingestion_run_id && (
            <p>
              <a href={`/research?run=${proposal.ingestion_run_id}`}>
                Inspect preparation and transaction receipt ↗
              </a>
            </p>
          )}
          {(proposal.status === "committed" || actionError || expired) && (
            <a
              href={`/research?question=${encodeURIComponent(`Review and prepare an evidence-backed correction for: ${run.request.question}. Preserve the audit history.`)}`}
            >
              Research a correction ↗
            </a>
          )}
        </>
      )}
    </section>
  );
}
