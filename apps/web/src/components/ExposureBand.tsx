import type { QueryProfileExposureSummary } from "../../../../packages/contracts-codegen/generated/typescript/index";

interface ExposureBandProps {
  readonly exposure: QueryProfileExposureSummary;
  readonly onOpenPath: () => void;
}

function percent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

function readableReason(reason: string): string {
  return reason.replaceAll("_", " ");
}

export function ExposureBand({ exposure, onOpenPath }: ExposureBandProps) {
  const indeterminate = exposure.status === "indeterminate";
  return (
    <section className="panel exposure-panel" data-testid="profile-exposure-summary">
      <p className="eyebrow">Derived exposure</p>
      <h2>Exposure</h2>
      <p className="exposure-status">{indeterminate ? "Indeterminate" : "Determinate"}</p>
      <div className="exposure-range" aria-label="Exposure interval">
        <span data-testid="exposure-lower">{percent(exposure.lower)}</span>
        <span aria-hidden="true">—</span>
        <span data-testid="exposure-upper">{percent(exposure.upper)}</span>
      </div>
      {exposure.unknown_segments.length === 0 ? null : (
        <p data-testid="exposure-unknown">
          Unknown segment: {readableReason(exposure.unknown_segments[0] ?? "unknown")}
        </p>
      )}
      <button className="primary-button" data-testid="open-path" type="button" onClick={onOpenPath}>
        Inspect path and evidence
      </button>
    </section>
  );
}
