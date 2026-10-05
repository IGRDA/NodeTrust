import { readJsonResponse } from "../api/http";
import type {
  EntityIntelligence,
  QueryEntityProperties,
  QueryNeighborhood,
  QuerySearch,
} from "../../../../packages/contracts-codegen/generated/typescript/index";
import { fetchAcceptedFactExplanation, fetchEvidenceContent, fetchGraphEvidence, type CitationChain, type GraphEvidence } from "../api/client";

export type WorkspaceMode = "live";

/** Accepted knowledge is read through the live API. Tests inject their own transport. */
export interface WorkspaceDataSource {
  readonly mode: WorkspaceMode;
  readonly policyRevision?: number | null;
  intelligence(entityRef: string, signal?: AbortSignal): Promise<EntityIntelligence>;
  search(query: string, signal?: AbortSignal): Promise<QuerySearch>;
  neighborhood(entityRef: string, depth: 1 | 2, signal?: AbortSignal): Promise<QueryNeighborhood>;
  properties(entityRef: string, signal?: AbortSignal): Promise<QueryEntityProperties>;
  evidence(evidenceId: string, signal?: AbortSignal): Promise<GraphEvidence>;
  explanation(factId: string, version: number): Promise<CitationChain>;
  document(factId: string, version: number, evidenceId: string): Promise<string>;
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const init: RequestInit = { headers: { accept: "application/json" } };
  if (signal !== undefined) init.signal = signal;
  const response = await fetch(path, init);
  return readJsonResponse<T>(response);
}

/**
 * DOM-003's two clocks, stated on every request.
 *
 * The API refuses to default either one, and it is right to: "what was true then" and "what we
 * believed then" are independent, and a server-side default silently picks one reading of a
 * question the analyst asked. The workspace therefore always says where it is standing — which
 * also means a screenshot of this UI can always be reproduced, because its temporal position is
 * in the request rather than in the moment it happened to be taken.
 */
export interface TemporalPosition {
  /** World time: when the fact was true. */
  readonly worldAsOf: string;
  /** Belief time: when we knew it. */
  readonly beliefAsOf: string;
}

export function nowPosition(): TemporalPosition {
  const now = new Date().toISOString();
  return { worldAsOf: now, beliefAsOf: now };
}

function clocks(at: TemporalPosition): string {
  return (
    `world_as_of=${encodeURIComponent(at.worldAsOf)}` +
    `&belief_as_of=${encodeURIComponent(at.beliefAsOf)}`
  );
}

export function createLiveDataSource(at: TemporalPosition, policyRevision: number | null = null): WorkspaceDataSource {
  return {
    mode: "live",
    policyRevision,
    intelligence: (entityRef, signal) => getJson<EntityIntelligence>(
      `/api/v1/entities/${encodeURIComponent(entityRef)}/intelligence?${clocks(at)}${policyRevision ? `&policy_revision=${policyRevision}` : ""}`, signal),
    search: (query, signal) =>
      getJson<QuerySearch>(
        `/api/v1/search?q=${encodeURIComponent(query)}&limit=50&${clocks(at)}`,
        signal,
      ),
    neighborhood: (entityRef, depth, signal) =>
      getJson<QueryNeighborhood>(
        `/api/v1/neighborhood/${encodeURIComponent(entityRef)}?depth=${depth}&${clocks(at)}`,
        signal,
      ),
    properties: (entityRef, signal) =>
      getJson<QueryEntityProperties>(
        `/api/v1/entities/${encodeURIComponent(entityRef)}/properties?${clocks(at)}`,
        signal,
      ),
    evidence: (evidenceId, signal) => fetchGraphEvidence(evidenceId, signal),
    explanation: fetchAcceptedFactExplanation,
    document: fetchEvidenceContent,
  };
}

/** The default position: the world now, as we believe it now. */
export const liveDataSource: WorkspaceDataSource = createLiveDataSource(nowPosition());
