import { PageBar } from "../shell/PageBar";
import { readJsonResponse } from "../api/http";
import { useEffect, useRef, useState } from "react";
import type { PredicateDefinition, SourcePolicyEntry, WorkbenchRun } from "../../../../packages/contracts-codegen/generated/typescript/index";
import { request } from "./client";

const permissionBasis = (domain: string) =>
  `I approve retaining original evidence from ${domain} in this workspace for the project’s lifetime, with attribution and citation-only redistribution, under permission I have verified.`;
export const reviewerKey = "nodetrust.sourceReviewer";

export function savedReviewer(): string {
  try {
    return localStorage.getItem(reviewerKey) || "Local workspace operator";
  } catch {
    return "Local workspace operator";
  }
}

/** The same declaration the full form prefills, submitted for one domain. */
export function approveWithDefaults(domain: string, reviewer: string, predicates: string[]) {
  return request<SourcePolicyEntry>("/sources", {
    domain, terms_url: `https://${domain}/`, permission_basis: permissionBasis(domain),
    reviewer, publisher_domain: domain, original_publication_confirmed: true,
    predicates, retention: "project_lifetime", confirmed: true, expires_at: null,
  });
}

/** Approve every domain with the prefilled declaration; returns "domain: reason" for failures. */
export async function approveDomains(domains: string[], reviewer: string): Promise<string[]> {
  try {
    localStorage.setItem(reviewerKey, reviewer);
  } catch {
    /* Remembering the reviewer is a convenience only. */
  }
  const response = await fetch("/api/v1/predicates");
  if (!response.ok) throw new Error("Could not load relationship scope");
  const { predicates } = await readJsonResponse<{ predicates: PredicateDefinition[] }>(response);
  const ids = predicates.map((predicate) => predicate.predicate_id);
  const outcomes = await Promise.allSettled(domains.map((domain) => approveWithDefaults(domain, reviewer, ids)));
  return outcomes.flatMap((outcome, index) =>
    outcome.status === "rejected" ? [`${domains[index]}: ${outcome.reason instanceof Error ? outcome.reason.message : "not approved"}`] : []);
}

function QuickApproval({ domains, runId, onDone }: { domains: string[]; runId: string | undefined; onDone: () => Promise<void> }) {
  const [reviewer, setReviewer] = useState(savedReviewer);
  const [busy, setBusy] = useState(false);
  const [failures, setFailures] = useState<string[]>([]);
  const approve = async () => {
    setBusy(true);
    setFailures([]);
    try {
      const failed = await approveDomains(domains, reviewer);
      setFailures(failed);
      await onDone();
      // Retained evidence keeps the policy it was captured under, so a new preview is needed.
      if (runId && failed.length < domains.length) {
        const run = await request<WorkbenchRun>(`/runs/${runId}/refresh-evidence`, {});
        window.location.assign(`/research?run=${run.run_id}`);
        return;
      }
    } catch (cause) {
      setFailures([cause instanceof Error ? cause.message : "Approval failed"]);
    }
    setBusy(false);
  };
  return <div className="quick-approval">
    <strong>{domains.length === 1 ? "1 website needs approval" : `${domains.length} websites need approval`}</strong>
    <p className="muted">{domains.join(" · ")}</p>
    <p className="muted">
      Approving records: “{permissionBasis(domains.length === 1 ? (domains[0] ?? "") : "each site")}” It permits retention for this workspace only and does not verify facts.
      {runId ? " Evidence is then refreshed so you can add it to the database." : ""}
    </p>
    <div className="quick-approval-row">
      <label>Reviewed by<input value={reviewer} maxLength={200} onChange={(event) => setReviewer(event.target.value)} /></label>
      <button className="primary" disabled={busy || !reviewer.trim()} onClick={() => void approve()}>
        {busy ? "Approving…" : domains.length === 1 ? "Approve this website" : `Approve ${domains.length} websites`}
      </button>
    </div>
    {failures.length > 0 && <ul role="alert">{failures.map((failure) => <li key={failure}>{failure}</li>)}</ul>}
  </div>;
}

