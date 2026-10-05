import type {
  EntityIntelligence,
  QueryEntityProperties,
  QueryNeighborhoodEdge,
  QueryNeighborhoodNode,
} from "../../../../packages/contracts-codegen/generated/typescript/index";
import type { GraphEvidence } from "../api/client";
import type { WorkspaceDataSource } from "./dataSource";
import { qualifierText } from "./RelationshipDetails";
import { nodeIconSvg } from "./NodeIcon";
import type { SavedInvestigation } from "./investigationStore";

/**
 * Export is the point of the product: an analyst's finding leaves the tool as a file someone
 * else reads. The rule that governs every line below is that a row without its evidence
 * reference is not a finding, it is an assertion — so provenance is a required column, never a
 * decoration, and an unknown ownership share is written as "unknown" with its recorded reason
 * (SC-106), never rounded down to 0%.
 */

const LIVE_NOTICE =
  "Evidence-backed export from the NodeTrust corpus. " +
  "Every row carries the evidence id of the retained span it rests on.";

export interface RelationshipRow {
  readonly subject_label: string;
  readonly details: string;
  readonly predicate_label: string;
  readonly object_label: string;
  readonly percentage: string;
  readonly percentage_unknown_reason: string;
  readonly valid_from: string;
  readonly source_name: string;
  readonly evidence_id: string;
}

export interface CitationRow {
  readonly evidence_id: string;
  readonly source_name: string;
  readonly locator: string;
  readonly quoted_text: string;
}

export interface ExportModel {
  readonly policy_revision: number | null;
  readonly intelligence: EntityIntelligence | null;
  readonly generated_at: string;
  readonly subject: QueryEntityProperties | null;
  readonly subject_ref: string | null;
  readonly nodes: readonly QueryNeighborhoodNode[];
  readonly rows: readonly RelationshipRow[];
  readonly citations: readonly CitationRow[];
}

const SOURCE_NOT_RECORDED = "not recorded";

/**
 * SC-106. `carries_share` comes from the CTR-003 registry's required qualifiers: an address or
 * a company number is not an ownership relation, so it is marked as not applicable rather than
 * as an unknown share, and neither is ever written as 0%.
 */
function shareCells(edge: {
  readonly carries_share?: boolean;
  readonly percentage?: number | null;
  readonly percentage_unknown_reason?: string | null;
}): { readonly percentage: string; readonly reason: string } {
  if (edge.percentage !== undefined && edge.percentage !== null) {
    return { percentage: `${edge.percentage}%`, reason: "" };
  }
  if (edge.carries_share === false) {
    return {
      percentage: "not applicable",
      reason: edge.percentage_unknown_reason ?? "This relationship does not carry a share.",
    };
  }
  return {
    percentage: "unknown",
    reason: edge.percentage_unknown_reason ?? "No share is recorded for this relationship.",
  };
}

/** Bounded fan-out: an export must not open one connection per evidence id all at once. */
async function mapLimited<T, R>(
  items: readonly T[],
  limit: number,
  worker: (item: T) => Promise<R>,
): Promise<readonly (R | null)[]> {
  const results: (R | null)[] = new Array<R | null>(items.length).fill(null);
  let cursor = 0;
  const runners = Array.from({ length: Math.min(limit, items.length) }, async () => {
    for (;;) {
      const index = cursor;
      cursor += 1;
      const item = items[index];
      if (item === undefined) return;
      try {
        results[index] = await worker(item);
      } catch {
        results[index] = null;
      }
    }
  });
  await Promise.all(runners);
  return results;
}

/**
 * Builds the export. Source names are resolved from the API rather than invented: the
 * entity-properties citation list names sources directly, and anything it does not cover is
 * looked up through the same evidence endpoint the citation drawer uses. An evidence id that
 * cannot be resolved is written as "not recorded" — never guessed from a predicate or a URL.
 */
