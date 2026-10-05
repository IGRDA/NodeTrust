import { useCallback, useEffect, useState } from "react";

import {
  fetchAcceptedFactExplanation,
  fetchEvidenceContent,
  fetchProfile,
  type CitationChain,
  type QueryProfile,
  type QueryProfileAcceptedFact,
  type QueryProfileExplicitUnknown,
  type ProfileWithExposure,
} from "../api/client";
import {
  CitationDrawer,
  type EvidenceDocument,
} from "../components/CitationDrawer";
import { CoveragePanel } from "../components/CoveragePanel";
import { ExposureBand } from "../components/ExposureBand";

interface ProfilePageProps {
  readonly entityRef: string | null;
  readonly asOf: string | null;
}

function factVersionKey(factId: string, version: number): string {
  return `${factId}:${version}`;
}

function unreferencedCitationMessage(
  entry: QueryProfileAcceptedFact,
  chain: CitationChain,
): string {
  return `Citation chain ${chain.citation_chain_id} is not referenced by accepted fact ${entry.fact.fact_id}.`;
}

function validateExplanation(
  entry: QueryProfileAcceptedFact,
  chain: CitationChain,
): void {
  if (!entry.citation_chain_refs.includes(chain.citation_chain_id)) {
    throw new Error(unreferencedCitationMessage(entry, chain));
  }
  if (
    chain.fact.fact_id !== entry.fact.fact_id
    || chain.fact.version_no !== entry.fact.version_no
    || chain.assertion.fact_id !== entry.fact.fact_id
    || chain.assertion.fact_version_no !== entry.fact.version_no
  ) {
    throw new Error(
      `Fact explanation does not match accepted fact ${entry.fact.fact_id} version ${entry.fact.version_no}.`,
    );
  }
}

function formatConfidence(confidence: number | null | undefined): string {
  return confidence === null || confidence === undefined
    ? "Unknown"
    : `${Math.round(confidence * 100)}%`;
}

function Unknowns({ unknowns }: { readonly unknowns: readonly QueryProfileExplicitUnknown[] }) {
  if (unknowns.length === 0) {
    return null;
  }

  return (
    <section className="panel">
      <p className="eyebrow">Explicit uncertainty</p>
      <h2>Known unknowns</h2>
      <div className="unknown-list">
        {unknowns.map((unknown) => {
          const label = unknown.field === "ownership.percentage"
            ? "Unknown ownership percentage"
            : `Unknown ${unknown.field}`;
          return (
            <section className="unknown" role="group" aria-label={label} key={unknown.field}>
              <span className="unknown-pill">Unknown</span>
              <div>
                <h3>{unknown.field}</h3>
                <p>{unknown.reason}</p>
              </div>
            </section>
          );
        })}
      </div>
    </section>
  );
}