function ApprovalForm({ domain, onClose, onSaved }: { domain: string; onClose: () => void; onSaved: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { const element = dialog.current; element?.showModal(); return () => element?.close(); }, []);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [selectedPredicates, setSelectedPredicates] = useState<string[]>([]);
  const [predicates, setPredicates] = useState<PredicateDefinition[]>([]);
  useEffect(() => {
    void fetch("/api/v1/predicates").then(async (response) => {
      if (!response.ok) throw new Error("Could not load relationship scope");
      const data = await readJsonResponse<{ predicates: PredicateDefinition[] }>(response);
      setPredicates(data.predicates);
      setSelectedPredicates(data.predicates.map((predicate) => predicate.predicate_id));
    }).catch((cause) => setError(cause.message));
  }, []);
  return <dialog ref={dialog} aria-label="Approve source" className="source-modal" onCancel={(event) => { event.preventDefault(); if (!busy) onClose(); }}>
    <form className="source-policy-form" onSubmit={(event) => {
      event.preventDefault();
      const data = new FormData(event.currentTarget);
      const expiry = String(data.get("expires_at") || "");
      setBusy(true); setError("");
      void request<SourcePolicyEntry>("/sources", {
        domain, terms_url: data.get("terms_url"), permission_basis: data.get("permission_basis"),
        reviewer: data.get("reviewer"), publisher_domain: data.get("publisher_domain"),
        original_publication_confirmed: data.get("original") === "on",
        predicates: data.getAll("predicates"), retention: "project_lifetime",
        confirmed: data.get("confirmed") === "on", expires_at: expiry ? new Date(expiry).toISOString() : null,
      }).then(onSaved).catch((cause) => setError(cause.message)).finally(() => setBusy(false));
    }}>
      <h3>Approve source</h3>
      <p><strong>{domain}</strong> · Custom approval · This workspace only</p>
      <p>Applies to this exact domain, not other domains or subdomains. Approval permits retention; it does not verify facts or grant authoritative status.</p>
      <p>Review the prefilled declaration and permissions below. Accepting records your approval; edit any details that do not apply.</p>
      <label>Terms or permission URL<input name="terms_url" type="url" required maxLength={2048} defaultValue={`https://${domain}/`} /></label>
      <label>Permission basis<textarea name="permission_basis" required maxLength={2000} defaultValue={permissionBasis(domain)} /></label>
      <label>Reviewed by<input name="reviewer" required maxLength={200} defaultValue={savedReviewer()} /></label>
      <label>Original publisher domain<input name="publisher_domain" required defaultValue={domain} maxLength={253} /></label>
      <label className="checkbox-row"><input type="checkbox" name="original" defaultChecked required />I have verified that this site publishes original material from this publisher, rather than copied or syndicated material.</label>
      <label>Relationships this source may support<select name="predicates" multiple required size={5} value={selectedPredicates} onChange={(event) => setSelectedPredicates(Array.from(event.target.selectedOptions, (option) => option.value))}>
        {predicates.map((predicate) => <option key={predicate.predicate_id} value={predicate.predicate_id}>{predicate.display_label}</option>)}
      </select></label>
      <p className="muted">Selected relationships are corroborating only. Other evidence and identity checks still apply.</p>
      <label>Approval expires (optional)<input name="expires_at" type="datetime-local" /></label>
      <p>Expiry stops future ingestion. Evidence already retained follows the permission recorded here. Shorter retention periods require a verified deletion workflow and are not supported by this form.</p>
      <label className="checkbox-row"><input type="checkbox" name="confirmed" defaultChecked required />I have permission to retain evidence from this source for the project’s lifetime, with attribution and citation-only redistribution.</label>
      {error && <p role="alert">{error}</p>}
      <div className="action-row"><button type="button" disabled={busy} onClick={onClose}>Cancel</button><button className="primary" disabled={busy || predicates.length === 0}>{busy ? "Checking source…" : "Accept approval"}</button></div>
    </form>
  </dialog>;
}