export async function buildExportModel(
  source: WorkspaceDataSource,
  nodes: readonly QueryNeighborhoodNode[],
  edges: readonly QueryNeighborhoodEdge[],
  selectedRef: string | null,
): Promise<ExportModel> {
  const labels = new Map(nodes.map((node) => [node.entity_ref, node.label] as const));

  let subject: QueryEntityProperties | null = null;
  if (selectedRef !== null) {
    try {
      subject = await source.properties(selectedRef);
    } catch {
      subject = null;
    }
  }

  let intelligence: EntityIntelligence | null = null;
  if (selectedRef !== null) {
    try { intelligence = await source.intelligence(selectedRef); } catch { /* Export explicitly reports unavailable coverage. */ }
  }

  // evidence id → source name, and source ref → source name, both straight from the contract.
  const byEvidence = new Map<string, string>();
  const bySourceRef = new Map<string, string>();
  const locators = new Map<string, string>();
  for (const citation of subject?.citations ?? []) {
    bySourceRef.set(citation.source_ref, citation.source_name);
    for (const id of citation.evidence_ids) {
      byEvidence.set(id, citation.source_name);
      if (citation.locator) locators.set(id, citation.locator);
    }
  }

  const drawable = edges.filter(
    (edge) => labels.has(edge.from_entity_ref) && labels.has(edge.to_entity_ref),
  );

  const wanted = Array.from(
    new Set([
      ...(intelligence?.signals ?? []).flatMap(signal => signal.evidence_ids),
      ...drawable.flatMap((edge) => edge.evidence_ids),
      ...(subject?.properties ?? []).map((property) => property.evidence_id),
      ...(subject?.connection_groups ?? []).flatMap((group) =>
        group.connections.flatMap((connection) => connection.evidence_ids),
      ),
      ...(subject?.entity === undefined ? [] : [subject.entity.label_evidence_id]),
    ]),
  ).filter((id) => id !== "");

  const spans = await mapLimited(wanted, 6, (id) => source.evidence(id));
  const evidence = new Map<string, GraphEvidence>();
  wanted.forEach((id, index) => {
    const span = spans[index];
    if (span !== null && span !== undefined) evidence.set(id, span);
  });

  const sourceNameFor = (evidenceId: string): string => {
    const named = byEvidence.get(evidenceId);
    if (named !== undefined) return named;
    // Retained evidence may predate the current source metadata contract.
    const span = evidence.get(evidenceId) as Partial<GraphEvidence> | undefined;
    if (span === undefined) return SOURCE_NOT_RECORDED;
    const named2 = span.source_id === undefined ? undefined : bySourceRef.get(span.source_id);
    return named2 ?? span.source_kind ?? SOURCE_NOT_RECORDED;
  };

  const rows: RelationshipRow[] = drawable.map((edge) => {
    const share = shareCells(edge);
    const evidenceId = edge.evidence_ids[0] ?? "";
    return {
      subject_label: labels.get(edge.from_entity_ref) ?? edge.from_entity_ref,
      // INV-106: the registry label served by the API, never composed from `edge.predicate`.
      predicate_label: edge.predicate_label,
      object_label: labels.get(edge.to_entity_ref) ?? edge.to_entity_ref,
      percentage: share.percentage,
      percentage_unknown_reason: share.reason,
      details: qualifierText(edge.qualifiers),
      valid_from: edge.valid_from ?? "not recorded",
      source_name: sourceNameFor(evidenceId),
      evidence_id: evidenceId === "" ? "not recorded" : evidenceId,
    };
  });

  const citations: CitationRow[] = wanted.map((id) => {
    const span = evidence.get(id);
    return {
      evidence_id: id,
      source_name: sourceNameFor(id),
      locator: span?.source_url ?? locators.get(id) ?? SOURCE_NOT_RECORDED,
      quoted_text: span?.quoted_text ?? "",
    };
  });

  return {
    policy_revision: intelligence?.policy_revision ?? source.policyRevision ?? null,
    intelligence,
    generated_at: new Date().toISOString(),
    subject,
    subject_ref: selectedRef,
    nodes,
    rows,
    citations,
  };
}

/* ── CSV ──────────────────────────────────────────────────────────────────── */

const CSV_HEADER: readonly string[] = [
  "subject_label",
  "predicate_label",
  "object_label",
  "percentage",
  "percentage_unknown_reason",
  "valid_from",
  "source_name",
  "evidence_id",
  "details",
];

