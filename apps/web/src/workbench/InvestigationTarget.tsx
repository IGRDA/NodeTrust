import { useState } from "react";
import { request } from "./client";

export interface InvestigationTarget {
  readonly entity_ref: string;
  readonly label: string;
  readonly lei: string;
}

interface RegisterCompany {
  readonly lei: string;
  readonly name: string | null;
  readonly jurisdiction: string | null;
  readonly registration_status: string | null;
}

async function committed(commandId: string): Promise<void> {
  for (let attempt = 0; attempt < 60; attempt++) {
    const status = await request<{ status: string; error?: string | null }>(
      `/registry/commands/${commandId}`,
    );
    if (status.status === "committed") return;
    if (status.status === "failed") throw new Error(status.error ?? "The company could not be added");
    await new Promise((resolve) => window.setTimeout(resolve, 1500));
  }
  throw new Error("The committer did not answer; check that ingestion is running");
}

/**
 * The company an investigation is about. Chosen from the official register (GLEIF) and added to
 * the database if needed, so research findings that name it can be linked to it.
 */
export function TargetPicker({
  target,
  onChange,
}: {
  target: InvestigationTarget | null;
  onChange: (target: InvestigationTarget | null) => void;
}) {
  const [name, setName] = useState("");
  const [results, setResults] = useState<RegisterCompany[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");

  async function search() {
    setBusy("search");
    setError("");
    try {
      const value = await request<{ companies: RegisterCompany[] }>(
        `/registry/companies?name=${encodeURIComponent(name.trim())}`,
      );
      setResults(value.companies.slice(0, 5));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Register search failed");
    } finally {
      setBusy(null);
    }
  }

  async function choose(company: RegisterCompany) {
    setBusy(company.lei);
    setError("");
    try {
      // Adding is idempotent: a company already in the database is simply confirmed.
      const queued = await request<{ command_id: string; entity_refs: Record<string, string> }>(
        "/registry/companies",
        { leis: [company.lei], include_children: false },
      );
      await committed(queued.command_id);
      const entity = queued.entity_refs[company.lei];
      if (!entity) throw new Error("The register did not return this company");
      onChange({ entity_ref: entity, label: company.name ?? company.lei, lei: company.lei });
      setResults(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not use this company");
    } finally {
      setBusy(null);
    }
  }

  if (target) {
    return (
      <div className="target-picker chosen">
        <span>
          <span className="overline">Target company</span>
          <strong>{target.label}</strong>
          <small className="mono">LEI {target.lei}</small>
        </span>
        <button type="button" onClick={() => onChange(null)}>
          Change
        </button>
      </div>
    );
  }
  return (
    <div className="target-picker">
      <span className="overline">Target company (optional)</span>
      <p className="muted">
        Pick the company from the official register so findings about it can be added to the database.
      </p>
      <div className="registry-search">
        <input
          aria-label="Target company name"
          value={name}
          placeholder="e.g. Mercadona, Telefonica, Banco Bilbao Vizcaya Argentaria"
          onChange={(event) => setName(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              void search();
            }
          }}
        />
        <button type="button" disabled={busy !== null || name.trim().length < 2} onClick={() => void search()}>
          Find in register
        </button>
      </div>
      {error && <p className="notice error" role="alert">{error}</p>}
      {results !== null && results.length === 0 && (
        <p className="muted">Not in GLEIF under that name; try its legal name, or research without a target.</p>
      )}
      {results !== null && results.length > 0 && (
        <ul className="registry-results">
          {results.map((company) => (
            <li key={company.lei}>
              <span>
                <strong>{company.name ?? company.lei}</strong>
                <small className="mono">
                  {company.jurisdiction ?? "—"} · LEI {company.lei} · {company.registration_status ?? "—"}
                </small>
              </span>
              <button type="button" disabled={busy !== null} onClick={() => void choose(company)}>
                {busy === company.lei ? "Adding…" : "Use as target"}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
