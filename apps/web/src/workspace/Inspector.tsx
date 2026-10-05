import { useEffect, useState } from "react";

import type { CountryRiskPolicy, QueryEntityProperties } from "../../../../packages/contracts-codegen/generated/typescript/index";
import type { WorkspaceDataSource } from "./dataSource";
import { CountrySignals } from "./CountryRisk";
import { RelationshipDetails } from "./RelationshipDetails";
import { NodeIcon } from "./NodeIcon";

interface InspectorProps {
  readonly policy: CountryRiskPolicy | null;
  readonly source: WorkspaceDataSource;
  readonly entityRef: string | null;
  readonly addedRefs?: ReadonlySet<string>;
  readonly onClose: () => void;
  readonly onAdd: (entityRef: string) => void;
  readonly onEvidence: (evidenceId: string, fact?: { fact_id: string; version_no: number }) => void;
}

const TABS = [
  "Overview",
  "Connections",
  "Sanctions & risk",
  "Sources",
  "History",
] as const;
type Tab = (typeof TABS)[number];

export function Inspector({
  source,
  policy,
  entityRef,
  onAdd,
  onClose,
  onEvidence,
  addedRefs = new Set<string>(),
}: InspectorProps) {
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [tab, setTab] = useState<Tab>("Overview");
  const [record, setRecord] = useState<QueryEntityProperties | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setChecked(new Set());
    if (entityRef === null) {
      setRecord(null);
      return undefined;
    }
    const controller = new AbortController();
    setError(null);
    setRecord(null);
    source
      .properties(entityRef, controller.signal)
      .then(setRecord)
      .catch((cause: Error) => {
        if (cause.name !== "AbortError")
          setError("This entity could not be loaded.");
      });
    return () => controller.abort();
  }, [source, entityRef]);

  if (entityRef === null) {
    return (
      <aside className="inspector inspector-empty-pane" aria-label="Inspector">
        <p className="inspector-empty">
          Select a node to see what is known about it.
        </p>
      </aside>
    );
  }

  // CTR-038's request and result branches share one type, so every result field is optional.
  // Narrow once here rather than guarding at every use.
  const entity = record?.entity ?? null;
  const groups = record?.connection_groups ?? [];
  const properties = record?.properties ?? [];
  const citations = record?.citations ?? [];
  const history = record?.history ?? [];
  const rating = policy?.ratings.find(item => item.country_code === entity?.jurisdiction);
  const riskLevel = rating?.level ?? "unrated";
  const researchUrl = entity === null ? "" : `/research?entity_ref=${encodeURIComponent(entityRef)}&type=${entity.entity_type}&question=${encodeURIComponent(`Research ${entity.label}: professional identity, roles, ownership, relationships, sanctions and official enforcement.`)}`;
  const sanctionsUrl = entity === null ? "" : `/research?entity_ref=${encodeURIComponent(entityRef)}&type=${entity.entity_type}&focus=sanctions,enforcement&question=${encodeURIComponent(`Check official EU, US, UK and UN sanctions and official enforcement for ${entity.label}`)}`;

  return (
    <aside className="inspector" aria-label="Inspector">
      <button type="button" className="btn inspector-close" aria-label="Close inspector" onClick={onClose}>×</button>
      {error !== null ? (
        <p className="rail-status error" role="alert">
          {error}
        </p>
      ) : null}
      {record === null || entity === null ? (
        <p className="inspector-empty" role="status">
          Loading…
        </p>
      ) : (
        <>
          <div className="inspector-top">
            <header className="inspector-header">
              <span
                className={`glyph large kind-${entity.entity_type}`}
                aria-hidden="true"
              >
                <NodeIcon kind={entity.entity_type} />
              </span>
              <div>
                <p className="eyebrow">{entity.entity_type}</p>
                <h2>{entity.label}</h2>
                <p className="inspector-sub">
                  {entity.jurisdiction ?? "Jurisdiction not recorded"} ·{" "}
                  {groups.reduce((total, group) => total + group.count, 0)} relationships
                </p>
              </div>
            </header>

            {entity.designation_status === "designated" ? (
              <p className="banner designated" role="status">
                Designated by a government authority.
              </p>
            ) : null}
            {entity.designation_status === "unresolved_candidate" ? (
              <p className="banner candidate" role="status">
                Unresolved identity · name overlap only, not confirmed.
              </p>
            ) : null}

            <div className="identity-badges">
              <span className={`pill ${riskLevel === "red" ? "red" : riskLevel === "yellow" ? "amber" : "neutral"}`} title="Analyst country policy, not a sanctions finding">{entity.jurisdiction ?? "Unknown"} · {policy === null ? "Policy unavailable" : riskLevel === "red" ? "High country risk" : riskLevel === "yellow" ? "Elevated country risk" : "Unrated country risk"}</span>
              <span className="pill neutral">Identity {entity.identity_state}</span>
            </div>
            <div className="inspector-actions">
              <a className="btn primary" href={researchUrl}>
                Research this {entity.entity_type === "Person" ? "person" : "entity"}
              </a>
              <a className="btn" href={sanctionsUrl}>
                Check sanctions
              </a>
            </div>
          </div>
          <nav className="inspector-tabs" role="tablist">
            {TABS.map((name) => (
              <button
                key={name}
                type="button"
                role="tab"
                aria-selected={tab === name}
                className={tab === name ? "active" : ""}
                onClick={() => setTab(name)}
              >
                {name}
                {name === "Connections" && groups.length > 0 ? (
                  <span className="tab-count">
                    {groups.reduce((total, group) => total + group.count, 0)}
                  </span>
                ) : null}
              </button>
            ))}
          </nav>

          {tab === "Overview" ? (
            <section className="inspector-body" role="tabpanel">
              {properties.length === 0 ? (
                <p className="inspector-empty">No properties recorded.</p>
              ) : (
                <dl className="properties">
                  {properties.map((property) => (
                    <div
                      key={`${property.key}-${property.value}-${property.evidence_id}`}
                      className="property"
                    >
                      <dt>{property.label}</dt>
                      <dd>
                        {property.value}
                        <button
                          type="button"
                          className="evidence-link"
                          onClick={() => onEvidence(property.evidence_id)}
                        >
                          evidence
                        </button>
                      </dd>
                    </div>
                  ))}
                </dl>
              )}
            </section>
          ) : null}

          {tab === "Connections" ? (
            <section className="inspector-body" role="tabpanel">
              <div className="inspector-selection">
                <button
                  type="button"
                  className="btn primary"
                  disabled={checked.size === 0}
                  onClick={() => {
                    checked.forEach(onAdd);
                    setChecked(new Set());
                  }}
                >
                  Add selected ({checked.size})
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setChecked(
                      new Set(
                        groups
                          .flatMap((group) =>
                            group.connections.map(
                              (connection) => connection.neighbour_ref,
                            ),
                          )
                          .filter((ref) => !addedRefs.has(ref)),
                      ),
                    )
                  }
                >
                  Select available
                </button>
              </div>
              {groups.length === 0 ? (
                <p className="inspector-empty">
                  No relationships are recorded for this entity.
                </p>
              ) : (
                groups.map((group) => (
                  <details
                    key={group.category}
                    className="connection-group"
                    open
                  >
                    <summary>
                      {group.category}
                      <span className="tab-count">{group.count}</span>
                    </summary>
                    <ul>
                      {group.connections.map((connection) => (
                        <li key={connection.fact_id}>
                          <label className="connection-select">
                            <input
                              type="checkbox"
                              aria-label={`Select ${connection.neighbour_label}`}
                              disabled={addedRefs.has(connection.neighbour_ref)}
                              checked={checked.has(connection.neighbour_ref)}
                              onChange={(event) =>
                                setChecked((current) => {
                                  const next = new Set(current);
                                  event.target.checked
                                    ? next.add(connection.neighbour_ref)
                                    : next.delete(connection.neighbour_ref);
                                  return next;
                                })
                              }
                            />
                            <button
                              type="button"
                              disabled={addedRefs.has(connection.neighbour_ref)}
                              onClick={() => onAdd(connection.neighbour_ref)}
                            >
                              {addedRefs.has(connection.neighbour_ref)
                                ? "Already on graph"
                                : "Add to graph"}
                            </button>
                          </label>
                          <div className="connection-line">
                            <span className="predicate">
                              {connection.direction === "outbound" ? "→" : "←"}{" "}
                              {connection.predicate_label}
                            </span>
                            <button
                              type="button"
                              className="connection-neighbour"
                              onClick={() => onAdd(connection.neighbour_ref)}
                              title="Add to the canvas"
                            >
                              {connection.neighbour_label}
                            </button>
                          </div>
                          <RelationshipDetails qualifiers={connection.qualifiers} from={connection.valid_from} to={connection.valid_to} />
                          <div className="connection-meta">
                            <NodeIcon kind={connection.neighbour_type} />
                            {connection.role_title ? (
                              <em>{connection.role_title}</em>
                            ) : null}
                            {connection.percentage !== undefined &&
                            connection.percentage !== null ? (
                              <span>{connection.percentage}%</span>
                            ) : connection.carries_share ? (
                              <span
                                className="unknown"
                                title={
                                  connection.percentage_unknown_reason ??
                                  undefined
                                }
                              >
                                unknown
                              </span>
                            ) : null}
                            <button
                              type="button"
                              className="evidence-link"
                              onClick={() =>
                                onEvidence(connection.evidence_ids[0] ?? "", connection)
                              }
                            >
                              evidence
                            </button>
                          </div>
                        </li>
                      ))}
                    </ul>
                  </details>
                ))
              )}
            </section>
          ) : null}

          {tab === "Sanctions & risk" && <section className="inspector-body" role="tabpanel">
            <p className="notice">Official findings only. An allegation is not a decided violation; a fine does not establish payment.</p>
            {groups.flatMap(group => group.connections).filter(c => ["DESIGNATED_BY", "FINED_BY", "SETTLED_WITH", "BANNED_BY", "DEBARRED_BY", "SUBJECT_TO_PROCEEDING_BY"].includes(c.predicate)).map(c => <article className="enforcement-record" key={`${c.fact_id}-${c.version_no}`}>
              <h3>{c.predicate_label} · {c.qualifiers?.authority ?? c.neighbour_label}</h3>
              <RelationshipDetails qualifiers={c.qualifiers} from={c.valid_from} to={c.valid_to} />
              {c.evidence_ids.map(id => <button className="evidence-link" key={id} onClick={() => onEvidence(id, c)}>Evidence</button>)}
            </article>)}
            <p className="muted">This view contains retained findings, not a complete screening. Missing findings do not mean clear. Run sanctions research to see authority coverage and retrieval dates.</p>
            <CountrySignals source={source} entityRef={entityRef} onEvidence={onEvidence} onAdd={onAdd} />
            <p className="muted">Exposure derivation is not computed for this corpus. It is deferred rather than estimated.</p>
            <a className="btn" href={sanctionsUrl}>Research sanctions and enforcement ↗</a>
          </section>}

          {tab === "Sources" ? (
            <section className="inspector-body" role="tabpanel">
              <ul className="citations">
                {citations.map((citation) => (
                  <li key={citation.document_version_ref}>
                    <div>
                      <span className="citation-source">
                        {citation.source_name}
                      </span>
                      {citation.locator ? (
                        <span className="citation-locator mono">
                          {citation.locator}
                        </span>
                      ) : null}
                    </div>
                    <button
                      type="button"
                      className="evidence-link"
                      onClick={() => onEvidence(citation.evidence_ids[0] ?? "")}
                    >
                      Open span
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          {tab === "History" ? (
            <section className="inspector-body" role="tabpanel">
              <ol className="history">
                {history.map((entry) => (
                  <li key={`${entry.fact_id}-${entry.version_no}`}>
                    <span className={`status ${entry.status}`}>
                      {entry.status}
                    </span>
                    <span className="history-label">
                      {entry.predicate_label}
                    </span>
                    <time dateTime={entry.recorded_from}>
                      {entry.recorded_from.slice(0, 10)}
                    </time>
                  </li>
                ))}
              </ol>
            </section>
          ) : null}
        </>
      )}
    </aside>
  );
}
