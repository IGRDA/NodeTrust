import { useEffect, useState } from "react";

import { fetchPath, type QueryPathResult } from "../api/client";

interface PathPageProps {
  readonly sourceEntityRef: string | null;
  readonly targetEntityRef: string | null;
  readonly asOf: string;
}

export function PathPage({ sourceEntityRef, targetEntityRef, asOf }: PathPageProps) {
  const [path, setPath] = useState<QueryPathResult | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    if (sourceEntityRef === null || targetEntityRef === null) {
      return;
    }
    const controller = new AbortController();
    void fetchPath(sourceEntityRef, targetEntityRef, asOf, controller.signal)
      .then(setPath)
      .catch((error: unknown) => {
        if (!(error instanceof DOMException && error.name === "AbortError")) {
          setLoadError(error instanceof Error ? error.message : "Unable to load path");
        }
      });
    return () => controller.abort();
  }, [sourceEntityRef, targetEntityRef, asOf]);

  if (sourceEntityRef === null || targetEntityRef === null) {
    return <main className="shell empty-state"><p>Choose both endpoints to inspect a path.</p></main>;
  }
  return (
    <main className="shell">
      <nav className="topbar" aria-label="Primary"><a className="brand" href="/">NODETRUST</a><span>Path evidence</span></nav>
      <header className="profile-header"><div><p className="eyebrow">Derived relationship</p><h1>Evidence path</h1></div></header>
      {loadError === null ? null : <p className="error" role="alert">{loadError}</p>}
      {path === null && loadError === null ? <p className="loading" role="status">Loading path…</p> : null}
      {path === null ? null : (
        <section className="panel" data-testid="path-graph">
          {/* FR-115 defect 3: PATH serves `outcome`, `ordered_hops` and `exposure_derivation`.
              The previous markup read `status`/`lower`/`upper`/`paths`, which is why this page
              rendered NaN% against the real API. */}
          <p className="exposure-status">
            {path.outcome === "determinate" ? "Determinate" : "Indeterminate"} exposure{" "}
            {path.exposure_derivation === undefined
              ? "unknown"
              : `${Math.round(path.exposure_derivation.lower * 100)}%—${Math.round(
                  path.exposure_derivation.upper * 100,
                )}%`}
          </p>
          <ol className="path-edges">
            {path.ordered_hops.map((hop, index) => (
              <li key={`${hop.predicate}-${index}`}>
                {hop.predicate} ({hop.direction})
                {/* One chain per hop, not a list of identifiers. */}
                <code>{hop.citation_chain.citation_chain_id}</code>
              </li>
            ))}
          </ol>
          <p data-testid="weakest-hop">
            Weakest hop:{" "}
            {path.weakest_hop === null || path.weakest_hop === undefined
              ? "Unknown"
              : (path.ordered_hops[path.weakest_hop]?.predicate ?? `hop ${path.weakest_hop}`)}
          </p>
        </section>
      )}
    </main>
  );
}
