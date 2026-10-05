/**
 * Isolated synthetic test corpus. Never imported by production code.
 *
 * Modelled on the *shape* of a mature intelligence product — a sanctioned individual, an
 * industrial group with a long alias list including non-Latin forms, an investor relationship
 * carried by a dated note, a multi-jurisdiction listing history, a bank, shared addresses, and
 * a name-only overlap that is deliberately not a finding.
 *
 * Every name, identifier and relationship below is INVENTED. It describes no real company or
 * person, it is not evidence-backed, and it must never be presented as a finding. The workspace
 * must never load this file; only tests may inject it through an intercepted API.
 */

import type {
  QueryEntityProperties,
  QueryNeighborhood,
  QuerySearch,
} from "../../../../packages/contracts-codegen/generated/typescript/index";
import type { GraphEvidence } from "../../src/api/client";

const E = (n: number) => `e0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const V = (n: number) => `f0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const F = (n: number) => `a0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const D = (n: number) => `b0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const S = (n: number) => `c0000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

export const REFS = {
  volkov: E(1),
  uralmet: E(2),
  severstal: E(3),
  arktika: E(4),
  bancoNorte: E(5),
  remtrans: E(6),
  address1: E(7),
  address2: E(8),
  ofac: E(9),
  kuznetsova: E(10),
  uralmetTrading: E(11),
} as const;

interface DemoNode {
  readonly ref: string;
  readonly label: string;
  readonly kind:
    | "Company" | "Person" | "Address" | "Jurisdiction" | "RegistrationId" | "BankAccount";
  readonly jurisdiction: string | null;
  readonly designation: "none" | "designated" | "unresolved_candidate";
  readonly aliases: readonly { readonly text: string; readonly type: string; readonly script: string }[];
}

export const NODES: readonly DemoNode[] = [
  {
    ref: REFS.volkov, label: "VOLKOV, Dmitri Andreyevich", kind: "Person",
    jurisdiction: "RU", designation: "designated",
    aliases: [
      { text: "VOLKOV, Dmitri Andreyevich", type: "legal_name", script: "Latn" },
      { text: "ВОЛКОВ, Дмитрий Андреевич", type: "local_language", script: "Cyrl" },
      { text: "VOLKOV, Dmitry A.", type: "trade_name", script: "Latn" },
    ],
  },
  {
    ref: REFS.uralmet, label: "Uralmet Mining & Metallurgical Combine JSC", kind: "Company",
    jurisdiction: "UZ", designation: "designated",
    aliases: [
      { text: "Uralmet Mining & Metallurgical Combine JSC", type: "legal_name", script: "Latn" },
      { text: "АО Уралмет ГМК", type: "local_language", script: "Cyrl" },
      { text: "УГМК", type: "abbreviation", script: "Cyrl" },
      { text: "Uralmet MMC", type: "trade_name", script: "Latn" },
      { text: "UMMC", type: "abbreviation", script: "Latn" },
      { text: "Uralmetskiy GMK AO", type: "transliteration", script: "Latn" },
      { text: "Uralmet Mining and Metallurgical Plant", type: "former_name", script: "Latn" },
    ],
  },
  {
    ref: REFS.severstal, label: "Severport Holdings B.V.", kind: "Company",
    jurisdiction: "NL", designation: "none",
    aliases: [{ text: "Severport Holdings B.V.", type: "legal_name", script: "Latn" }],
  },
  {
    ref: REFS.arktika, label: "Arktika Group PLC", kind: "Company",
    jurisdiction: "CY", designation: "none",
    aliases: [
      { text: "Arktika Group PLC", type: "legal_name", script: "Latn" },
      { text: "Arktika Industrial Group", type: "former_name", script: "Latn" },
    ],
  },
  {
    ref: REFS.bancoNorte, label: "Banco del Norte S.A.", kind: "Company",
    jurisdiction: "ES", designation: "unresolved_candidate",
    aliases: [{ text: "Banco del Norte S.A.", type: "legal_name", script: "Latn" }],
  },
  {
    ref: REFS.remtrans, label: "Remtrans JSC", kind: "Company",
    jurisdiction: "RU", designation: "none",
    aliases: [{ text: "Remtrans JSC", type: "legal_name", script: "Latn" }],
  },
  {
    ref: REFS.uralmetTrading, label: "Uralmet Trading DMCC", kind: "Company",
    jurisdiction: "AE", designation: "none",
    aliases: [{ text: "Uralmet Trading DMCC", type: "legal_name", script: "Latn" }],
  },
  {
    ref: REFS.kuznetsova, label: "KUZNETSOVA, Irina Pavlovna", kind: "Person",
    jurisdiction: "RU", designation: "none",
    aliases: [{ text: "KUZNETSOVA, Irina Pavlovna", type: "legal_name", script: "Latn" }],
  },
  {
    ref: REFS.address1, label: "53, Ul. Amira Temura, Almalyk, Tashkent Oblast, UZ", kind: "Address",
    jurisdiction: "UZ", designation: "none",
    aliases: [{ text: "53, Ul. Amira Temura, Almalyk, Tashkent Oblast, UZ", type: "legal_name", script: "Latn" }],
  },
  {
    ref: REFS.address2, label: "Prins Bernhardplein 200, Amsterdam, NL", kind: "Address",
    jurisdiction: "NL", designation: "none",
    aliases: [{ text: "Prins Bernhardplein 200, Amsterdam, NL", type: "legal_name", script: "Latn" }],
  },
  {
    ref: REFS.ofac, label: "US Department of the Treasury, OFAC", kind: "Jurisdiction",
    jurisdiction: "US", designation: "none",
    aliases: [{ text: "US Department of the Treasury, OFAC", type: "legal_name", script: "Latn" }],
  },
];

type DemoCategory = NonNullable<
  QueryEntityProperties["connection_groups"]
>[number]["category"];

interface DemoEdge {
  readonly id: number;
  readonly from: string;
  readonly to: string;
  readonly predicate: string;
  readonly label: string;
  readonly verb: string;
  readonly category: DemoCategory;
  readonly percentage?: number;
  readonly unknown?: string;
  readonly validFrom?: string;
  readonly role?: string;
}

export const EDGES: readonly DemoEdge[] = [
  {
    id: 1, from: REFS.uralmet, to: REFS.severstal, predicate: "DIRECT_PARENT_OF",
    label: "Direct parent of", verb: "is the direct parent of", category: "Parents",
    percentage: 74.5, validFrom: "2016-04-01",
  },
  {
    id: 2, from: REFS.severstal, to: REFS.arktika, predicate: "DIRECT_PARENT_OF",
    label: "Direct parent of", verb: "is the direct parent of", category: "Parents",
    percentage: 100, validFrom: "2011-09-14",
  },
  {
    id: 3, from: REFS.uralmet, to: REFS.arktika, predicate: "ULTIMATE_PARENT_OF",
    label: "Ultimate parent of", verb: "is the ultimate parent of", category: "Parents",
    unknown: "The register publishes the chain, not a consolidated share.",
  },
  {
    id: 4, from: REFS.volkov, to: REFS.uralmet, predicate: "DIRECTOR_OF",
    label: "Director of", verb: "is a director of", category: "Leadership & Management",
    unknown: "A board seat is not an ownership share.", validFrom: "2019-06-01",
    role: "Chair of the Supervisory Board",
  },
  {
    id: 5, from: REFS.kuznetsova, to: REFS.uralmet, predicate: "OFFICER_OF",
    label: "Officer of", verb: "is an officer of", category: "Leadership & Management",
    unknown: "A role is not an ownership share.", validFrom: "2021-03-15",
    role: "Chief Financial Officer",
  },
  {
    id: 6, from: REFS.remtrans, to: REFS.uralmet, predicate: "OWNED_OR_CONTROLLED_BY",
    label: "Owned or controlled by", verb: "is owned or controlled by",
    category: "Ownership, Control & Organizational Structure", percentage: 26.1,
    validFrom: "2002-09-20",
  },
  {
    id: 7, from: REFS.uralmet, to: REFS.bancoNorte, predicate: "ACTING_FOR",
    label: "Acting for", verb: "is acting for or on behalf of",
    category: "Facilitation & Support",
    unknown: "The relation is published without a share.",
  },
  {
    id: 8, from: REFS.uralmetTrading, to: REFS.uralmet, predicate: "OWNED_OR_CONTROLLED_BY",
    label: "Owned or controlled by", verb: "is owned or controlled by",
    category: "Ownership, Control & Organizational Structure", percentage: 100,
    validFrom: "2018-11-02",
  },
  {
    id: 9, from: REFS.uralmet, to: REFS.address1, predicate: "REGISTERED_AT",
    label: "Registered at", verb: "is registered at", category: "Contact Information",
    unknown: "An address is not an ownership relationship.",
  },
  {
    id: 10, from: REFS.severstal, to: REFS.address2, predicate: "REGISTERED_AT",
    label: "Registered at", verb: "is registered at", category: "Contact Information",
    unknown: "An address is not an ownership relationship.",
  },
  {
    id: 11, from: REFS.arktika, to: REFS.address2, predicate: "REGISTERED_AT",
    label: "Registered at", verb: "is registered at", category: "Contact Information",
    unknown: "An address is not an ownership relationship.",
  },
  {
    id: 12, from: REFS.volkov, to: REFS.ofac, predicate: "DESIGNATED_BY",
    label: "Designated by", verb: "is designated by", category: "Activities",
    unknown: "A designation is not an ownership relationship.", validFrom: "2022-02-24",
  },
  {
    id: 13, from: REFS.uralmet, to: REFS.ofac, predicate: "DESIGNATED_BY",
    label: "Designated by", verb: "is designated by", category: "Activities",
    unknown: "A designation is not an ownership relationship.", validFrom: "2022-05-08",
  },
  {
    id: 14, from: REFS.volkov, to: REFS.kuznetsova, predicate: "FAMILY_MEMBER_OF",
    label: "Family member of", verb: "is a family member of", category: "Business Associates",
    unknown: "A family relation is not an ownership share.",
  },
];

/** `NODES` is a non-empty literal, but the compiler cannot know that from an index. */
const FALLBACK: DemoNode = NODES[0] as DemoNode;

export const EVIDENCE: Readonly<Record<string, GraphEvidence>> = Object.fromEntries(
  EDGES.map((edge) => [
    V(edge.id),
    {
      evidence_id: V(edge.id),
      quoted_text:
        `Illustrative retained span for "${edge.label}" — demo data, not a real source excerpt.`,
      source_url: "https://demo.invalid/illustrative-register-record",
      // The live evidence endpoint always names its source; omitting these here made demo
      // exports and the citation drawer read "not recorded" for a span the fixture does in
      // fact attribute. `source_id` matches the citation list's `source_ref`.
      source_id: S(1),
      source_kind: "Illustrative company register (demo)",
      terms_url: null,
      start_offset: 0,
      end_offset: 64,
    } as GraphEvidence,
  ]),
);

export const NODE_EVIDENCE = (ref: string): string => V(1000 + NODES.findIndex((n) => n.ref === ref));

/** Each alias needs its own evidence id: they are separate retained values, not one. */
export const ALIAS_EVIDENCE = (ref: string, index: number): string =>
  V(2000 + NODES.findIndex((n) => n.ref === ref) * 20 + index);

export function neighborhoodFor(entityRef: string, depth: 1 | 2): QueryNeighborhood {
  const direct = EDGES.filter((edge) => edge.from === entityRef || edge.to === entityRef);
  const reached = new Set<string>([entityRef, ...direct.flatMap((e) => [e.from, e.to])]);
  const edges = depth === 1
    ? direct
    : EDGES.filter((edge) => reached.has(edge.from) || reached.has(edge.to));
  const refs = new Set<string>([entityRef, ...edges.flatMap((e) => [e.from, e.to])]);

  return {
    document_type: "NEIGHBORHOOD_RESULT",
    schema_version: "1.1.0",
    entity_ref: entityRef,
    as_of: new Date().toISOString(),
    depth,
    truncated: false,
    nodes: NODES.filter((node) => refs.has(node.ref)).map((node) => ({
      entity_ref: node.ref,
      entity_type: node.kind,
      identity_state: "resolved",
      label: node.label,
      label_evidence_id: NODE_EVIDENCE(node.ref),
      distance: node.ref === entityRef ? 0 : 1,
      jurisdiction: node.jurisdiction,
      designation_status: node.designation,
    })),
    edges: edges.map((edge) => ({
      fact_id: F(edge.id),
      version_no: 1,
      from_entity_ref: edge.from,
      to_entity_ref: edge.to,
      predicate: edge.predicate,
      predicate_label: edge.label,
      predicate_category: edge.category,
      direction_verb: edge.verb,
      carries_share: edge.percentage !== undefined || edge.category === "Parents"
        || edge.category === "Ownership, Control & Organizational Structure",
      valid_from: edge.validFrom ?? null,
      valid_to: null,
      status: "accepted" as const,
      evidence_ids: [V(edge.id)],
      ...(edge.percentage === undefined
        ? { percentage_unknown_reason: edge.unknown ?? "Not published." }
        : { percentage: edge.percentage }),
    })),
  };
}

export function searchFor(query: string): QuerySearch {
  const needle = query.trim().toLowerCase();
  const matches = NODES.flatMap((node) =>
    node.aliases
      .filter((alias) => alias.text.toLowerCase().includes(needle))
      .map((alias) => ({
        entity_ref: node.ref,
        label: alias.text,
        alias_type: alias.type as "legal_name",
        script: alias.script,
        language: null,
        valid_from: null,
        valid_to: null,
        evidence_id: ALIAS_EVIDENCE(node.ref, node.aliases.indexOf(alias)),
        entity_type: node.kind,
        identity_state: "resolved",
        jurisdiction: node.jurisdiction,
        lei: null,
        designation_status: node.designation,
        score: alias.type === "legal_name" ? 1.5 : 1,
      })),
  );
  const kind_counts: Record<string, number> = {};
  for (const match of matches) kind_counts[match.entity_type] = (kind_counts[match.entity_type] ?? 0) + 1;

  return matches.length === 0
    ? { document_type: "SEARCH_RESULT", schema_version: "1.1.0", outcome: "no_match", matches: [], kind_counts: {} }
    : { document_type: "SEARCH_RESULT", schema_version: "1.1.0", outcome: "matched", matches, kind_counts };
}

export function propertiesFor(entityRef: string): QueryEntityProperties {
  const node = NODES.find((candidate) => candidate.ref === entityRef) ?? FALLBACK;
  const related = EDGES.filter((edge) => edge.from === node.ref || edge.to === node.ref);
  const byCategory = new Map<string, typeof related>();
  for (const edge of related) {
    const list = byCategory.get(edge.category) ?? [];
    list.push(edge);
    byCategory.set(edge.category, list);
  }

  return {
    document_type: "ENTITY_PROPERTIES_RESULT",
    schema_version: "1.0.0",
    entity_ref: node.ref,
    as_of: new Date().toISOString(),
    entity: {
      entity_ref: node.ref,
      entity_type: node.kind,
      identity_state: "resolved",
      label: node.label,
      label_evidence_id: NODE_EVIDENCE(node.ref),
      jurisdiction: node.jurisdiction,
      designation_status: node.designation,
    },
    properties: [
      ...node.aliases.map((alias, index) => ({
        group: "names" as const,
        key: alias.type,
        label: alias.type.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()),
        value: alias.text,
        evidence_id: ALIAS_EVIDENCE(node.ref, index),
        valid_from: null,
        valid_to: null,
      })),
      ...(node.jurisdiction
        ? [{
            group: "status" as const, key: "jurisdiction", label: "Jurisdiction",
            value: node.jurisdiction, evidence_id: NODE_EVIDENCE(node.ref),
            valid_from: null, valid_to: null,
          }]
        : []),
    ],
    connection_groups: [...byCategory.entries()].map(([category, edges]) => ({
      category: category as DemoCategory,
      count: edges.length,
      connections: edges.map((edge) => {
        const outbound = edge.from === node.ref;
        const otherRef = outbound ? edge.to : edge.from;
        const other = NODES.find((candidate) => candidate.ref === otherRef) ?? FALLBACK;
        return {
          fact_id: F(edge.id),
          version_no: 1,
          predicate: edge.predicate,
          predicate_label: edge.label,
          direction: outbound ? ("outbound" as const) : ("inbound" as const),
          neighbour_ref: other.ref,
          neighbour_label: other.label,
          neighbour_type: other.kind,
          neighbour_designation_status: other.designation,
          role_title: edge.role ?? null,
          evidence_ids: [V(edge.id)],
          valid_from: edge.validFrom ?? null,
          valid_to: null,
          ...(edge.percentage === undefined
            ? { percentage_unknown_reason: edge.unknown ?? "Not published." }
            : { percentage: edge.percentage }),
        };
      }),
    })),
    designations: node.designation === "designated"
      ? [
          { authority: "OFAC", authority_label: "US Department of the Treasury, OFAC",
            programme: "DEMO-EO00000", listed_on: "2022-02-24", basis: "identifier_confirmed" as const,
            identifier: "LEI:DEMO0000000000000000", evidence_id: V(12) },
          { authority: "EU", authority_label: "Council of the European Union",
            programme: "DEMO-REG-0000", listed_on: "2022-03-15", basis: "identifier_confirmed" as const,
            identifier: "LEI:DEMO0000000000000000", evidence_id: V(12) },
          { authority: "UK", authority_label: "UK Office of Financial Sanctions Implementation",
            programme: "DEMO-UK-0000", listed_on: "2022-04-01", basis: "identifier_confirmed" as const,
            identifier: "LEI:DEMO0000000000000000", evidence_id: V(12) },
        ]
      : [],
    unresolved_candidates: node.designation === "unresolved_candidate"
      ? [{
          label: node.label, authority: "OFAC", programme: "DEMO-EO00000",
          reason:
            "Name overlap only. No shared stable identifier confirms that the designated party " +
            "is this company, so no designation is attached and no edge is drawn.",
          evidence_id: NODE_EVIDENCE(node.ref),
        }]
      : [],
    citations: [
      { source_ref: S(1), source_name: "Illustrative company register (demo)",
        document_version_ref: D(1), retrieved_at: "2026-09-01T00:00:00Z",
        locator: "https://demo.invalid/register/record", evidence_ids: [NODE_EVIDENCE(node.ref)] },
      { source_ref: S(2), source_name: "Illustrative sanctions list (demo)",
        document_version_ref: D(2), retrieved_at: "2026-09-08T00:00:00Z",
        locator: "https://demo.invalid/sanctions/export", evidence_ids: [V(12)] },
    ],
    history: [
      ...related.slice(0, 6).map((edge) => ({
        fact_id: F(edge.id),
        // The parent fact was revised, so what holds today is its second version.
        version_no: edge.id === 1 ? 2 : 1,
        predicate: edge.predicate,
        predicate_label: edge.label, status: "accepted" as const,
        recorded_from: "2026-09-01T00:00:00Z", recorded_to: null,
        evidence_ids: [V(edge.id)],
      })),
      // The belief it replaced, so History shows what changed rather than only what holds.
      { fact_id: F(1), version_no: 1, predicate: "DIRECT_PARENT_OF",
        predicate_label: "Direct parent of", status: "superseded" as const,
        recorded_from: "2024-01-10T00:00:00Z", recorded_to: "2026-09-01T00:00:00Z",
        change_cause: "The register published a revised shareholding.",
        evidence_ids: [V(1)] },
    ],
  };
}
