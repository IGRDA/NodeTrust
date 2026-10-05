import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import type {
  CountryRiskPolicy,
  QuerySearch,
  QuerySearchSearchMatch,
} from "../../../../packages/contracts-codegen/generated/typescript/index";
import type { WorkspaceDataSource } from "./dataSource";
import { KIND_ORDER } from "./kinds";
import { NodeIcon } from "./NodeIcon";
import { RegisterCompanySearch } from "../workbench/Registry";

interface SearchRailProps {
  readonly addedRefs: ReadonlySet<string>;
  readonly policy: CountryRiskPolicy | null;
  readonly source: WorkspaceDataSource;
  readonly onAdd: (entityRef: string) => void;
  readonly onSelect: (entityRef: string) => void;
  readonly selectedRef: string | null;
  readonly onResearch: (names: readonly string[]) => void;
}

type Status = "idle" | "searching" | "done" | "failed";

export function SearchRail({ addedRefs, policy, source, onAdd, onSelect, selectedRef, onResearch }: SearchRailProps) {
  // The jump palette hands a name over as `?q=`; it is searched exactly like a typed one.
  const [query, setQuery] = useState(() => new URLSearchParams(window.location.search).get("q") ?? "");
  const [result, setResult] = useState<QuerySearch | null>(null);
  const [status, setStatus] = useState<Status>("idle");
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set());
  const inFlight = useRef<AbortController | null>(null);

  const run = useCallback(
    async (text: string) => {
      inFlight.current?.abort();
      if (!text.trim()) {
        setResult(null);
        setStatus("idle");
        return;
      }
      const controller = new AbortController();
      inFlight.current = controller;
      setStatus("searching");
      try {
        setResult(await source.search(text, controller.signal));
        setStatus("done");
      } catch (error) {
        if ((error as Error).name === "AbortError") return;
        setStatus("failed");
      }
    },
    [source],
  );

  // Re-run when the temporal position changes to avoid stale results.
  useEffect(() => {
    void run(query);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source]);

  const submit = useCallback(
    (event: FormEvent) => {
      event.preventDefault();
      void run(query);
    },
    [query, run],
  );

  const grouped = useMemo(() => {
    const matches = result?.matches ?? [];
    const byKind = new Map<string, QuerySearchSearchMatch[]>();
    for (const match of matches) {
      const list = byKind.get(match.entity_type) ?? [];
      list.push(match);
      byKind.set(match.entity_type, list);
    }
    return KIND_ORDER.filter((kind) => byKind.has(kind)).map((kind) => ({
      kind,
      matches: byKind.get(kind) ?? [],
    }));
  }, [result]);

  const total = result?.kind_counts
    ? Object.values(result.kind_counts).reduce((sum, count) => sum + (count ?? 0), 0)
    : (result?.matches?.length ?? 0);

  const names = query
    .split(/[\n,]/)
    .map((name) => name.trim())
    .filter(Boolean);

  return (
    <aside className="rail" aria-label="Search">
      <form className="rail-search" onSubmit={submit}>
        <label htmlFor="workspace-search" className="visually-hidden">
          Search companies, people and addresses
        </label>
        <div className="rail-search-row">
          <span className="search-glyph" aria-hidden="true" />
          <input
            id="workspace-search"
            value={query}
            autoComplete="off"
            placeholder="Companies, people, addresses…"
            onChange={(event) => setQuery(event.target.value)}
          />
          <button type="submit">Search</button>
        </div>
        <span className="rail-search-hint muted">
          {status === "done" && result?.outcome !== "no_match"
            ? `${total} match${total === 1 ? "" : "es"} · exact names and aliases only`
            : "Exact names and aliases only"}
        </span>
      </form>

      <div className="rail-results-area">
        {status === "searching" ? <p className="rail-status" role="status">Searching…</p> : null}
        {status === "failed" ? (
          <p className="rail-status error" role="alert">Search is unavailable.</p>
        ) : null}

        {result?.outcome === "no_match" ? (
          <section className="rail-empty" role="status" data-testid="no-match">
            <h3>No match</h3>
            <p>
              Nothing in the corpus carries this name. No entity was invented and no weak match was
              substituted.
            </p>
            <button type="button" className="btn" onClick={() => onResearch(names)}>
              Research {names.length > 1 ? `${names.length} names` : "this name"}
            </button>
            <details>
              <summary>Or add it from the official company register</summary>
              <RegisterCompanySearch initialName={names[0] ?? ""} />
            </details>
          </section>
        ) : null}

        {grouped.map(({ kind, matches }) => {
          const isCollapsed = collapsed.has(kind);
          return (
            <section className="rail-group" key={kind} data-kind={kind}>
              <button
                type="button"
                className="rail-group-header"
                aria-expanded={!isCollapsed}
                onClick={() =>
                  setCollapsed((current) => {
                    const next = new Set(current);
                    if (next.has(kind)) next.delete(kind);
                    else next.add(kind);
                    return next;
                  })
                }
              >
                <span className="chevron" aria-hidden="true">{isCollapsed ? "▸" : "▾"}</span>
                <span className="rail-group-name">{kind}</span>
                <span className="rail-count" data-testid={`count-${kind}`}>
                  {result?.kind_counts?.[kind] ?? matches.length}
                </span>
              </button>
              {isCollapsed ? null : (
                <ul className="rail-results">
                  {matches.map((match) => (
                    <li key={`${match.entity_ref}-${match.evidence_id}`}>
                      <button
                        type="button"
                        className={`rail-result${selectedRef === match.entity_ref ? " selected" : ""}`}
                        onClick={() => onSelect(match.entity_ref)}
                      >
                        <span className={`glyph kind-${kind}`} aria-hidden="true">
                          <NodeIcon kind={kind} />
                        </span>
                        <span className="rail-result-body">
                          <span className="rail-result-name">{match.label}</span>
                          <span className="rail-result-meta">
                            {match.alias_type !== "legal_name" ? (
                              <em className="alias-type">
                                {match.alias_type.replace(/_/g, " ")}
                              </em>
                            ) : null}
                            {match.jurisdiction ? <span className={`risk-signal ${policy?.ratings.find(r => r.country_code === match.jurisdiction)?.level ?? "unrated"}`} title={`Country policy ${policy ? `v${policy.revision}` : "unavailable"}; not a sanctions finding`}>{match.jurisdiction} · {policy?.ratings.find(r => r.country_code === match.jurisdiction)?.level === "red" ? "High" : policy?.ratings.find(r => r.country_code === match.jurisdiction)?.level === "yellow" ? "Elevated" : "Unrated"}</span> : null}
                            {match.lei ? <span className="mono">{match.lei}</span> : null}
                          </span>
                        </span>
                        {match.designation_status === "designated" ? (
                          <span className="flag designated" title="Designated by a government authority">
                            Designated
                          </span>
                        ) : null}
                        {match.designation_status === "unresolved_candidate" ? (
                          <span className="flag candidate" title="Name overlap only; not confirmed">
                            Unresolved
                          </span>
                        ) : null}
                      </button>
                      <button
                        type="button"
                        className={`rail-add${addedRefs.has(match.entity_ref) ? " placed" : ""}`}
                        title={addedRefs.has(match.entity_ref) ? "Already on the canvas" : `Add ${match.label} to the canvas`}
                        aria-label={addedRefs.has(match.entity_ref) ? `Select ${match.label} on the canvas` : `Add ${match.label} to the canvas`}
                        onClick={() => addedRefs.has(match.entity_ref) ? onSelect(match.entity_ref) : onAdd(match.entity_ref)}
                      >
                        {addedRefs.has(match.entity_ref) ? "✓" : "+"}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          );
        })}
        {status === "done" && grouped.length > 0 ? (
          <div className="rail-hint">
            <p>Not finding someone? Nothing is invented or fuzzy-matched. Queue research instead.</p>
            <a
              className="btn"
              href={`/research?question=${encodeURIComponent(`Research ${names.join(", ")}: professional identity, roles, ownership, relationships, sanctions and official enforcement.`)}`}
            >
              Research a name
            </a>
          </div>
        ) : null}
      </div>
    </aside>
  );
}
