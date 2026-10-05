import type { ReactNode } from "react";

import type { CitationChain, CitationChainEvidenceSpan, GraphEvidence } from "../api/client";

export interface EvidenceDocument {
  readonly chain: CitationChain;
  readonly span: CitationChainEvidenceSpan;
  readonly text: string;
}

interface CitationDrawerProps {
  readonly evidence: EvidenceDocument | null;
  readonly loading: CitationChain | null;
  readonly evidenceId?: string | null;
  readonly dialogLabel?: string;
  readonly error: string | null;
  readonly onClose: () => void;
  readonly graphEvidence?: GraphEvidence | null;
}

function unicodeSlice(
  text: string,
  startOffset: number,
  endOffset: number,
): readonly [string, string, string] {
  const codePoints = Array.from(text);
  return [
    codePoints.slice(0, startOffset).join(""),
    codePoints.slice(startOffset, endOffset).join(""),
    codePoints.slice(endOffset).join(""),
  ];
}

function CitationStep({ name, children }: { readonly name: string; readonly children: ReactNode }) {
  return (
    <section className="citation-step" role="group" aria-label={name}>
      <span className="step-name">{name}</span>
      <span className="step-value">{children}</span>
    </section>
  );
}

export function CitationDrawer({
  evidence,
  loading,
  evidenceId,
  dialogLabel,
  error,
  onClose,
  graphEvidence = null,
}: CitationDrawerProps) {
  const chain = evidence?.chain ?? loading;
  if (chain === null && graphEvidence === null) {
    return null;
  }
  if (chain === null && graphEvidence !== null) {
    return (
      <div className="drawer-backdrop" role="presentation" onMouseDown={onClose}>
        <section className="drawer" role="dialog" aria-modal="true" aria-label="Evidence for graph edge" onMouseDown={(event) => event.stopPropagation()}>
          <header className="drawer-header">
            <div><p className="eyebrow">Exact retained evidence</p><h2>Why this relationship is shown</h2></div>
            <button className="icon-button" type="button" onClick={onClose} aria-label="Close evidence">×</button>
          </header>
          {error !== null && <p className="error" role="alert">{error}</p>}
          <div className="citation-chain">
            <CitationStep name="Evidence">{graphEvidence.evidence_id}</CitationStep>
            <CitationStep name="Source"><a href={graphEvidence.source_url} target="_blank" rel="noreferrer">{graphEvidence.source_kind}: {graphEvidence.source_url}</a></CitationStep>
            <CitationStep name="Unicode code-point span">[{graphEvidence.start_offset}, {graphEvidence.end_offset})</CitationStep>
          </div>
          <div className="document-card"><div className="document-card-header"><span>Retained span</span><span>Exact evidence</span></div><p className="retained-document"><mark>{graphEvidence.quoted_text}</mark></p></div>
        </section>
      </div>
    );
  }
  if (chain === null) {
    return null;
  }

  const span = evidence?.span
    ?? (evidenceId === undefined || evidenceId === null
      ? chain.evidence_spans[0]
      : chain.evidence_spans.find((candidate) => candidate.evidence_id === evidenceId));
  const documentVersion = span === undefined
    ? undefined
    : chain.document_versions.find(
        (candidate) => candidate.document_version_id === span.document_version_id,
      );
  const source = documentVersion === undefined
    ? undefined
    : chain.sources.find((candidate) => candidate.source_id === documentVersion.source_id);
  const pieces = evidence === null || span === undefined
    ? null
    : unicodeSlice(evidence.text, span.start_offset, span.end_offset);

  return (
    <div className="drawer-backdrop" role="presentation" onMouseDown={onClose}>
      <section
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-label={dialogLabel ?? `Evidence for ${chain.assertion.text}`}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header className="drawer-header">
          <div>
            <p className="eyebrow">Citation chain</p>
            <h2>Why this fact is shown</h2>
            <p className="drawer-statement">{chain.assertion.text}</p>
          </div>
          <button className="icon-button" type="button" onClick={onClose} aria-label="Close evidence">
            ×
          </button>
        </header>

        <div className="citation-chain">
          <CitationStep name="Accepted fact">
            {chain.fact.fact_id} version {chain.fact.version_no}
          </CitationStep>
          <CitationStep name="Decision">
            {chain.decision.decision_id} {chain.decision.disposition}
          </CitationStep>
          <CitationStep name="Claim">{chain.claim.claim_id}</CitationStep>
          <CitationStep name="Evidence">{span?.evidence_id ?? "Unavailable"}</CitationStep>
          <CitationStep name="Document version">
            {documentVersion?.document_version_id ?? "Unavailable"}
          </CitationStep>
          <CitationStep name="Source">
            {source === undefined ? "Unavailable" : `${source.name} ${source.source_id}`}
          </CitationStep>
          <CitationStep name="Research run">
            {chain.run.run_id} {chain.run.state}
          </CitationStep>
        </div>

        {span === undefined ? null : (
          <p className="coordinate-note">
            Unicode code points [{span.start_offset}, {span.end_offset})
          </p>
        )}

        {error !== null ? (
          <>
            <p className="error" role="alert">{error}</p>
            {evidence === null && graphEvidence !== null && <div className="document-card">
              <div className="document-card-header"><span>Retained span</span><span>Exact evidence</span></div>
              <p className="retained-document"><mark>{graphEvidence.quoted_text}</mark></p>
            </div>}
          </>
        ) : pieces === null ? (
          <p className="loading" role="status">Loading retained document…</p>
        ) : (
          <div className="document-card">
            <div className="document-card-header">
              <span>Retained document</span>
              <span>Exact evidence span</span>
            </div>
            <p className="retained-document" aria-label="Retained document text">
              {pieces[0]}<mark>{pieces[1]}</mark>{pieces[2]}
            </p>
          </div>
        )}
      </section>
    </div>
  );
}
