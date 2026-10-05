import { useEffect, useRef, useState } from "react";
import type { SourcePolicyEntry } from "../../../../packages/contracts-codegen/generated/typescript/index";
import { request, startRun } from "./client";
import { researchPayload, type ResearchSettings } from "./ResearchSettings";
import { approveDomains, savedReviewer } from "./SourcePolicies";

function hostOf(url: string): string | null {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.hostname : null;
  } catch {
    return null;
  }
}

/**
 * Evidence the analyst already found: read exactly these pages (no web search), optionally
 * approving their websites first, and produce a proposal to review and add to the database.
 */
export function AddFromLink({ settings, onClose }: { settings: ResearchSettings; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);
  const [links, setLinks] = useState("");
  const [claim, setClaim] = useState("");
  const [approve, setApprove] = useState(true);
  const [reviewer, setReviewer] = useState(savedReviewer);
  const [policies, setPolicies] = useState<SourcePolicyEntry[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    void request<SourcePolicyEntry[]>("/sources").then(setPolicies).catch(() => setPolicies([]));
  }, []);

  const urls = [...new Set(links.split(/\s+/).map((item) => item.trim()).filter(Boolean))];
  const invalid = urls.filter((url) => hostOf(url) === null);
  const hosts = [...new Set(urls.map(hostOf).filter((host): host is string => host !== null))];
  const approved = (host: string) =>
    policies.some((entry) => entry.domain === host && (entry.origin !== "custom" || entry.status === "active"));
  const unapproved = hosts.filter((host) => !approved(host));

  async function submit() {
    setBusy(true);
    setError("");
    try {
      if (approve && unapproved.length > 0) {
        const failed = await approveDomains(unapproved, reviewer);
        if (failed.length === unapproved.length) throw new Error(failed.join("; "));
      }
      const run = await startRun({
        ...researchPayload(settings),
        question: claim.trim(),
        source_mode: "urls",
        urls,
        strategy: "focused",
        max_documents: Math.min(Math.max(urls.length, 1), 20),
        output_mode: "preview",
        workflow: "research",
        idempotency_key: crypto.randomUUID(),
        parent_run_id: null,
        conversation_id: crypto.randomUUID(),
      });
      window.location.assign(`/research?run=${run.run_id}`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not start");
      setBusy(false);
    }
  }

  return (
    <dialog ref={dialog} aria-label="Add from a link" className="source-modal" onCancel={(event) => { event.preventDefault(); if (!busy) onClose(); }}>
      <form className="source-policy-form add-from-link" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
        <h3>Add from a link</h3>
        <p className="muted">
          Reads only the pages you paste — no web search — and prepares what they support for you to
          review and add to the database.
        </p>
        <label>
          Links · one per line
          <textarea required rows={3} value={links} onChange={(event) => setLinks(event.target.value)} placeholder="https://www.inditex.com/…" />
        </label>
        {invalid.length > 0 && <p className="notice error">Not a web address: {invalid.join(", ")}</p>}
        <label>
          What do these pages show?
          <textarea required rows={2} maxLength={2000} value={claim} onChange={(event) => setClaim(event.target.value)} placeholder="Inditex owns Zara; who runs Inditex; its main shareholders…" />
        </label>
        {unapproved.length > 0 && (
          <div className="quick-approval">
            <label className="checkbox-row">
              <input type="checkbox" checked={approve} onChange={(event) => setApprove(event.target.checked)} />
              Approve {unapproved.join(", ")} as {unapproved.length === 1 ? "a source" : "sources"} for database evidence
            </label>
            {approve && (
              <label>
                Reviewed by
                <input value={reviewer} maxLength={200} onChange={(event) => setReviewer(event.target.value)} />
              </label>
            )}
            {!approve && <p className="muted">Without approval the pages can be previewed but not added to the database.</p>}
          </div>
        )}
        {error && <p className="notice error" role="alert">{error}</p>}
        <div className="action-row">
          <button type="button" disabled={busy} onClick={onClose}>Cancel</button>
          <button className="primary" disabled={busy || urls.length === 0 || invalid.length > 0 || !claim.trim() || (approve && unapproved.length > 0 && !reviewer.trim())}>
            {busy ? "Starting…" : "Read these pages"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
