import type { WorkspaceMode } from "./dataSource";

/**
 * A saved investigation is a *working set*, not a cached graph.
 *
 * What is written down is the minimum needed to ask the data source the same questions again:
 * which entities were on the canvas, which one was selected, and which source they came from.
 * Labels, percentages, evidence ids and every other fact are deliberately NOT stored — a
 * restore re-fetches them, so a reopened canvas can never show a fact the corpus has since
 * retired. Legacy synthetic refs are rejected before any live API request.
 *
 * Schema 3 adds the policy revision and preserves schema 2 bookmarks. Schema 2 retains the analytical state a restore cannot re-derive on its own:
 * which filters narrowed the working set, which world/belief instant it was read as of, and
 * which citation chains the analyst had actually examined. `citation_chain_ids` is what an
 * export checks before it will run — an investigation with none is not yet a finding.
 */
export interface SavedInvestigation {
  readonly id: string;
  readonly name: string;
  readonly mode: WorkspaceMode;
  readonly node_refs: readonly string[];
  readonly selected_ref: string | null;
  readonly filters: Readonly<Record<string, string>>;
  readonly world_at: string;
  readonly belief_at: string;
  readonly citation_chain_ids: readonly string[];
  readonly saved_at: string;
  readonly policy_revision: number | null;
}

const KEY = "nodetrust.workspace.investigations";
const SCHEMA = 3;

interface Envelope {
  readonly schema: number;
  readonly investigations: readonly SavedInvestigation[];
}

/**
 * Every storage access goes through these two helpers. A browser with site data blocked throws
 * on the *property access*, not only on the call, so the try/catch has to wrap the whole thing.
 */
function readRaw(): string | null {
  try {
    return window.localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

function writeRaw(value: string): boolean {
  try {
    window.localStorage.setItem(KEY, value);
    return true;
  } catch {
    // Blocked site data, a private window, or a full quota. The workspace keeps working; the
    // caller is told the save did not happen rather than being lied to.
    return false;
  }
}

/** Whether persistence is usable at all, so the UI can say so instead of failing silently. */
export function storageAvailable(): boolean {
  try {
    const probe = `${KEY}.probe`;
    window.localStorage.setItem(probe, "1");
    window.localStorage.removeItem(probe);
    return true;
  } catch {
    return false;
  }
}

function isMode(value: unknown): value is WorkspaceMode {
  // Legacy synthetic bookmarks must never resolve against accepted knowledge.
  return value === "live";
}

/** Stored JSON is untrusted input: another tab, an older build, or a hand-edited value. */
function parse(raw: string | null): readonly SavedInvestigation[] {
  if (raw === null) return [];
  let decoded: unknown;
  try {
    decoded = JSON.parse(raw);
  } catch {
    return [];
  }
  const envelope = decoded as Partial<Envelope> | null;
  if (envelope === null || typeof envelope !== "object") return [];
  if (envelope.schema !== SCHEMA && envelope.schema !== 2) return [];
  const list = envelope.investigations;
  if (!Array.isArray(list)) return [];
  return list.flatMap((entry: unknown) => {
    const candidate = entry as Partial<SavedInvestigation> | null;
    if (candidate === null || typeof candidate !== "object") return [];
    if (typeof candidate.id !== "string" || typeof candidate.name !== "string") return [];
    if (!isMode(candidate.mode)) return [];
    if (!Array.isArray(candidate.node_refs)) return [];
    const refs = candidate.node_refs.filter((ref): ref is string => typeof ref === "string");
    const filters =
      candidate.filters !== null && typeof candidate.filters === "object"
        ? Object.fromEntries(
            Object.entries(candidate.filters).filter(
              (pair): pair is [string, string] => typeof pair[1] === "string",
            ),
          )
        : {};
    const citationChainIds = Array.isArray(candidate.citation_chain_ids)
      ? candidate.citation_chain_ids.filter((ref): ref is string => typeof ref === "string")
      : [];
    return [
      {
        id: candidate.id,
        name: candidate.name,
        mode: candidate.mode,
        node_refs: refs,
        selected_ref: typeof candidate.selected_ref === "string" ? candidate.selected_ref : null,
        filters,
        world_at: typeof candidate.world_at === "string" ? candidate.world_at : "",
        belief_at: typeof candidate.belief_at === "string" ? candidate.belief_at : "",
        citation_chain_ids: citationChainIds,
        policy_revision: typeof candidate.policy_revision === "number" && Number.isInteger(candidate.policy_revision) && candidate.policy_revision > 0 ? candidate.policy_revision : null,
        saved_at: typeof candidate.saved_at === "string" ? candidate.saved_at : "",
      },
    ];
  });
}

/** Newest first, so the list reads as a history. */
export function listInvestigations(): readonly SavedInvestigation[] {
  return [...parse(readRaw())].sort((a, b) => b.saved_at.localeCompare(a.saved_at));
}

function persist(investigations: readonly SavedInvestigation[]): boolean {
  return writeRaw(JSON.stringify({ schema: SCHEMA, investigations } satisfies Envelope));
}

function newId(): string {
  try {
    return window.crypto.randomUUID();
  } catch {
    return `inv-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  }
}

export interface SaveRequest {
  readonly policy_revision?: number | null;
  readonly name: string;
  readonly mode: WorkspaceMode;
  readonly node_refs: readonly string[];
  readonly selected_ref: string | null;
  readonly filters?: Readonly<Record<string, string>>;
  readonly world_at?: string;
  readonly belief_at?: string;
  readonly citation_chain_ids?: readonly string[];
}

/**
 * Saves under a name. Re-saving the same name in the same mode overwrites, which is what an
 * analyst means by "save" the second time; the same name in the other mode is a different
 * investigation, because the refs mean something different for each source.
 *
 * `world_at`/`belief_at` default to the moment of saving: absent an explicit temporal
 * selection, both clocks read as of now (DOM-003). `filters` and `citation_chain_ids` default
 * to empty — nothing narrowed the set and nothing has been cited yet, which is what allows
 * `exportInvestigation` to refuse an uncited save honestly rather than guessing.
 */
export function saveInvestigation(request: SaveRequest): SavedInvestigation | null {
  const name = request.name.trim();
  if (name === "") return null;
  const existing = parse(readRaw());
  const previous = existing.find(
    (entry) => entry.name.toLowerCase() === name.toLowerCase() && entry.mode === request.mode,
  );
  const now = new Date().toISOString();
  const saved: SavedInvestigation = {
    id: previous?.id ?? newId(),
    name,
    mode: request.mode,
    node_refs: [...request.node_refs],
    selected_ref: request.selected_ref,
    filters: { ...(request.filters ?? previous?.filters ?? {}) },
    world_at: request.world_at ?? now,
    belief_at: request.belief_at ?? now,
    citation_chain_ids: [...(request.citation_chain_ids ?? previous?.citation_chain_ids ?? [])],
    saved_at: now,
    policy_revision: request.policy_revision ?? null,
  };
  const next = [...existing.filter((entry) => entry.id !== saved.id), saved];
  return persist(next) ? saved : null;
}

export function deleteInvestigation(id: string): boolean {
  const remaining = parse(readRaw()).filter((entry) => entry.id !== id);
  return persist(remaining);
}