export function ProfilePage({ entityRef, asOf }: ProfilePageProps) {
  const [profile, setProfile] = useState<ProfileWithExposure | null>(null);
  const [chains, setChains] = useState<ReadonlyMap<string, CitationChain>>(new Map());
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selectedChain, setSelectedChain] = useState<CitationChain | null>(null);
  const [evidence, setEvidence] = useState<EvidenceDocument | null>(null);
  const [evidenceError, setEvidenceError] = useState<string | null>(null);

  useEffect(() => {
    if (entityRef === null) {
      return;
    }

    const controller = new AbortController();
    const load = async () => {
      try {
        const result = await fetchProfile(entityRef, asOf, controller.signal);
        const resolved = await Promise.all(
          (result.accepted_facts ?? []).map(async (entry) => {
            const chain = await fetchAcceptedFactExplanation(
              entry.fact.fact_id,
              entry.fact.version_no,
              controller.signal,
            );
            validateExplanation(entry, chain);
            return [
              factVersionKey(entry.fact.fact_id, entry.fact.version_no),
              chain,
            ] as const;
          }),
        );
        setProfile(result);
        setChains(new Map(resolved));
      } catch (error: unknown) {
        if (error instanceof DOMException && error.name === "AbortError") {
          return;
        }
        setLoadError(error instanceof Error ? error.message : "Unable to load the profile");
      }
    };
    void load();
    return () => controller.abort();
  }, [entityRef, asOf]);

  const explain = useCallback(async (
    entry: QueryProfileAcceptedFact,
    chain: CitationChain,
  ) => {
    setSelectedChain(chain);
    setEvidence(null);
    setEvidenceError(null);
    if (!entry.citation_chain_refs.includes(chain.citation_chain_id)) {
      setEvidenceError(unreferencedCitationMessage(entry, chain));
      return;
    }
    const span = chain.evidence_spans.find(
      (candidate) => candidate.verdict === "entailed"
        && entry.fact.evidence_ids.includes(candidate.evidence_id),
    );
    if (span === undefined) {
      setEvidenceError("This citation has no retained evidence span.");
      return;
    }
    try {
      const text = await fetchEvidenceContent(
        entry.fact.fact_id,
        entry.fact.version_no,
        span.evidence_id,
      );
      setEvidence({ chain, span, text });
    } catch (error: unknown) {
      setEvidenceError(error instanceof Error ? error.message : "Unable to load retained evidence");
    }
  }, []);

  const closeDrawer = useCallback(() => {
    setSelectedChain(null);
    setEvidence(null);
    setEvidenceError(null);
  }, []);

  if (entityRef === null) {
    return (
      <main className="shell empty-state">
        <p className="brand">NODETRUST</p>
        <h1>Company profile</h1>
        <p>Choose an entity and an as-of timestamp to inspect accepted knowledge.</p>
      </main>
    );
  }

  return (
    <>
      <main className="shell">
        <nav className="topbar" aria-label="Primary">
          <a className="brand" href="/">NODETRUST</a>
          <span>Knowledge ledger</span>
          <span className="environment">As-of view</span>
        </nav>

        <header className="profile-header">
          <div>
            <p className="eyebrow">Entity intelligence</p>
            <h1>Company profile</h1>
            <p className="entity-id">{entityRef}</p>
          </div>
          <div className="as-of-card">
            <span>Knowledge at</span>
            <strong>{asOf ?? "Current view"}</strong>
          </div>
        </header>

        {loadError === null ? null : <p className="error" role="alert">{loadError}</p>}
        {profile === null && loadError === null ? (
          <p className="loading" role="status">Loading profile…</p>
        ) : null}

        {profile === null ? null : (
          <div className="profile-grid">
            <section className="panel facts-panel">
              <div className="panel-heading">
                <div>
                  <p className="eyebrow">Accepted knowledge</p>
                  <h2>Material facts</h2>
                </div>
                <span className="fact-count">{(profile.accepted_facts ?? []).length}</span>
              </div>

              <div className="fact-list">
                {(profile.accepted_facts ?? []).map((entry) => {
                  const chain = chains.get(
                    factVersionKey(entry.fact.fact_id, entry.fact.version_no),
                  );
                  if (chain === undefined) {
                    return (
                      <p className="loading" role="status" key={entry.fact.fact_id}>
                        Resolving citation…
                      </p>
                    );
                  }
                  const statement = chain.assertion.text;
                  return (
                    <article
                      className="fact-card"
                      aria-label={`Accepted fact: ${statement}`}
                      key={`${entry.fact.fact_id}:${entry.fact.version_no}`}
                    >
                      <div className="fact-topline">
                        <span className="accepted-pill">Accepted</span>
                        <span>Confidence {formatConfidence(entry.fact.confidence)}</span>
                      </div>
                      <h3>{statement}</h3>
                      <dl className="temporal-context">
                        <div>
                          <dt>Valid from{" "}</dt>
                          <dd>{entry.fact.valid_from ?? "Unknown"}</dd>
                        </div>
                        <div>
                          <dt>Recorded from{" "}</dt>
                          <dd>{entry.fact.recorded_from}</dd>
                        </div>
                      </dl>
                      <button
                        className="primary-button"
                        type="button"
                        onClick={() => void explain(entry, chain)}
                      >
                        Explain this fact
                      </button>
                    </article>
                  );
                })}
              </div>
            </section>

            <div className="side-column">
              {profile.exposure == null ? null : (
                <ExposureBand
                  exposure={profile.exposure}
                  onOpenPath={() => {
                    window.history.pushState(
                      {},
                      "",
                      `/path/${encodeURIComponent(entityRef)}`,
                    );
                    window.dispatchEvent(new PopStateEvent("popstate"));
                  }}
                />
              )}
              <Unknowns unknowns={profile.unknowns ?? []} />
              <CoveragePanel
                checked={profile.coverage?.sources_checked ?? []}
                overdue={profile.coverage?.sources_overdue ?? []}
                unresolved={profile.coverage?.unresolved ?? []}
              />
            </div>
          </div>
        )}
      </main>

      <CitationDrawer
        evidence={evidence}
        loading={selectedChain}
        error={evidenceError}
        onClose={closeDrawer}
      />
    </>
  );
}