export function SourcePolicies({ domains, runId }: { domains?: string[]; runId?: string }) {
  const [entries, setEntries] = useState<SourcePolicyEntry[]>([]);
  const [approving, setApproving] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const load = () => request<SourcePolicyEntry[]>("/sources").then(setEntries).catch((cause: Error) => setError(cause.message));
  useEffect(() => { void load(); }, []);
  const shownDomains = domains ?? [...new Set(entries.map((entry) => entry.domain))];
  const isApproved = (domain: string) => entries.some((entry) => entry.domain === domain && (entry.origin !== "custom" || entry.status === "active"));
  const unapproved = domains && entries.length > 0 ? domains.filter((domain) => !isApproved(domain)) : [];
  return <section aria-label="Source permissions" className="source-policies">
    <h4>Source permissions</h4>
    {!domains && <form className="action-row" onSubmit={(event) => { event.preventDefault(); setApproving(String(new FormData(event.currentTarget).get("domain"))); }}>
      <label>Website domain<input name="domain" placeholder="www.example.com" required /></label><button>Approve source…</button>
    </form>}
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    {unapproved.length > 0 && <QuickApproval domains={unapproved} runId={runId} onDone={load} />}
    {shownDomains.map((domain) => {
      const policies = entries.filter((entry) => entry.domain === domain);
      const maintained = policies.find((entry) => entry.origin !== "custom");
      const active = maintained ?? policies.find((entry) => entry.status === "active");
      return <div key={domain} className="source-policy-row">
        <strong>{domain}</strong>{" "}<span className="status">{active ? active.origin === "custom" ? "Custom" : active.origin === "built_in" ? "Built-in" : "Configured" : "Unapproved"}</span>
        {active && <span> · {active.status}</span>}
        {!active && <button onClick={() => setApproving(domain)}>Approve source…</button>}
        {policies.map((entry) => <details key={entry.policy_id}>
          <summary>{entry.origin === "custom" ? "Custom approval" : "Maintained policy"} · {entry.status}</summary>
          {entry.terms_url && <a href={entry.terms_url} target="_blank" rel="noreferrer">Terms or permission ↗</a>}
          {entry.request && <>
            <p>Reviewed by {entry.request.reviewer} · {entry.reviewed_at && new Date(entry.reviewed_at).toLocaleString()}</p>
            <p>{entry.request.permission_basis}</p>
            <p>Publisher: {entry.request.publisher_domain}. Retention: project lifetime. Approval expiry: {entry.request.expires_at ? new Date(entry.request.expires_at).toLocaleString() : "none"}.</p>
            <p>Corroborating relationships: {entry.request.predicates.join(", ")}</p>
          </>}
          {entry.revoked_at && <p>Revoked by {entry.revoked_by} · {new Date(entry.revoked_at).toLocaleString()} · {entry.revocation_reason}</p>}
          {entry.origin === "custom" && entry.status !== "revoked" && <button disabled={busy} onClick={() => setRevoking(entry.policy_id)}>Revoke approval</button>}
          {revoking === entry.policy_id && <form onSubmit={(event) => {
            event.preventDefault(); const data = new FormData(event.currentTarget); setBusy(true); setError("");
            void request(`/sources/${entry.policy_id}/revoke`, { reviewer: data.get("reviewer"), reason: data.get("reason") })
              .then(async () => { setRevoking(null); setNotice("Approval revoked. New ingestion is blocked; retained evidence and approval history are preserved."); await load(); })
              .catch((cause) => setError(cause.message)).finally(() => setBusy(false));
          }}>
            <label>Revoked by<input name="reviewer" required maxLength={200} defaultValue="Local workspace operator" /></label>
            <label>Reason<input name="reason" required maxLength={1000} /></label>
            <button disabled={busy}>Confirm revocation</button><button type="button" onClick={() => setRevoking(null)}>Keep approval</button>
          </form>}
        </details>)}
      </div>;
    })}
    {runId && <>
      <p className="muted">After changing permissions, refresh evidence to create a new research preview. Existing evidence and database batches are not rewritten.</p>
      <button disabled={busy} onClick={() => {
        setBusy(true); setError("");
        void request<WorkbenchRun>(`/runs/${runId}/refresh-evidence`, {}).then((run) => window.location.assign(`/research?run=${run.run_id}`)).catch((cause) => { setError(cause.message); setBusy(false); });
      }}>Refresh evidence under current policies</button>

    </>}
    {approving && <ApprovalForm domain={approving} onClose={() => setApproving(null)} onSaved={() => {
      setApproving(null); setNotice("Custom approval saved. Refresh evidence before preparing database changes."); void load();
    }} />}
  </section>;
}

export function SourceSettings() {
  return <main className="workbench-screen">
    <PageBar section="Admin" title="Sources" />
    <div className="screen-scroll"><div className="screen-body">
      <div className="screen-intro"><div>
        <h1>Sources</h1>
        <p>Built-in and configured policies are maintained by the project. Custom approvals belong to this workspace and cannot override maintained restrictions.</p>
      </div></div>
      <SourcePolicies />
    </div></div>
  </main>;
}
