import { useCallback, useEffect, useMemo, useState } from "react";
import type {
  KnowledgeProposal,
  WorkbenchRun,
} from "../../../../packages/contracts-codegen/generated/typescript/index";
import { loadRuns, request } from "./client";
import { approveDomains, savedReviewer } from "./SourcePolicies";

interface Entry {
  readonly run: WorkbenchRun;
  readonly proposal: KnowledgeProposal;
}

const unapprovedHost = /No retention approval configured for this website: (\S+)/;
export const approvalHeading = (count: number) =>
  `1 · Approve ${count === 1 ? "a website as a source" : `${count} websites as sources`}`;
const reasonText: Record<string, string> = {
  entity_resolution_required:
    "the quote does not name both parties by name (or a company is not in the database — pick it as the target company)",
  unsupported_by_cited_span: "the quote does not support the whole claim",
  insufficient_independent_evidence: "needs a second, independent source",
  conflicting_independent_evidence: "sources conflict",
};

/** Research tasks of this conversation; a task whose pages were re-read is replaced by the re-read. */
export function currentTasks(runs: WorkbenchRun[], conversationId: string): WorkbenchRun[] {
  const tasks = runs.filter(
    (run) =>
      run.request.conversation_id === conversationId &&
      (run.request.workflow ?? "research") === "research" &&
      run.request.output_mode === "preview",
  );
  const superseded = new Set(
    tasks
      .filter((run) => run.request.source_mode === "urls" && run.request.parent_run_id)
      .map((run) => run.request.parent_run_id as string),
  );
  return tasks.filter((run) => !superseded.has(run.run_id));
}

/** What tells two changes with the same parties apart: a role title, a stake, a deal's amount or status. */
export function qualifierText(change: object): string {
  const q = ((change as { qualifiers?: Record<string, unknown> }).qualifiers ?? {}) as Record<string, unknown>;
  const temporal = change as { valid_from?: string | null; valid_to?: string | null; date_unknown_reason?: string | null };
  const parts = [
    typeof q.role_title === "string" ? q.role_title : null,
    typeof q.percentage === "number" ? `${q.percentage}%` : null,
    typeof q.amount === "number"
      ? `${new Intl.NumberFormat("en", { maximumFractionDigits: 20 }).format(q.amount)}${
          typeof q.currency === "string" ? ` ${q.currency}` : ""
        }`
      : null,
    typeof q.transaction_status === "string" ? q.transaction_status : null,
    temporal.valid_from ? `from ${temporal.valid_from}` : null,
    temporal.valid_to ? `to ${temporal.valid_to}` : null,
    !temporal.valid_from && temporal.date_unknown_reason ? `start date ${temporal.date_unknown_reason.replaceAll("_", " ")}` : null,
    ...Object.entries(q)
      .filter(([key, value]) => !["role_title", "percentage", "amount", "currency", "transaction_status"].includes(key) && value !== null && value !== undefined)
      .map(([key, value]) => `${key.replaceAll("_", " ")}: ${String(value)}`),
  ];
  return parts.filter(Boolean).join(" · ");
}

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Names for entity ids the committer's receipt shows without a label (e.g. the target company). */
function useEntityLabels(ids: readonly string[]): (id: string) => string {
  const [labels, setLabels] = useState<Record<string, string>>({});
  const key = [...new Set(ids)].filter((id) => uuid.test(id)).sort().join(",");
  useEffect(() => {
    const now = new Date().toISOString();
    for (const id of key ? key.split(",") : []) {
      if (labels[id]) continue;
      void fetch(`/api/v1/entities/${id}/properties?world_as_of=${now}&belief_as_of=${now}`)
        .then(async (response) => (response.ok ? ((await response.json()) as { entity?: { label?: string } }) : null))
        .then((data) => {
          const label = data?.entity?.label;
          if (label) setLabels((current) => ({ ...current, [id]: label }));
        })
        .catch(() => undefined);
    }
  }, [key]);
  return (id: string) => labels[id] ?? id;
}

/**
 * Everything an investigation found, as database changes: approve websites once, prepare all,
 * review the exact changes, confirm all. Every step uses the same per-task proposal API.
 */
