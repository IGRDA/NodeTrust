import type { ScreenRow } from "../api/client";

interface ScreeningRowProps {
  readonly row: ScreenRow;
}

function testId(row: ScreenRow): string {
  const normalized = row.normalized_input ?? row.input.toLowerCase();
  return `screen-row-${normalized.replaceAll(/\s+/g, "-")}`;
}

export function ScreeningRow({ row }: ScreeningRowProps) {
  return (
    <article className="screening-row" data-testid={testId(row)}>
      <div><strong>{row.input}</strong><span className="screen-priority">{row.priority ?? "unranked"}</span></div>
      <p>{row.outcome}</p>
      {/* SCREEN serves citation chains, not an `evidence` list, and has no `ambiguities`
          field — an unresolved input is reported through `coverage.unresolved` below. */}
      {row.citations.map((citation) => (
        <p key={citation.citation_chain_id}>Evidence: <code>{citation.citation_chain_id}</code></p>
      ))}
      {row.duplicate_of === null ? null : (
        <p className="screen-ambiguity">Duplicate of row {row.duplicate_of}</p>
      )}
      <p>Sources checked: {row.coverage.sources_checked.join(", ") || "None"}</p>
      {row.coverage.unresolved.map((item) => <p className="screen-ambiguity" key={item}>Unresolved: {item}</p>)}
    </article>
  );
}
