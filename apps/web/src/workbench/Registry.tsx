import { useEffect, useState } from "react";
import { request } from "./client";

interface RegisterCompany {
  readonly lei: string;
  readonly name: string | null;
  readonly jurisdiction: string | null;
  readonly entity_status: string | null;
  readonly registration_status: string | null;
}

interface CommandReceipt {
  readonly command_id: string;
  readonly status: "queued" | "committed" | "failed";
  readonly error?: string | null;
  readonly result?: { commit?: Record<string, unknown> } | null;
}

/** Poll the Committer's receipt for a queued register command until it is final. */
function useCommand(commandId: string | null): CommandReceipt | null {
  const [receipt, setReceipt] = useState<CommandReceipt | null>(null);
  useEffect(() => {
    if (commandId === null) return undefined;
    let live = true;
    setReceipt({ command_id: commandId, status: "queued" });
    const timer = window.setInterval(() => {
      void request<CommandReceipt>(`/registry/commands/${commandId}`)
        .then((value) => {
          if (!live) return;
          setReceipt(value);
          if (value.status !== "queued") window.clearInterval(timer);
        })
        .catch(() => undefined);
    }, 1500);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [commandId]);
  return receipt;
}

function ReceiptNote({ receipt, done }: { receipt: CommandReceipt | null; done: string }) {
  if (receipt === null) return null;
  if (receipt.status === "queued") return <p className="muted" role="status">Committing…</p>;
  if (receipt.status === "failed") return <p className="notice error" role="alert">{receipt.error ?? "Not added"}</p>;
  return <p className="notice" role="status">{done}</p>;
}

/** Find a company in GLEIF and add it (optionally with its registered subsidiaries). */
export function RegisterCompanySearch({ initialName = "" }: { initialName?: string }) {
  const [name, setName] = useState(initialName);
  const [results, setResults] = useState<RegisterCompany[] | null>(null);
  const [children, setChildren] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [commandId, setCommandId] = useState<string | null>(null);
  const [added, setAdded] = useState("");
  const receipt = useCommand(commandId);

  async function search() {
    setBusy(true);
    setError("");
    try {
      const value = await request<{ companies: RegisterCompany[] }>(
        `/registry/companies?name=${encodeURIComponent(name.trim())}`,
      );
      setResults(value.companies);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Register search failed");
    } finally {
      setBusy(false);
    }
  }

  async function add(company: RegisterCompany) {
    setBusy(true);
    setError("");
    try {
      const value = await request<{ command_id: string }>("/registry/companies", {
        leis: [company.lei],
        include_children: children,
      });
      setAdded(company.name ?? company.lei);
      setCommandId(value.command_id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not add the company");
    } finally {
      setBusy(false);
    }
  }

  const commit = receipt?.result?.commit;
  return (
    <div className="registry-tool">
      <strong>Add a company from the official register</strong>
      <p className="muted">
        GLEIF, the global LEI register: legal name, identifiers and official parent links. Research
        can then link facts to it.
      </p>
      <form
        className="registry-search"
        onSubmit={(event) => {
          event.preventDefault();
          void search();
        }}
      >
        <input
          aria-label="Company name"
          value={name}
          placeholder="e.g. Industria de Diseño Textil"
          onChange={(event) => setName(event.target.value)}
        />
        <button disabled={busy || name.trim().length < 2}>Search register</button>
      </form>
      <label className="checkbox-row">
        <input type="checkbox" checked={children} onChange={(event) => setChildren(event.target.checked)} />
        Also add its registered subsidiaries
      </label>
      {error && <p className="notice error" role="alert">{error}</p>}
      {results !== null && results.length === 0 && (
        <p className="muted">No company with that name in GLEIF. Try the legal name.</p>
      )}
      {results !== null && results.length > 0 && (
        <ul className="registry-results">
          {results.map((company) => (
            <li key={company.lei}>
              <span>
                <strong>{company.name ?? company.lei}</strong>
                <small className="mono">
                  {company.lei} · {company.jurisdiction ?? "—"} · {company.registration_status ?? "—"}
                </small>
              </span>
              <button
                disabled={busy || company.registration_status === "DUPLICATE" || commandId !== null}
                onClick={() => void add(company)}
              >
                Add
              </button>
            </li>
          ))}
        </ul>
      )}
      <ReceiptNote
        receipt={receipt}
        done={`Added ${added}${commit ? ` · ${String(commit["new_entities"] ?? 0)} new companies, ${String(commit["new_facts"] ?? 0)} new facts` : ""}. Search for it in Explore.`}
      />
    </div>
  );
}

interface Finding {
  readonly url: string;
  readonly quote: string;
  readonly ingestion_eligible: boolean;
}

interface EntityMatch {
  readonly entity_ref: string;
  readonly label: string;
  readonly entity_type: string;
  readonly jurisdiction?: string | null;
}

/** Record a brand (e.g. Zara) as a trade name of its owner, evidenced by a finding's quote. */
export function TradeNameForm({ runId, findings }: { runId: string; findings: readonly Finding[] }) {
  const eligible = findings.filter((finding) => finding.ingestion_eligible);
  const [finding, setFinding] = useState(0);
  const [text, setText] = useState("");
  const [owner, setOwner] = useState("");
  const [matches, setMatches] = useState<EntityMatch[]>([]);
  const [entity, setEntity] = useState<EntityMatch | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [commandId, setCommandId] = useState<string | null>(null);
  const receipt = useCommand(commandId);
  const chosen = eligible[finding];

  async function findOwner() {
    const now = new Date().toISOString();
    const response = await fetch(
      `/api/v1/search?q=${encodeURIComponent(owner.trim())}&world_as_of=${now}&belief_as_of=${now}`,
    );
    const data = (await response.json()) as { matches?: EntityMatch[] };
    setMatches((data.matches ?? []).filter((match) => match.entity_type === "Company"));
  }

  async function submit() {
    if (!chosen || !entity) return;
    setBusy(true);
    setError("");
    try {
      const value = await request<{ command_id: string }>("/registry/trade-names", {
        run_id: runId,
        url: chosen.url,
        quote: chosen.quote,
        entity_ref: entity.entity_ref,
        text: text.trim(),
      });
      setCommandId(value.command_id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not record the trade name");
    } finally {
      setBusy(false);
    }
  }

  if (eligible.length === 0) return null;
  const quoteHasName = text.trim() !== "" && chosen?.quote.includes(text.trim());
  return (
    <div className="registry-tool">
      <strong>Record a brand as a company’s trade name</strong>
      <p className="muted">
        For brands without their own legal entity (e.g. Zara → Inditex). The finding’s quote is kept as
        evidence and must contain the brand name exactly.
      </p>
      {eligible.length > 1 && (
        <label>
          Evidence
          <select value={finding} onChange={(event) => setFinding(Number(event.target.value))}>
            {eligible.map((item, index) => (
              <option key={`${item.url}-${index}`} value={index}>
                {item.quote.slice(0, 90)}
              </option>
            ))}
          </select>
        </label>
      )}
      {chosen && <q className="registry-quote">{chosen.quote}</q>}
      <label>
        Trade name
        <input value={text} maxLength={200} placeholder="Zara" onChange={(event) => setText(event.target.value)} />
      </label>
      {text.trim() !== "" && !quoteHasName && (
        <p className="notice error">The quote does not contain “{text.trim()}”.</p>
      )}
      <form
        className="registry-search"
        onSubmit={(event) => {
          event.preventDefault();
          void findOwner();
        }}
      >
        <input
          aria-label="Owning company"
          value={owner}
          placeholder="Owning company in the database, e.g. Industria de Diseño Textil"
          onChange={(event) => {
            setOwner(event.target.value);
            setEntity(null);
          }}
        />
        <button disabled={owner.trim().length < 2}>Find</button>
      </form>
      {matches.length > 0 && entity === null && (
        <ul className="registry-results">
          {matches.map((match) => (
            <li key={match.entity_ref}>
              <span>
                <strong>{match.label}</strong>
                <small>{match.jurisdiction ?? ""}</small>
              </span>
              <button type="button" onClick={() => setEntity(match)}>
                Choose
              </button>
            </li>
          ))}
        </ul>
      )}
      {entity && (
        <p className="muted">
          Owner: <strong>{entity.label}</strong>{" "}
          <button type="button" className="link-button" onClick={() => setEntity(null)}>
            change
          </button>
        </p>
      )}
      {error && <p className="notice error" role="alert">{error}</p>}
      <button
        className="primary"
        disabled={busy || !entity || !quoteHasName || commandId !== null}
        onClick={() => void submit()}
      >
        Record “{text.trim() || "…"}” as a trade name
      </button>
      <ReceiptNote
        receipt={receipt}
        done={`Recorded “${text.trim()}” as a trade name of ${entity?.label ?? "the company"}. Searching “${text.trim()}” now finds it.`}
      />
    </div>
  );
}