export function InvestigationChanges({ conversationId }: { conversationId: string }) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [rereading, setRereading] = useState(0);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [reviewer, setReviewer] = useState(savedReviewer);

  const load = useCallback(async () => {
    const tasks = currentTasks(await loadRuns(), conversationId);
    const loaded = await Promise.all(
      tasks.map(async (run) => {
        const response = await fetch(`/api/v1/workbench/runs/${run.run_id}/proposal`);
        if (!response.ok) return { run, proposal: null };
        const proposal = (await response.json()) as KnowledgeProposal | null;
        return { run, proposal };
      }),
    );
    setRereading(loaded.filter(({ run, proposal }) => !proposal && run.request.source_mode === "urls" && ["queued", "running"].includes(run.status)).length);
    setEntries(loaded.filter((entry): entry is Entry => entry.proposal !== null));
  }, [conversationId]);

  useEffect(() => {
    void load().catch(() => undefined);
    const timer = window.setInterval(() => void load().catch(() => undefined), 4000);
    return () => window.clearInterval(timer);
  }, [load]);

  const groups = useMemo(() => {
    const withFindings = entries.filter((entry) => entry.proposal.findings.length > 0);
    const hosts = new Set<string>();
    const needApproval: Entry[] = [];
    const ready: Entry[] = [];
    const failed: Entry[] = [];
    const undone: Entry[] = [];
    const preparing: Entry[] = [];
    const prepared: Entry[] = [];
    const committed: Entry[] = [];
    for (const entry of withFindings) {
      const { proposal, run } = entry;
      const blocked = proposal.blockers.map((text) => unapprovedHost.exec(text)?.[1]).filter(Boolean) as string[];
      const status = proposal.status;
      if (["queued", "approved", "preparing", "confirming", "cancelling", "undoing"].includes(status) || ["queued", "running"].includes(run.status)) {
        preparing.push(entry);
      } else if (status === "prepared") prepared.push(entry);
      else if (status === "committed") committed.push(entry);
      else if (blocked.length > 0) {
        blocked.forEach((host) => hosts.add(host));
        needApproval.push(entry);
      } else if (status === "undone") {
        undone.push(entry);
      } else if (status === "failed") {
        // Never folded back into the bulk "Prepare" step: re-preparing the same evidence usually
        // fails the same way, so a retry is the analyst's explicit choice per task.
        failed.push(entry);
      } else if (proposal.blockers.length === 0 && ["proposed", "cancelled"].includes(status)) {
        ready.push(entry);
      }
    }
    return { hosts: [...hosts], needApproval, ready, failed, undone, preparing, prepared, committed };
  }, [entries]);

  const act = async (label: string, work: () => Promise<unknown>) => {
    setBusy(label);
    setError("");
    try {
      await work();
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The action failed");
    } finally {
      setBusy("");
    }
  };

  const decide = (entry: Entry, action: "prepare" | "confirm" | "cancel") =>
    request<KnowledgeProposal>(`/runs/${entry.run.run_id}/proposal`, {
      action,
      proposal_hash: entry.proposal.proposal_hash,
      batch_hash: entry.proposal.transaction?.batch_hash ?? null,
    });

  const label = useEntityLabels(
    [...groups.prepared, ...groups.committed].flatMap((entry) =>
      (entry.proposal.transaction?.changes ?? []).flatMap((change) => [change.subject_id, change.object_id]),
    ),
  );
  const name = (value: unknown, id: string) => (typeof value === "string" ? value : label(id));
  const [notice, setNotice] = useState("");
  const proposalOf = (entry: Entry) =>
    fetch(`/api/v1/workbench/runs/${entry.run.run_id}/proposal`).then(
      (response) => response.json() as Promise<KnowledgeProposal>,
    );
  const settled = async (entry: Entry, done: (proposal: KnowledgeProposal) => boolean) => {
    for (let attempt = 0; attempt < 120; attempt++) {
      const proposal = await proposalOf(entry);
      if (done(proposal)) return proposal;
      await new Promise((resolve) => window.setTimeout(resolve, 2500));
    }
    throw new Error("The committer did not answer in time; reload to see the current state");
  };
  /**
   * Batches that touch the same entities are validated against the knowledge as it was when
   * they were prepared. Confirm them one at a time; a batch invalidated by an earlier one in the
   * same click is re-checked against the new knowledge and returned for review, never forced.
   */
  const confirmAll = async (batches: Entry[]) => {
    const rechecked: string[] = [];
    for (const entry of batches) {
      await decide(entry, "confirm");
      const result = await settled(
        entry,
        (proposal) => proposal.status === "committed" || !!proposal.transaction?.error,
      );
      if (result.status !== "committed" && /Related knowledge changed/.test(result.transaction?.error ?? "")) {
        const current = { ...entry, proposal: result };
        await decide(current, "cancel");
        const cancelled = await settled(entry, (proposal) => proposal.status === "cancelled");
        await decide({ ...entry, proposal: cancelled }, "prepare");
        rechecked.push(entry.run.request.question.slice(0, 60));
      } else if (result.status !== "committed") {
        throw new Error(result.transaction?.error ?? "A batch could not be confirmed");
      }
    }
    setNotice(
      rechecked.length
        ? `Added. ${rechecked.length} batch${rechecked.length === 1 ? " was" : "es were"} re-checked because related knowledge changed — review and confirm again.`
        : "Added to the database.",
    );
  };
  const confirmable = groups.prepared.filter((entry) => (entry.proposal.transaction?.changes.length ?? 0) > 0);
  const changeCount = confirmable.reduce((sum, entry) => sum + (entry.proposal.transaction?.changes.length ?? 0), 0);
  if (rereading === 0 && entries.every((entry) => entry.proposal.findings.length === 0)) return null;

  return (
    <section className="investigation-changes" aria-label="Investigation database changes">
      <h3>Database changes</h3>
      <p className="muted">
        Review findings, preparation results, and confirmed changes. Facts are written only when you confirm; undo keeps history.
      </p>
      {error && <p className="notice error" role="alert">{error}</p>}
      {notice && <p className="notice" role="status">{notice}</p>}
      {rereading > 0 && (
        <p className="notice" role="status">
          {rereading} task{rereading === 1 ? " is" : "s are"} re-reading approved pages. Their findings will appear here when ready.
        </p>
      )}

      {groups.hosts.length > 0 && (
        <div className="change-step">
          <strong>{approvalHeading(groups.hosts.length)}</strong>
          <p className="muted">
            {groups.hosts.join(" · ")} — {groups.needApproval.length} task
            {groups.needApproval.length === 1 ? "" : "s"} used them. Their pages are then re-read in place (no new search).
          </p>
          <div className="quick-approval-row">
            <label>
              Reviewed by
              <input value={reviewer} maxLength={200} onChange={(event) => setReviewer(event.target.value)} />
            </label>
            <button
              className="primary"
              disabled={!!busy || !reviewer.trim()}
              onClick={() =>
                void act("approve", async () => {
                  const failed = await approveDomains(groups.hosts, reviewer);
                  if (failed.length === groups.hosts.length) throw new Error(failed.join("; "));
                  await Promise.all(
                    groups.needApproval.map((entry) =>
                      request<WorkbenchRun>(`/runs/${entry.run.run_id}/refresh-evidence`, {}),
                    ),
                  );
                })
              }
            >
              {busy === "approve" ? "Approving…" : "Approve and re-read pages"}
            </button>
          </div>
        </div>
      )}

      {groups.ready.length > 0 && (
        <div className="change-step">
          <strong>2 · Ready to prepare</strong>
          <ul className="change-findings">
            {groups.ready.flatMap((entry) =>
              entry.proposal.findings.map((finding, index) => (
                <li key={`${entry.run.run_id}-${index}`}>
                  <span>{finding.statement}</span>
                  <q>{finding.quote}</q>
                  <a href={finding.url} target="_blank" rel="noreferrer">{new URL(finding.url).hostname} ↗</a>
                </li>
              )),
            )}
          </ul>
          <button
            className="primary"
            disabled={!!busy}
            onClick={() => void act("prepare", () => Promise.all(groups.ready.map((entry) => decide(entry, "prepare"))))}
          >
            {busy === "prepare" ? "Preparing…" : `Prepare ${groups.ready.length} task${groups.ready.length === 1 ? "" : "s"} for review`}
          </button>
        </div>
      )}

      {[
        { heading: "Could not be prepared", items: groups.failed, retry: "Try again from the same evidence" },
        { heading: "Undone", items: groups.undone, retry: "Prepare again from the same evidence" },
      ].map(
        ({ heading, items, retry }) =>
          items.length > 0 && (
            <div key={heading} className="change-step">
              <strong>{heading}</strong>
              {items.map((entry) => (
                <div key={entry.run.run_id} className="change-review">
                  <a href={`/research?run=${entry.run.run_id}`}>{entry.run.request.question.slice(0, 110)} ↗</a>
                  <p className="muted">{entry.proposal.decision.replace(/^Preparation failed before confirmation: /, "")}</p>
                  <button
                    type="button"
                    className="link-button"
                    disabled={!!busy}
                    onClick={() => void act(`retry-${entry.run.run_id}`, () => decide(entry, "prepare"))}
                  >
                    {retry}
                  </button>
                </div>
              ))}
            </div>
          ),
      )}

      {groups.preparing.length > 0 && (
        <p className="notice" role="status">
          {groups.preparing.length} task{groups.preparing.length === 1 ? " is" : "s are"} being read again or
          independently checked…
        </p>
      )}

      {groups.prepared.length > 0 && (
        <div className="change-step">
          <strong>3 · Review</strong>
          {groups.prepared.map((entry) => {
            const transaction = entry.proposal.transaction;
            const changes = transaction?.changes ?? [];
            const reasons = [
              ...new Set(
                (transaction?.decisions ?? [])
                  .filter((decision) => decision.disposition !== "accept")
                  .flatMap((decision) => ((decision as { reason_codes?: string[] }).reason_codes ?? []))
                  .map((code) => reasonText[code] ?? code.replaceAll("_", " ")),
              ),
            ];
            return (
              <div key={entry.run.run_id} className="change-review">
                <a href={`/research?run=${entry.run.run_id}`}>{entry.run.request.question.slice(0, 110)} ↗</a>
                {changes.length > 0 ? (
                  <table>
                    <tbody>
                      {changes.map((change) => (
                        <tr key={`${change.fact_id}:${change.version_no}`}>
                          <td>{name(change.subject_label, change.subject_id)}</td>
                          <td>
                            {change.predicate}
                            {qualifierText(change) && <small className="muted"> · {qualifierText(change)}</small>}
                            {change.identity_state === "candidate" && <small className="muted"> · candidate</small>}
                          </td>
                          <td>{name(change.object_label, change.object_id)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <p className="muted">Nothing accepted{reasons.length ? `: ${reasons.join("; ")}` : ""}.</p>
                )}
                {changes.length > 0 && reasons.length > 0 && (
                  <p className="muted">Not accepted: {reasons.join("; ")}.</p>
                )}
                <button
                  type="button"
                  className="link-button"
                  disabled={!!busy}
                  onClick={() => void act(`discard-${entry.run.run_id}`, () => decide(entry, "cancel"))}
                >
                  {changes.length > 0
                    ? "Discard this batch (it can be prepared again from the same evidence)"
                    : "Check again from the same evidence"}
                </button>
                {changes.length > 0 && (
                  <button
                    type="button"
                    className="primary"
                    disabled={!!busy}
                    onClick={() => void act(`confirm-${entry.run.run_id}`, () => confirmAll([entry]))}
                  >
                    {busy === `confirm-${entry.run.run_id}` ? "Adding…" : `Confirm this batch (${changes.length} change${changes.length === 1 ? "" : "s"})`}
                  </button>
                )}
              </div>
            );
          })}
          {changeCount > 0 && (
            <button
              className="primary"
              disabled={!!busy}
              onClick={() => void act("confirm", () => confirmAll(confirmable))}
            >
              {busy === "confirm" ? "Adding…" : `Confirm and add ${changeCount} change${changeCount === 1 ? "" : "s"}`}
            </button>
          )}
        </div>
      )}

      {groups.committed.length > 0 && (
        <div className="change-step">
          <strong>Added to the database</strong>
          <ul className="change-findings">
            {groups.committed.flatMap((entry) =>
              (entry.proposal.transaction?.changes ?? []).map((change) => (
                <li key={`${change.fact_id}:${change.version_no}`}>
                  <span>
                    {name(change.subject_label, change.subject_id)} · {change.predicate}
                    {qualifierText(change) && ` (${qualifierText(change)})`} ·{" "}
                    {name(change.object_label, change.object_id)}
                  </span>
                  <a href={`/research?run=${entry.run.run_id}`}>Undo on the task page ↗</a>
                </li>
              )),
            )}
          </ul>
        </div>
      )}
    </section>
  );
}
