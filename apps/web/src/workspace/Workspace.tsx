import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type {
  CountryRiskPolicy,
  QueryNeighborhoodEdge,
  QueryNeighborhoodNode,
} from "../../../../packages/contracts-codegen/generated/typescript/index";
import { CitationDrawer, type EvidenceDocument } from "../components/CitationDrawer";
import {
  fetchRunStatus,
  submitResearch,
  type CitationChain,
  type GraphEvidence,
  type ResearchOutcome,
} from "../api/client";
import { CountryPolicyEditor, loadPolicy } from "./CountryRisk";
import { Canvas } from "./Canvas";
import { ExportControls } from "./ExportControls";
import { Inspector } from "./Inspector";
import { Investigations } from "./Investigations";
import { SearchRail } from "./SearchRail";
import { TemporalControls } from "./TemporalControls";
import {
  createLiveDataSource,
  nowPosition,
  type TemporalPosition,
} from "./dataSource";
import type { SavedInvestigation } from "./investigationStore";

const POLL_INTERVAL_MS = 2000;
const TERMINAL_STATES = new Set(["completed", "failed", "partial", "incomplete"]);

export function Workspace() {
  const imageExporter = useRef<(() => Blob) | null>(null);
  const registerImageExporter = useCallback((exporter: (() => Blob) | null) => { imageExporter.current = exporter; }, []);
  const getGraphImage = useCallback(() => imageExporter.current?.() ?? null, []);
  const [nodes, setNodes] = useState<readonly QueryNeighborhoodNode[]>([]);
  const [edges, setEdges] = useState<readonly QueryNeighborhoodEdge[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<GraphEvidence | null>(null);
  const [evidenceDocument, setEvidenceDocument] = useState<EvidenceDocument | null>(null);
  const [evidenceChain, setEvidenceChain] = useState<CitationChain | null>(null);
  const [evidenceError, setEvidenceError] = useState<string | null>(null);
  const evidenceRequest = useRef(0);
  const closeEvidence = useCallback(() => {
    evidenceRequest.current += 1;
    setEvidence(null);
    setEvidenceDocument(null);
    setEvidenceChain(null);
    setEvidenceError(null);
  }, []);
  const [error, setError] = useState<string | null>(null);
  const [research, setResearch] = useState<readonly ResearchOutcome[]>([]);
  const [runStatus, setRunStatus] = useState<Readonly<Record<string, string>>>({});
  const [pending, setPending] = useState<SavedInvestigation | null>(null);
  const [restoring, setRestoring] = useState(false);
  const [position, setPosition] = useState<TemporalPosition>(nowPosition);

  const [policy, setPolicy] = useState<CountryRiskPolicy | null>(null);
  const source = useMemo(() => createLiveDataSource(position, policy?.revision ?? null), [position, policy]);
  useEffect(() => { void loadPolicy().then(setPolicy).catch(() => setPolicy(null)); }, []);

  useEffect(() => {
    document.title = "NodeTrust";
    try { window.localStorage.removeItem("nodetrust.workspace.mode"); } catch { /* Storage is optional. */ }
  }, []);

  // Saved refs are re-fetched at both saved clocks; facts are never cached in bookmarks.
  useEffect(() => {
    if (pending === null) return undefined;
    const investigation = pending;
    let cancelled = false;
    setRestoring(true);
    setError(null);

    void (async () => {
      const wanted = new Set(investigation.node_refs);
      const foundNodes = new Map<string, QueryNeighborhoodNode>();
      const foundEdges = new Map<string, QueryNeighborhoodEdge>();
      const refs = [...wanted];

      for (let index = 0; index < refs.length; index += 5) {
        if (cancelled) return;
        const batch = refs.slice(index, index + 5);
        const settled = await Promise.allSettled(
          batch.map((ref) => source.neighborhood(ref, 1)),
        );
        for (const outcome of settled) {
          if (outcome.status !== "fulfilled") continue;
          for (const node of outcome.value.nodes ?? []) {
            if (wanted.has(node.entity_ref)) foundNodes.set(node.entity_ref, node);
          }
          for (const edge of outcome.value.edges ?? []) foundEdges.set(edge.fact_id, edge);
        }
      }
      if (cancelled) return;

      const restoredNodes = [...foundNodes.values()];
      const restoredEdges = [...foundEdges.values()].filter(
        (edge) => foundNodes.has(edge.from_entity_ref) && foundNodes.has(edge.to_entity_ref),
      );
      setNodes(restoredNodes);
      setEdges(restoredEdges);
      setSelected(
        investigation.selected_ref !== null && foundNodes.has(investigation.selected_ref)
          ? investigation.selected_ref
          : null,
      );
      const missing = wanted.size - foundNodes.size;
      if (missing > 0) {
        setError(
          `${missing} of ${wanted.size} saved entities are no longer in this corpus and were ` +
            `not restored.`,
        );
      }
      setRestoring(false);
      setPending(null);
    })();

    return () => {
      cancelled = true;
    };
  }, [pending, source]);

  const add = useCallback(
    async (entityRef: string, depth: 1 | 2 = 1) => {
      try {
        setError(null);
        const neighborhood = await source.neighborhood(entityRef, depth);
        setNodes((current) =>
          Array.from(
            new Map(
              [...current, ...(neighborhood.nodes ?? [])].map((node) => [node.entity_ref, node]),
            ).values(),
          ),
        );
        setEdges((current) =>
          Array.from(
            new Map(
              [...current, ...(neighborhood.edges ?? [])].map((edge) => [edge.fact_id, edge]),
            ).values(),
          ),
        );
        setSelected(entityRef);
      } catch {
        setError("That neighbourhood could not be loaded.");
      }
    },
    [source],
  );

  const expand = useCallback(
    async (entityRef: string) => {
      const before = nodes.length;
      await add(entityRef, 2);
      // A node with nothing further must say so, rather than appearing to do nothing.
      window.setTimeout(() => {
        setNodes((current) => {
          if (current.length === before) {
            setError("That node has no further recorded relationships.");
          }
          return current;
        });
      }, 0);
    },
    [add, nodes.length],
  );

  const openEvidence = useCallback(
    async (evidenceId: string, fact?: { fact_id: string; version_no: number }) => {
      closeEvidence();
      const request = evidenceRequest.current;
      try {
        const retained = await source.evidence(evidenceId);
        if (request !== evidenceRequest.current) return;
        setEvidence(retained);
      } catch {
        if (request === evidenceRequest.current) setError("The retained span is unavailable.");
        return;
      }
      if (!fact) return;
      try {
        const chain = await source.explanation(fact.fact_id, fact.version_no);
        if (request !== evidenceRequest.current) return;
        setEvidenceChain(chain);
        const span = chain.evidence_spans.find(item => item.evidence_id === evidenceId);
        if (!span) throw new Error("The fact does not reference this evidence span.");
        const text = await source.document(fact.fact_id, fact.version_no, evidenceId);
        if (request !== evidenceRequest.current) return;
        setEvidenceDocument({ chain, span, text });
      } catch {
        if (request === evidenceRequest.current) {
          setEvidenceError("The full citation chain could not be loaded. The retained span is still available.");
        }
      }
    },
    [source, closeEvidence],
  );

  const runResearch = useCallback(async (names: readonly string[]) => {
    if (names.length === 0) return;
    try {
      const response = await submitResearch(names);
      setResearch(response.outcomes);
      setRunStatus({});
    } catch {
      setError("Research could not be submitted.");
    }
  }, []);

  // Submitting a name only queues it; an analyst needs to see when it actually finishes.
  // `resolved` is local to this effect instance (one per submitted batch) rather than the
  // `runStatus` state, so a stale closure can never keep re-polling a run it already learned
  // reached a terminal state.
  useEffect(() => {
    const pollable = research.filter(
      (item) => typeof item.run_id === "string" && item.run_id !== "",
    );
    if (pollable.length === 0) return;
    const controller = new AbortController();
    const resolved = new Set<string>();
    let stopped = false;

    const poll = async () => {
      for (const item of pollable) {
        if (stopped || resolved.has(item.run_id)) continue;
        try {
          const envelope = await fetchRunStatus(item.run_id, controller.signal);
          if (stopped) return;
          setRunStatus((current) => ({ ...current, [item.run_id]: envelope.state.state }));
          if (TERMINAL_STATES.has(envelope.state.state)) {
            resolved.add(item.run_id);
          }
        } catch (failure: unknown) {
          if (failure instanceof DOMException && failure.name === "AbortError") return;
          // A transient network hiccup; the next tick retries rather than giving up.
        }
      }
    };

    void poll();
    const interval = window.setInterval(() => void poll(), POLL_INTERVAL_MS);
    return () => {
      stopped = true;
      controller.abort();
      window.clearInterval(interval);
    };
  }, [research]);

  return (
    <div className="workspace">
      <header className="page-bar workspace-bar" data-testid="workspace-bar">
        <span className="crumb">Explore</span>
        <span className="sep" aria-hidden="true">/</span>
        <Investigations
          mode="live"
          policyRevision={policy?.revision ?? null}
          nodeRefs={nodes.map((node) => node.entity_ref)}
          selectedRef={selected}
          position={position}
          restoring={restoring}
          onNew={() => { setNodes([]); setEdges([]); setSelected(null); closeEvidence(); setError(null); setPending(null); }}
          onOpen={(investigation) => {
            if (investigation.policy_revision) {
              void loadPolicy(investigation.policy_revision).then(value => { setPolicy(value); setPending(investigation); }).catch(() => setError("Saved country policy revision unavailable; investigation was not restored."));
            } else setPending(investigation);
            if (investigation.world_at !== "" && investigation.belief_at !== "") {
              setPosition({
                worldAsOf: investigation.world_at,
                beliefAsOf: investigation.belief_at,
              });
            }
          }}
        />
        <div className="workspace-bar-tools">
          <TemporalControls value={position} onChange={setPosition} />
          <CountryPolicyEditor policy={policy} onChange={setPolicy} />
          <ExportControls
            source={source}
            nodes={nodes}
            edges={edges}
            selectedRef={selected}
            position={position}
            getGraphImage={getGraphImage}
          />
        </div>
      </header>

      {error !== null ? (
        <p className="workspace-error" role="alert" onAnimationEnd={() => setError(null)}>
          {error}
        </p>
      ) : null}

      {research.length > 0 ? (
        <ul className="research-status" aria-label="Research status">
          {research.map((item) => {
            const status = runStatus[item.run_id] ?? item.outcome;
            const terminal = TERMINAL_STATES.has(status);
            return (
              <li key={item.name}>
                <span>{item.name}</span>
                <span
                  className={`outcome ${status}`}
                  data-testid="research-status"
                  aria-busy={!terminal}
                >
                  {terminal ? status : `${status}…`}
                </span>
              </li>
            );
          })}
        </ul>
      ) : null}

      <main className="panes">
        <SearchRail
          addedRefs={new Set(nodes.map(node => node.entity_ref))}
          policy={policy}
          source={source}
          selectedRef={selected}
          onAdd={(ref) => void add(ref)}
          onSelect={setSelected}
          onResearch={(names) => void runResearch(names)}
        />
        <Canvas
          policy={policy}
          nodes={nodes}
          edges={edges}
          selectedRef={selected}
          onExpand={(ref) => void expand(ref)}
          onSelect={setSelected}
          onImageExporter={registerImageExporter}
          onEdge={(edge) => void openEvidence(edge.evidence_ids[0] ?? "", edge)}
        />
        <Inspector
          policy={policy}
          addedRefs={new Set(nodes.map(node => node.entity_ref))}
          source={source}
          entityRef={selected}
          onClose={() => setSelected(null)}
          onAdd={(ref) => void add(ref)}
          onEvidence={(id, fact) => void openEvidence(id, fact)}
        />
      </main>

      <CitationDrawer
        evidence={evidenceDocument}
        loading={evidenceChain}
        graphEvidence={evidence}
        error={evidenceError}
        onClose={closeEvidence}
      />
    </div>
  );
}
