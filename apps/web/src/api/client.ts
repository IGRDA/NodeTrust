import { readJsonResponse } from "./http";
import type {
  CitationChain,
  CitationChainEvidenceSpan,
  QueryDeltaChangeBase,
  QueryDeltaResult,
  QueryProfile,
  QueryProfileAcceptedFact,
  QueryProfileCoverage,
  QueryProfileExplicitUnknown,
  QueryAskAssertion,
  QueryAskRequest,
  QueryPathHop,
  QueryAskResult,
  QueryPathRequest,
  QueryPathResult,
  QueryScreenRequest,
  QueryScreenResult,
  QueryScreenRow,
  QueryNeighborhood,
  QueryNeighborhoodEdge,
  QueryNeighborhoodNode,
  QuerySearch,
  RunEnvelope,
} from "../../../../packages/contracts-codegen/generated/typescript/index";



/**
 * FR-115 defect 1. This client used to read a summary field PROFILE does not serve; the served
 * field is `exposure`, so `ExposureBand` could never render against the real API. The generated
 * contract already types it, so the alias below exists only to keep call sites reading naturally.
 */
export type ProfileWithExposure = QueryProfile;

/**
 * FR-115 defect 3. The client modelled `status`/`lower`/`upper`/`paths[].edges` and a string
 * `weakest_hop`; `QueryPath` serves `outcome`, `ordered_hops`, `exposure_derivation` and an
 * integer hop index, which is why `PathPage` rendered `NaN%`.
 */
/**
 * FR-115, same defect class as the five it repaired: a hand-modelled shape drifts from the one
 * the API serves and nothing detects it. `citation_chain` is a `CitationChain` object, not a
 * list of identifiers — the page that assumed otherwise rendered `[object Object]`.
 */
export type PathHop = QueryPathHop;

/**
 * SCREEN's served row. The hand-written version declared `evidence` and `ambiguities`, which
 * SCREEN has never returned, and typed `priority` as a string when it is a number.
 */
export type ScreenRow = QueryScreenRow;


/**
 * FR-115 defect 2. `QueryAsk` is a closed contract with no audit-trail field, so the trail
 * component could never render against the real API and has been removed. This shape is kept
 * unexported so the removal is visible in review rather than silent.
 */
interface RemovedAskTrailEntry {
  readonly fact_id: string;
  readonly citation_chain_id: string;
  readonly evidence_id: string;
  readonly recorded_at: string;
}

export type {
  CitationChain,
  CitationChainEvidenceSpan,
  QueryDeltaChangeBase,
  QueryDeltaResult,
  QueryProfile,
  QueryProfileAcceptedFact,
  QueryProfileCoverage,
  QueryProfileExplicitUnknown,
  QueryAskAssertion,
  QueryAskRequest,
  QueryPathHop,
  QueryAskResult,
  QueryPathRequest,
  QueryPathResult,
  QueryScreenRequest,
  QueryScreenResult,
  QueryScreenRow,
  QueryNeighborhood,
  QueryNeighborhoodEdge,
  QueryNeighborhoodNode,
  QuerySearch,
  RunEnvelope,
};

export interface GraphEvidence {
  readonly evidence_id: string;
  readonly start_offset: number;
  readonly end_offset: number;
  readonly quoted_text: string;
  readonly source_url: string;
  readonly source_id: string;
  readonly source_kind: string;
  readonly terms_url: string | null;
}

async function getJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const request: RequestInit = {
    headers: { Accept: "application/json" },
    ...(signal === undefined ? {} : { signal }),
  };
  const response = await fetch(url, request);
  return readJsonResponse<T>(response);
}

