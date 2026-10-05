import { useCallback, useEffect, useRef, useState } from "react";

import {
  fetchAcceptedFactExplanation,
  fetchDelta,
  fetchEvidenceContent,
  type CitationChain,
  type CitationChainEvidenceSpan,
  type QueryDeltaChangeBase,
  type QueryDeltaResult,
} from "../api/client";
import { ChangeCard, labelWords } from "../components/ChangeCard";
import {
  CitationDrawer,
  type EvidenceDocument,
} from "../components/CitationDrawer";
import { CoveragePanel } from "../components/CoveragePanel";

interface DeltaPageProps {
  readonly entityRef: string | null;
  readonly from: string | null;
  readonly to: string | null;
  readonly temporalView: "world" | "belief" | null;
}

interface EvidenceRequest {
  readonly change: QueryDeltaChangeBase;
  readonly factId: string;
  readonly evidenceId: string;
}

function citedVersion(change: QueryDeltaChangeBase, factId: string): number | null {
  if (change.fact_after?.fact_id === factId) {
    return change.fact_after.version_no;
  }
  if (change.fact_before?.fact_id === factId) {
    return change.fact_before.version_no;
  }
  return null;
}

function validatedCitedSpan(
  chain: CitationChain,
  factId: string,
  version: number,
  evidenceId: string,
): CitationChainEvidenceSpan | null {
  if (
    chain.fact.fact_id !== factId
    || chain.fact.version_no !== version
    || chain.assertion.fact_id !== factId
    || chain.assertion.fact_version_no !== version
    || chain.decision.fact_id !== factId
    || chain.decision.fact_version_no !== version
    || chain.fact.decision_id !== chain.decision.decision_id
    || chain.fact.run_id !== chain.run.run_id
    || chain.decision.claim_id !== chain.claim.claim_id
    || chain.decision.run_id !== chain.run.run_id
    || chain.claim.run_id !== chain.run.run_id
    || chain.decision.disposition !== "accept"
    || !chain.fact.evidence_ids.includes(evidenceId)
    || !chain.claim.evidence_ids.includes(evidenceId)
  ) {
    return null;
  }

  const matchingSpans = chain.evidence_spans.filter(
    (candidate) => candidate.evidence_id === evidenceId
      && candidate.verdict === "entailed",
  );
  const span = matchingSpans[0];
  if (span === undefined || matchingSpans.length !== 1) {
    return null;
  }
  const documentVersion = chain.document_versions.find(
    (candidate) => candidate.document_version_id === span.document_version_id,
  );
  if (
    documentVersion === undefined
    || !chain.sources.some(
      (candidate) => candidate.source_id === documentVersion.source_id,
    )
  ) {
    return null;
  }
  return span;
}