function csvCell(value: string): string {
  return `"${value.replace(/"/g, '""')}"`;
}

export function toCsv(model: ExportModel): string {
  const notice = LIVE_NOTICE;
  const lines = [
    // A single-cell provenance row above the header. A spreadsheet shows it first, which is
    // the only place a reader of a bare CSV would ever notice that a file is illustrative.
    csvCell(`NodeTrust export ${model.generated_at} — ${notice} Country policy revision: ${model.policy_revision ?? "unavailable"}.`),
    CSV_HEADER.map(csvCell).join(","),
    ...model.rows.map((row) =>
      [
        row.subject_label,
        row.predicate_label,
        row.object_label,
        row.percentage,
        row.percentage_unknown_reason,
        row.valid_from,
        row.source_name,
        row.evidence_id,
        row.details,
      ]
        .map(csvCell)
        .join(","),
    ),
  ];
  // A BOM so a spreadsheet opens non-Latin labels (汇丰, Кириллица) as UTF-8 rather than mojibake.
  return `﻿${lines.join("\r\n")}\r\n`;
}

/* ── Printable HTML ───────────────────────────────────────────────────────── */

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const PRINT_CSS = `
  :root { color-scheme: light; }
  body { margin: 0; padding: 28px 34px; background: #fff; color: #0b1220;
    font: 12.5px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
  h1 { font-size: 20px; margin: 0 0 2px; }
  h2 { font-size: 13px; text-transform: uppercase; letter-spacing: .08em; color: #475266;
    margin: 26px 0 8px; border-bottom: 1px solid #e6eaf0; padding-bottom: 4px; }
  h3 { font-size: 12.5px; margin: 16px 0 6px; }
  .sub { color: #6a7687; margin: 0 0 14px; }
  .notice { padding: 10px 12px; border-radius: 5px; margin: 0 0 18px; font-size: 12.5px; }
  .notice.live { background: #f2f7ff; border: 1px solid #e6eaf0; color: #475266; }
  .designated { background: #ffe4e4; border: 1px solid #c62828; color: #c62828;
    padding: 8px 12px; border-radius: 5px; margin: 0 0 14px; font-weight: 600; }
  table { border-collapse: collapse; width: 100%; margin: 0 0 10px; }
  th, td { border: 1px solid #e6eaf0; padding: 5px 7px; text-align: left; vertical-align: top; }
  th { background: #f6f8fb; font-size: 11px; text-transform: uppercase; letter-spacing: .04em;
    color: #475266; }
  td.mono, .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; }
  .unknown { color: #8a5a00; font-weight: 600; }
  .empty { color: #6a7687; font-style: italic; }
  blockquote { margin: 4px 0 0; padding-left: 9px; border-left: 3px solid #e6eaf0;
    color: #475266; font-size: 11.5px; }
  footer { margin-top: 26px; padding-top: 10px; border-top: 1px solid #e6eaf0;
    color: #6a7687; font-size: 11px; }
  @media print {
    body { padding: 0; }
    h2 { break-after: avoid; }
    tr { break-inside: avoid; }
  }
`;

function shareHtml(percentage: string, reason: string): string {
  const cell =
    percentage === "unknown" || percentage === "not applicable"
      ? `<span class="unknown">${escapeHtml(percentage)}</span>`
      : escapeHtml(percentage);
  return reason === "" ? cell : `${cell}<br><span class="empty">${escapeHtml(reason)}</span>`;
}