async function postJson<T>(url: string, body: object): Promise<T> {
  const response = await fetch(url, {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return readJsonResponse<T>(response);
}

export function fetchProfile(
  entityRef: string,
  asOf: string | null,
  signal: AbortSignal,
): Promise<ProfileWithExposure> {
  const endpoint = asOf === null
    ? `/api/v1/profile/${encodeURIComponent(entityRef)}`
    : `/api/v1/profiles/${encodeURIComponent(entityRef)}?as_of=${encodeURIComponent(asOf)}`;
  return getJson<ProfileWithExposure>(
    endpoint,
    signal,
  );
}

export function searchEntities(query: string, signal?: AbortSignal): Promise<QuerySearch> {
  return getJson<QuerySearch>(`/api/v1/search?q=${encodeURIComponent(query)}`, signal);
}

export function fetchNeighborhood(
  entityRef: string,
  depth: 1 | 2,
  signal?: AbortSignal,
): Promise<QueryNeighborhood> {
  return getJson<QueryNeighborhood>(
    `/api/v1/neighborhood/${encodeURIComponent(entityRef)}?depth=${depth}`,
    signal,
  );
}

export function fetchGraphEvidence(evidenceId: string, signal?: AbortSignal): Promise<GraphEvidence> {
  return getJson<GraphEvidence>(`/api/v1/evidence/${encodeURIComponent(evidenceId)}`, signal);
}

export interface ResearchOutcome {
  readonly name: string;
  readonly outcome: string;
  readonly run_id: string;
}

export function submitResearch(
  names: readonly string[],
): Promise<{ readonly outcomes: readonly ResearchOutcome[] }> {
  return postJson("/api/v1/research", { names });
}

export function fetchRunStatus(runId: string, signal?: AbortSignal): Promise<RunEnvelope> {
  return getJson<RunEnvelope>(`/api/v1/runs/${encodeURIComponent(runId)}`, signal);
}

export function fetchPath(
  sourceEntityRef: string,
  targetEntityRef: string,
  asOf: string,
  signal: AbortSignal,
  temporalView: QueryPathRequest["temporal_view"] = "world",
): Promise<QueryPathResult> {
  const request: QueryPathRequest = {
    document_type: "PATH_REQUEST",
    schema_version: "1.0.0",
    source_entity_ref: sourceEntityRef,
    target_entity_ref: targetEntityRef,
    as_of: asOf,
    temporal_view: temporalView,
  };
  const query = new URLSearchParams({
    source_entity_ref: request.source_entity_ref,
    target_entity_ref: request.target_entity_ref,
    as_of: request.as_of,
    temporal_view: request.temporal_view,
  });
  return getJson<QueryPathResult>(`/api/v1/path?${query.toString()}`, signal);
}

export function registerWatchTarget(target: string): Promise<{ readonly status: string }> {
  return postJson<{ readonly status: string }>("/api/v1/watch-targets", { target });
}

export function screenPortfolio(items: readonly string[]): Promise<QueryScreenResult> {
  const request: QueryScreenRequest = {
    document_type: "SCREEN_REQUEST",
    schema_version: "1.0.0",
    entity_refs: items,
    as_of: new Date().toISOString(),
    topics: [],
  };
  return postJson<QueryScreenResult>("/api/v1/screen", request);
}

export function askQuestion(question: string, asOf: string): Promise<QueryAskResult> {
  const request: QueryAskRequest = {
    document_type: "ASK_REQUEST",
    schema_version: "1.0.0",
    question,
    as_of: asOf,
    scope: [],
  };
  return postJson<QueryAskResult>("/api/v1/ask", request);
}

export function fetchDelta(
  entityRef: string,
  from: string,
  to: string,
  temporalView: "world" | "belief",
  signal: AbortSignal,
): Promise<QueryDeltaResult> {
  const query = new URLSearchParams({ from, to, temporal_view: temporalView });
  return getJson<QueryDeltaResult>(
    `/api/v1/deltas/${encodeURIComponent(entityRef)}?${query.toString()}`,
    signal,
  );
}

export function fetchAcceptedFactExplanation(
  factId: string,
  version: number,
  signal?: AbortSignal,
): Promise<CitationChain> {
  const query = new URLSearchParams({ version: String(version) });
  return getJson<CitationChain>(
    `/api/v1/facts/${encodeURIComponent(factId)}/explanation?${query.toString()}`,
    signal,
  );
}

export async function fetchEvidenceContent(
  factId: string,
  version: number,
  evidenceId: string,
): Promise<string> {
  const response = await fetch(
    `/api/v1/facts/${encodeURIComponent(factId)}/versions/${encodeURIComponent(String(version))}/evidence/${encodeURIComponent(evidenceId)}/content`,
    { headers: { Accept: "*/*" } },
  );
  if (!response.ok) {
    throw new Error(`Request failed with status ${response.status}`);
  }
  return response.text();
}

