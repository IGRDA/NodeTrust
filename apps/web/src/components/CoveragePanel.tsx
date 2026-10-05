export interface CoverageValues {
  readonly checked: readonly string[];
  readonly overdue: readonly string[];
  readonly unresolved: readonly string[];
}

export function CoveragePanel({ checked, overdue, unresolved }: CoverageValues) {
  return (
    <section className="panel coverage" aria-label="Coverage">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">Research health</p>
          <h2>Coverage</h2>
        </div>
        <span className="coverage-score" aria-label="Coverage vectors">
          {checked.length + overdue.length + unresolved.length}
        </span>
      </div>

      <div className="coverage-grid">
        <div>
          <h3>Checked</h3>
          {checked.length === 0 ? (
            <p className="muted">No checked sources</p>
          ) : (
            <ul>
              {checked.map((sourceId) => (
                <li key={sourceId}><span className="status-dot checked" />Checked {sourceId}</li>
              ))}
            </ul>
          )}
        </div>
        <div>
          <h3>Overdue</h3>
          {overdue.length === 0 ? (
            <p className="muted">Nothing overdue</p>
          ) : (
            <ul>
              {overdue.map((sourceId) => (
                <li key={sourceId}><span className="status-dot overdue" />Overdue {sourceId}</li>
              ))}
            </ul>
          )}
        </div>
        <div>
          <h3>Unresolved</h3>
          {unresolved.length === 0 ? (
            <p className="muted">No unresolved research</p>
          ) : (
            <ul>
              {unresolved.map((item) => (
                <li key={item}><span className="status-dot unresolved" />Unresolved {item}</li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}