export function toPrintableHtml(model: ExportModel, graphImage?: string): string {
  const entity = model.subject?.entity ?? null;
  const title = entity?.label ?? "NodeTrust finding";
  const properties = model.subject?.properties ?? [];
  const groups = model.subject?.connection_groups ?? [];
  const marker = "";

  const head = entity === null
    ? `<h1>Relationship export${escapeHtml(marker)}</h1>
       <p class="sub">No entity was selected, so this file reports the canvas only.</p>`
    : `<h1>${escapeHtml(entity.label)}${escapeHtml(marker)}</h1>
       <p class="sub">${escapeHtml(entity.entity_type)} ·
         ${escapeHtml(entity.jurisdiction ?? "Jurisdiction not recorded")} ·
         ${escapeHtml(entity.identity_state)} ·
         <span class="mono">${escapeHtml(entity.entity_ref)}</span></p>`;

  const designated =
    entity?.designation_status === "designated"
      ? `<p class="designated">Designated by a government authority.</p>`
      : entity?.designation_status === "unresolved_candidate"
        ? `<p class="designated">Unresolved candidate — name overlap only, not confirmed.</p>`
        : "";

  const propertyRows = properties
    .map(
      (property) => `<tr>
        <td>${escapeHtml(property.label)}</td>
        <td>${escapeHtml(property.value)}</td>
        <td>${escapeHtml(property.valid_from ?? "not recorded")}</td>
        <td class="mono">${escapeHtml(property.evidence_id)}</td>
      </tr>`,
    )
    .join("");

  const groupSections = groups
    .map((group) => {
      const rows = group.connections
        .map((connection) => {
          const share = shareCells(connection);
          return `<tr>
            <td>${connection.direction === "outbound" ? "→" : "←"}
              ${escapeHtml(connection.predicate_label)}</td>
            <td>${nodeIconSvg(connection.neighbour_type)} ${escapeHtml(connection.neighbour_label)}<br>${escapeHtml(qualifierText(connection.qualifiers))}</td>
            <td>${shareHtml(share.percentage, share.reason)}</td>
            <td>${escapeHtml(connection.valid_from ?? "not recorded")}</td>
            <td class="mono">${escapeHtml(connection.evidence_ids.join(" "))}</td>
          </tr>`;
        })
        .join("");
      return `<h3>${escapeHtml(group.category)} (${group.count})</h3>
        <table><thead><tr>
          <th>Relationship</th><th>Counterparty</th><th>Share</th><th>Valid from</th>
          <th>Evidence</th>
        </tr></thead><tbody>${rows}</tbody></table>`;
    })
    .join("");

  const canvasRows = model.rows
    .map(
      (row) => `<tr>
        <td>${escapeHtml(row.subject_label)}</td>
        <td>${escapeHtml(row.predicate_label)}<br>${escapeHtml(row.details)}</td>
        <td>${escapeHtml(row.object_label)}</td>
        <td>${shareHtml(row.percentage, row.percentage_unknown_reason)}</td>
        <td>${escapeHtml(row.valid_from)}</td>
        <td>${escapeHtml(row.source_name)}</td>
        <td class="mono">${escapeHtml(row.evidence_id)}</td>
      </tr>`,
    )
    .join("");

  const citationRows = model.citations
    .map(
      (citation) => `<tr>
        <td class="mono">${escapeHtml(citation.evidence_id)}</td>
        <td>${escapeHtml(citation.source_name)}</td>
        <td class="mono">${escapeHtml(citation.locator)}</td>
        <td>${
          citation.quoted_text === ""
            ? '<span class="empty">Retained span unavailable at export time.</span>'
            : `<blockquote>${escapeHtml(citation.quoted_text)}</blockquote>`
        }</td>
      </tr>`,
    )
    .join("");

  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(title)}${escapeHtml(marker)} — NodeTrust finding</title>
<style>${PRINT_CSS}</style>
</head>
<body>
<p class="notice live" data-testid="export-notice">
  ${escapeHtml(LIVE_NOTICE)}
</p>
${head}
${designated}
${graphImage?.startsWith("data:image/png;base64,") ? `<h2>Relationship graph</h2><figure style="margin:0"><img alt="Current investigation graph" style="max-width:100%;height:auto" src="${escapeHtml(graphImage)}" /></figure>` : ""}

<h2>Properties</h2>
${
  propertyRows === ""
    ? '<p class="empty">No properties are recorded for this entity.</p>'
    : `<table><thead><tr><th>Property</th><th>Value</th><th>Valid from</th><th>Evidence</th></tr>
       </thead><tbody>${propertyRows}</tbody></table>`
}

<h2>Connections by category</h2>
${
  groupSections === ""
    ? '<p class="empty">No relationships are recorded for this entity.</p>'
    : groupSections
}

