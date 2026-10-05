import type { QueryDeltaChangeBase } from "../api/client";

interface ChangeCardProps {
  readonly change: QueryDeltaChangeBase;
  readonly onExplain: (
    change: QueryDeltaChangeBase,
    factId: string,
    evidenceId: string,
  ) => void;
}

export function labelWords(value: string): string {
  const words = value.replaceAll("_", " ");
  return `${words.slice(0, 1).toUpperCase()}${words.slice(1)}`;
}

function changeAccessibleName(change: QueryDeltaChangeBase): string {
  if (change.change_type === "created" && change.fact_after !== null) {
    return `Created fact ${change.fact_after.fact_id} version ${change.fact_after.version_no}`;
  }
  if (
    change.change_type === "superseded"
    && change.fact_before !== null
    && change.fact_after !== null
  ) {
    return `Superseded fact ${change.fact_after.fact_id} from version ${change.fact_before.version_no} to version ${change.fact_after.version_no}`;
  }
  if (change.change_type === "retired" && change.fact_before !== null) {
    return `Retired fact ${change.fact_before.fact_id} version ${change.fact_before.version_no}`;
  }
  return `${labelWords(change.change_type)} change ${change.change_id}`;
}

export function ChangeCard({ change, onExplain }: ChangeCardProps) {
  const effectiveTime = change.effective_at === null
    ? `Unknown — ${change.effective_at_unknown_reason ?? "not established"}`
    : change.effective_at;

  return (
    <article className="change-card" aria-label={changeAccessibleName(change)}>
      <div className="change-heading">
        <div>
          <span className={`change-pill ${change.change_type}`}>
            {labelWords(change.change_type)}
          </span>
          <h2>Cause {labelWords(change.cause)}</h2>
        </div>
        <span className="change-id">{change.change_id}</span>
      </div>

      <div className="timeline-pair" aria-label="Temporal context">
        <p><span>World effective time</span> {effectiveTime}</p>
        <p><span>Belief detection time</span> {change.detected_at}</p>
      </div>

      <div className="version-path" aria-label="Fact versions">
        {change.fact_before === null ? (
          <div><span>Before</span><strong>No accepted version</strong></div>
        ) : (
          <div>
            <span>Before</span>
            <strong>{change.fact_before.fact_id} version {change.fact_before.version_no}</strong>
          </div>
        )}
        <span className="version-arrow" aria-hidden="true">→</span>
        {change.fact_after === null ? (
          <div><span>After</span><strong>Retired</strong></div>
        ) : (
          <div>
            <span>After</span>
            <strong>{change.fact_after.fact_id} version {change.fact_after.version_no}</strong>
          </div>
        )}
      </div>

      <dl className="interpretation-meta">
        <div><dt>Policy{" "}</dt><dd>{change.policy_version}</dd></div>
        <div><dt>Extractor{" "}</dt><dd>{change.extractor_version}</dd></div>
      </dl>

      {change.evidence_added.length === 0 ? (
        <p className="no-new-evidence">No new evidence added</p>
      ) : (
        <p className="evidence-added">
          New evidence added {change.evidence_added.join(", ")}
        </p>
      )}

      <div className="change-citations">
        <h3>Evidence citations</h3>
        {change.citations.map((citation) => (
          <div className="change-citation" key={`${citation.fact_id}:${citation.evidence_id}`}>
            <span>{citation.evidence_id}</span>
            <button
              className="secondary-button"
              type="button"
              aria-label={`Open exact evidence ${citation.evidence_id}`}
              onClick={() => onExplain(change, citation.fact_id, citation.evidence_id)}
            >
              Open exact evidence
            </button>
          </div>
        ))}
      </div>
    </article>
  );
}
