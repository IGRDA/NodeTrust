import { readJsonResponse } from "../api/http";
import { useEffect, useState } from "react";
import { useDismiss } from "../shell/useDismiss";
import type { CountryRiskPolicy, EntityIntelligence } from "../../../../packages/contracts-codegen/generated/typescript/index";
import type { WorkspaceDataSource } from "./dataSource";

export async function loadPolicy(revision?: number | null): Promise<CountryRiskPolicy> {
  const response = await fetch(`/api/v1/country-risk-policy${revision ? `?revision=${revision}` : ""}`);
  if (!response.ok) throw new Error("Country policy unavailable");
  return readJsonResponse<CountryRiskPolicy>(response);
}

export function CountryPolicyEditor({ policy, onChange }: {
  policy: CountryRiskPolicy | null; onChange: (policy: CountryRiskPolicy) => void;
}) {
  const [draft, setDraft] = useState<CountryRiskPolicy | null>(policy);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const ref = useDismiss();
  useEffect(() => setDraft(policy), [policy]);
  const update = (index: number, change: Partial<CountryRiskPolicy["ratings"][number]>) =>
    draft && setDraft({ ...draft, ratings: draft.ratings.map((r, i) => i === index ? { ...r, ...change } : r) });
  return <details ref={ref} className="popover country-policy" onToggle={event => { if (!event.currentTarget.open) setEditing(false); }}><summary>Country policy {policy ? `· v${policy.revision}` : "unavailable"}</summary>
    <div className="popover-panel policy-editor">
      <div className="popover-title">
        <strong>Country risk policy</strong>
        <span>Your analyst ratings. These are separate from official sanctions findings.</span>
      </div>
      {policy && !editing && <>
        <span className="muted">Revision {policy.revision}</span>
        <div className="policy-ratings">
          {policy.ratings.map(rating => <div className="policy-rating" key={rating.country_code}>
            <span className="mono">{rating.country_code}</span>
            <span>{new Intl.DisplayNames(["en"], { type: "region" }).of(rating.country_code) ?? rating.country_code}</span>
            <span className={`pill ${rating.level === "red" ? "red" : rating.level === "yellow" ? "amber" : "neutral"}`} title={rating.reason}>{rating.level === "red" ? "High" : rating.level === "yellow" ? "Elevated" : "Unrated"}</span>
          </div>)}
        </div>
        <button className="btn" style={{ alignSelf: "flex-start" }} onClick={() => { setDraft(policy); setEditing(true); }}>Edit policy…</button>
      </>}
      {!draft ? <button className="btn" onClick={() => void loadPolicy().then(onChange).catch(() => setError("Country policy unavailable"))}>Retry</button> : editing && <form className="policy-form" onSubmit={async e => {
        e.preventDefault(); setBusy(true); setError("");
        try {
          const response = await fetch("/api/v1/country-risk-policy", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(draft) });
          if (!response.ok) throw new Error(response.status === 409 ? "Policy changed or contains duplicate countries. Reload and check your ratings." : "Policy could not be saved.");
          onChange(await readJsonResponse<CountryRiskPolicy>(response));
        } catch (cause) { setError(cause instanceof Error ? cause.message : "Policy could not be saved."); }
        finally { setBusy(false); }
      }}>
        {draft.ratings.map((rating, index) => <div className="policy-row" key={index}>
          <input aria-label={`Country code ${index + 1}`} className="mono" required pattern="[A-Z]{2}" maxLength={2} value={rating.country_code} placeholder="ISO" onChange={e => update(index, { country_code: e.target.value.toUpperCase() })} />
          <select aria-label={`Country rating ${index + 1}`} value={rating.level} onChange={e => update(index, { level: e.target.value as typeof rating.level })}>
            <option value="yellow">Yellow · elevated</option><option value="red">Red · high</option><option value="unrated">Unrated</option>
          </select>
          <input aria-label={`Rating reason ${index + 1}`} required maxLength={1000} value={rating.reason} placeholder="Reason" onChange={e => update(index, { reason: e.target.value })} />
          <button type="button" className="btn ghost" aria-label={`Remove country ${index + 1}`} title="Remove" onClick={() => setDraft({ ...draft, ratings: draft.ratings.filter((_, i) => i !== index) })}>×</button>
        </div>)}
        <div className="policy-actions">
          <button type="button" className="btn" onClick={() => setDraft({ ...draft, ratings: [...draft.ratings, { country_code: "", level: "unrated", reason: "" }] })}>Add country</button>
          <button type="button" className="btn" onClick={() => void loadPolicy().then(onChange).catch(() => setError("Country policy unavailable"))}>Load latest</button>
          <button className="btn primary" disabled={busy} style={{ marginLeft: "auto" }}>Save new revision</button>
        </div>
      </form>}
      {error && <p className="notice error" role="alert">{error}</p>}
    </div>
  </details>;
}

export function CountrySignals({ source, entityRef, onEvidence, onAdd }: {
  source: WorkspaceDataSource; entityRef: string; onEvidence: (id: string) => void; onAdd: (id: string) => void;
}) {
  const [data, setData] = useState<EntityIntelligence | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController(); setData(null); setError("");
    void source.intelligence(entityRef, controller.signal).then(setData).catch(e => { if (e.name !== "AbortError") setError("Country connections unavailable."); });
    return () => controller.abort();
  }, [source, entityRef]);
  return <section className="country-signals" aria-label="Country connections">
    <h3>Country connections</h3>
    {error ? <p role="status">{error}</p> : !data ? <p>Loading country connections…</p> : <>
      <p className="muted">User policy v{data.policy_revision} · no country rating is a sanctions finding.</p>
      {data.signals.length === 0 && <p>No evidenced country connection recorded.</p>}
      {(["direct", "indirect"] as const).map(connection => <div key={connection}>
        {data.signals.filter(s => s.connection === connection).map((s, i) => <details key={`${s.country_code}-${s.via_entity_ref}-${i}`}>
          <summary><span className={`risk-signal ${s.level}`}>{s.country_code} · {s.level === "red" ? "High" : s.level === "yellow" ? "Elevated" : "Unrated"}</span> {connection} · {s.basis}</summary>
          <p>{s.reason}</p>
          {connection === "indirect" && <button onClick={() => onAdd(s.via_entity_ref)}>Show connected entity</button>}
          <p>{s.fact_ids.length} recorded relationship{ s.fact_ids.length === 1 ? "" : "s" } in this path.</p>
          {s.evidence_ids.map((id, index) => <button className="evidence-link" key={id} onClick={() => onEvidence(id)}>Evidence {index + 1}</button>)}
        </details>)}
      </div>)}
      <small>{data.coverage_notice}</small>
    </>}
  </section>;
}