<h2>Country connections · user policy v${model.policy_revision ?? "unavailable"}</h2>
<p>Country ratings are user policy, not official sanctions findings.</p>
${model.intelligence === null ? "<p>Country connections unavailable at export time.</p>" : model.intelligence.signals.map(s => `<p>${escapeHtml(s.country_code)} · ${escapeHtml(s.level)} · ${escapeHtml(s.connection)} · ${escapeHtml(s.basis)} · ${escapeHtml(s.reason)}<br>Evidence: ${escapeHtml(s.evidence_ids.join(" "))}</p>`).join("")}
<h2>Relationships on the canvas (${model.rows.length})</h2>
${
  canvasRows === ""
    ? '<p class="empty">The canvas held no drawable relationship.</p>'
    : `<table><thead><tr>
        <th>Subject</th><th>Relationship</th><th>Object</th><th>Share</th><th>Valid from</th>
        <th>Source</th><th>Evidence</th>
       </tr></thead><tbody>${canvasRows}</tbody></table>`
}

<h2>Citations (${model.citations.length})</h2>
${
  citationRows === ""
    ? '<p class="empty">No evidence reference accompanied this export.</p>'
    : `<table><thead><tr><th>Evidence</th><th>Source</th><th>Locator</th><th>Retained span</th></tr>
       </thead><tbody>${citationRows}</tbody></table>`
}

<footer>
  Generated ${escapeHtml(model.generated_at)} · ${escapeHtml(String(model.nodes.length))} entities
  on the canvas · ${escapeHtml(LIVE_NOTICE)}
</footer>
</body>
</html>
`;
}

/* ── Saved-investigation export ──────────────────────────────────────────── */

/**
 * A saved investigation, closed for handoff. `citation_chain_ids` is what turns a working set
 * into a finding: an investigation nobody has examined against retained evidence has nothing
 * to export, so `exportInvestigation` refuses rather than emitting a file that looks like a
 * finding but names no source.
 */
export interface InvestigationExport {
  readonly investigation: string;
  readonly mode: string;
  readonly policy_revision: number | null;
  readonly node_refs: readonly string[];
  readonly selected_ref: string | null;
  readonly filters: Readonly<Record<string, string>>;
  readonly world_at: string;
  readonly belief_at: string;
  readonly citation_chain_ids: readonly string[];
  readonly generated_at: string;
}

export function exportInvestigation(investigation: SavedInvestigation): InvestigationExport {
  if (!investigation.citation_chain_ids.length) {
    throw new Error(
      `"${investigation.name}" has no cited evidence yet — an export without a citation is not a finding.`,
    );
  }
  return {
    investigation: investigation.name,
    mode: investigation.mode,
    policy_revision: investigation.policy_revision,
    node_refs: investigation.node_refs,
    selected_ref: investigation.selected_ref,
    filters: investigation.filters,
    world_at: investigation.world_at,
    belief_at: investigation.belief_at,
    citation_chain_ids: investigation.citation_chain_ids,
    generated_at: new Date().toISOString(),
  };
}

/* ── Download ─────────────────────────────────────────────────────────────── */

export function fileStem(model: ExportModel): string {
  const label = model.subject?.entity?.label ?? "canvas";
  const slug =
    label
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 48) || "canvas";
  return `nodetrust-${slug}`;
}

/**
 * A Blob URL is revoked once the click has been dispatched. Revoking synchronously in the same
 * task cancels the download in Chromium, so the release is deferred by one turn rather than
 * skipped — an un-revoked object URL pins the whole export in memory for the life of the tab.
 */
export function downloadFile(filename: string, mime: string, content: string | Blob): void {
  const url = URL.createObjectURL(content instanceof Blob ? content : new Blob([content], { type: mime }));
  try {
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    anchor.rel = "noopener";
    anchor.style.display = "none";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  } finally {
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}

/** Embed a generated graph in a standalone printable report, without external image requests. */
export function graphDataUrl(image: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => typeof reader.result === "string" ? resolve(reader.result) : reject(new Error("Image could not be read"));
    reader.onerror = () => reject(reader.error ?? new Error("Image could not be read"));
    reader.readAsDataURL(image);
  });
}
