import type { FactQualifiers } from "../../../../packages/contracts-codegen/generated/typescript/index";

const fields: ReadonlyArray<[keyof FactQualifiers, string]> = [
  ["role_title", "Role"], ["role_scope", "Scope"], ["transaction_status", "Deal status"],
  ["transaction_reference", "Transaction"], ["amount", "Amount"], ["currency", "Currency"],
  ["amount_unknown_reason", "Amount unknown"], ["authority", "Authority"],
  ["program", "Program"], ["measure", "Measure"], ["case_reference", "Case / list reference"],
  ["enforcement_status", "Proceeding status"], ["legal_basis", "Legal basis"],
  ["country_code", "Country"], ["country_basis", "Country connection"],
];
export function qualifierText(q: FactQualifiers | undefined): string {
  return fields.filter(([key]) => q?.[key] !== undefined && q?.[key] !== null)
    .map(([key, label]) => `${label}: ${String(q?.[key])}`).join(" · ");
}
export function RelationshipDetails({ qualifiers, from, to }: { qualifiers?: FactQualifiers | undefined; from?: string | null | undefined; to?: string | null | undefined }) {
  return <div className="relationship-details">
    <p>{qualifierText(qualifiers)}</p>
    <small>From {from ?? "unknown"} · Until {to ?? "no evidenced end date"}</small>
  </div>;
}