export function DeltaPage({ entityRef, from, to, temporalView }: DeltaPageProps) {
  const [delta, setDelta] = useState<QueryDeltaResult | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selectedChain, setSelectedChain] = useState<CitationChain | null>(null);
  const [selectedEvidenceId, setSelectedEvidenceId] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<EvidenceDocument | null>(null);
  const [evidenceError, setEvidenceError] = useState<string | null>(null);
  const [retryableEvidenceRequest, setRetryableEvidenceRequest] =
    useState<EvidenceRequest | null>(null);
  const deltaGeneration = useRef(0);
  const deltaController = useRef<AbortController | null>(null);
  const evidenceGeneration = useRef(0);
  const evidenceController = useRef<AbortController | null>(null);

  const invalidateEvidenceRequest = useCallback(() => {
    evidenceGeneration.current += 1;
    evidenceController.current?.abort();
    evidenceController.current = null;
  }, []);

  useEffect(() => () => invalidateEvidenceRequest(), [invalidateEvidenceRequest]);

  useEffect(() => {
    deltaGeneration.current += 1;
    const generation = deltaGeneration.current;
    deltaController.current?.abort();
    deltaController.current = null;
    invalidateEvidenceRequest();
    setDelta(null);
    setLoadError(null);
    setSelectedChain(null);
    setSelectedEvidenceId(null);
    setEvidence(null);
    setEvidenceError(null);
    setRetryableEvidenceRequest(null);

    if (entityRef === null || from === null || to === null || temporalView === null) {
      return;
    }

    const controller = new AbortController();
    deltaController.current = controller;
    const ownsRequest = () => (
      deltaGeneration.current === generation
      && deltaController.current === controller
      && !controller.signal.aborted
    );
    const load = async () => {
      try {
        const result = await fetchDelta(
          entityRef,
          from,
          to,
          temporalView,
          controller.signal,
        );
        if (ownsRequest()) {
          setDelta(result);
        }
      } catch (error: unknown) {
        if (!ownsRequest()) {
          return;
        }
        setLoadError(error instanceof Error ? error.message : "Unable to load change history");
      }
    };
    void load();
    return () => {
      controller.abort();
      if (deltaController.current === controller) {
        deltaGeneration.current += 1;
        deltaController.current = null;
      }
    };
  }, [entityRef, from, invalidateEvidenceRequest, temporalView, to]);

  const explain = useCallback(async (
    change: QueryDeltaChangeBase,
    factId: string,
    evidenceId: string,
  ) => {
    invalidateEvidenceRequest();
    const generation = evidenceGeneration.current;
    const controller = new AbortController();
    evidenceController.current = controller;
    const ownsRequest = () => (
      evidenceGeneration.current === generation
      && evidenceController.current === controller
      && !controller.signal.aborted
    );
    const version = citedVersion(change, factId);
    setEvidence(null);
    setSelectedChain(null);
    setSelectedEvidenceId(evidenceId);
    setEvidenceError(null);
    setRetryableEvidenceRequest(null);
    if (version === null) {
      setEvidenceError(
        `Citation ${evidenceId} for fact ${factId} does not match this change because no before/after version is available.`,
      );
      return;
    }

    let chain: CitationChain;
    try {
      chain = await fetchAcceptedFactExplanation(factId, version, controller.signal);
    } catch {
      if (!ownsRequest()) {
        return;
      }
      setEvidenceError(
        `Evidence ${evidenceId} for fact ${factId} version ${version} is temporarily unavailable. Try again.`,
      );
      setRetryableEvidenceRequest({ change, factId, evidenceId });
      return;
    }

    if (!ownsRequest()) {
      return;
    }
    const span = validatedCitedSpan(chain, factId, version, evidenceId);
    if (span === null) {
      setEvidenceError(
        `The explanation does not match fact ${factId} version ${version}, evidence ${evidenceId}.`,
      );
      return;
    }
    setSelectedChain(chain);
    try {
      const text = await fetchEvidenceContent(factId, version, evidenceId);
      if (!ownsRequest()) {
        return;
      }
      setEvidence({ chain, span, text });
      setEvidenceError(null);
    } catch {
      if (!ownsRequest()) {
        return;
      }
      setEvidenceError(
        `Unable to load retained evidence for fact ${factId} version ${version}, evidence ${evidenceId}.`,
      );
    }
  }, [invalidateEvidenceRequest]);

  const closeDrawer = useCallback(() => {
    invalidateEvidenceRequest();
    setSelectedChain(null);
    setSelectedEvidenceId(null);
    setEvidence(null);
    setEvidenceError(null);
    setRetryableEvidenceRequest(null);
  }, [invalidateEvidenceRequest]);

  if (entityRef === null || from === null || to === null || temporalView === null) {
    return (
      <main className="shell empty-state">
        <p className="brand">NODETRUST</p>
        <h1>Change history</h1>
        <p>Choose an entity, interval, and temporal view to inspect supported changes.</p>
      </main>
    );
  }

  const coverage = delta?.coverage;
  const unresolved = coverage?.unresolved.map(
    (item) => `${item.subject_ref}: ${item.reason}`,
  ) ?? [];

  return (
    <>
      <main className="shell">
        <nav className="topbar" aria-label="Primary">
          <a className="brand" href="/">NODETRUST</a>
          <span>Knowledge ledger</span>
          <span className="environment">{labelWords(temporalView)} history</span>
        </nav>

        <header className="profile-header history-header">
          <div>
            <p className="eyebrow">One-day knowledge ledger</p>
            <h1>Change history</h1>
            <p className="entity-id">{entityRef}</p>
          </div>
          <div className="as-of-card history-interval">
            <span>Selected interval</span>
            <strong>{from} → {to}</strong>
          </div>
        </header>

        {loadError === null ? null : <p className="error" role="alert">{loadError}</p>}
        {selectedChain !== null || evidenceError === null ? null : (
          <section className="error" role="alert">
            <p>{evidenceError}</p>
            <div>
              {retryableEvidenceRequest === null ? null : (
                <button
                  type="button"
                  onClick={() => void explain(
                    retryableEvidenceRequest.change,
                    retryableEvidenceRequest.factId,
                    retryableEvidenceRequest.evidenceId,
                  )}
                >
                  Retry
                </button>
              )}
              <button type="button" onClick={closeDrawer}>Dismiss</button>
            </div>
          </section>
        )}
        {delta === null && loadError === null ? (
          <p className="loading" role="status">Loading change history…</p>
        ) : null}

        {delta === null ? null : (
          <div className="history-grid">
            <section className="history-column" aria-label="Changes">
              {delta.outcome === "no_supported_change" ? (
                <section
                  className="panel no-change-state"
                  role="status"
                  aria-label="No supported change"
                >
                  <span className="no-change-symbol" aria-hidden="true">∅</span>
                  <div>
                    <p className="eyebrow">Covered outcome</p>
                    <h2>No supported change</h2>
                    <p>No supported change was found for this interval</p>
                  </div>
                </section>
              ) : (
                <div className="change-list">
                  {delta.changes.map((change) => (
                    <ChangeCard change={change} onExplain={explain} key={change.change_id} />
                  ))}
                </div>
              )}

              {delta.unknowns.length === 0 ? null : (
                <section className="panel delta-unknowns" aria-label="History unknowns">
                  <p className="eyebrow">Explicit uncertainty</p>
                  <h2>History unknowns</h2>
                  {delta.unknowns.map((unknown) => (
                    <p key={unknown.path}><strong>{unknown.path}</strong> — {unknown.reason}</p>
                  ))}
                </section>
              )}
            </section>

            <CoveragePanel
              checked={coverage?.checked_source_ids ?? []}
              overdue={coverage?.overdue_source_ids ?? []}
              unresolved={unresolved}
            />
          </div>
        )}
      </main>

      <CitationDrawer
        evidence={evidence}
        loading={selectedChain}
        evidenceId={selectedEvidenceId}
        {...(selectedEvidenceId === null
          ? {}
          : { dialogLabel: `Evidence ${selectedEvidenceId}` })}
        error={evidenceError}
        onClose={closeDrawer}
      />
    </>
  );
}
