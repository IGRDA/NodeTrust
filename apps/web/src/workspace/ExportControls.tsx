import { useCallback, useEffect, useState } from "react";

import type {
  QueryNeighborhoodEdge,
  QueryNeighborhoodNode,
} from "../../../../packages/contracts-codegen/generated/typescript/index";
import { useDismiss } from "../shell/useDismiss";
import type { TemporalPosition, WorkspaceDataSource } from "./dataSource";
import { buildExportModel, downloadFile, fileStem, graphDataUrl, toCsv, toPrintableHtml } from "./exporter";

interface ExportControlsProps {
  readonly position: TemporalPosition;
  readonly getGraphImage: () => Blob | null;
  readonly source: WorkspaceDataSource;
  readonly nodes: readonly QueryNeighborhoodNode[];
  readonly edges: readonly QueryNeighborhoodEdge[];
  readonly selectedRef: string | null;
}

type Format = "csv" | "html" | "png" | "json";

export function ExportControls({ source, nodes, edges, selectedRef, position, getGraphImage }: ExportControlsProps) {
  const [busy, setBusy] = useState<Format | null>(null);
  const [note, setNote] = useState<string | null>(null);

  // Reset the receipt when the temporal position changes.
  useEffect(() => setNote(null), [source]);

  const run = useCallback(
    async (format: Format) => {
      setBusy(format);
      setNote(null);
      try {
        if (format === "png") {
          const image = getGraphImage();
          if (!image) throw new Error("Graph renderer unavailable");
          downloadFile("nodetrust-graph.png", "image/png", image);
          setNote("Current graph view exported.");
          return;
        }
        if (format === "json") {
          // Portable bookmarks carry refs and clocks, never accepted facts or cached labels.
          downloadFile("nodetrust-investigation.json", "application/json", JSON.stringify({ schema: 3, investigations: [{
            id: crypto.randomUUID(), name: "Exported investigation", mode: source.mode,
            node_refs: nodes.map(node => node.entity_ref), selected_ref: selectedRef,
            filters: {}, world_at: position.worldAsOf, belief_at: position.beliefAsOf,
            citation_chain_ids: [], saved_at: new Date().toISOString(), policy_revision: source.policyRevision,
          }] }, null, 2));
          setNote("Investigation refs and clocks exported without cached facts.");
          return;
        }
        // The export is built from the loaded working set plus a fresh resolution of every
        // evidence id it references. Nothing is read from a cache the analyst cannot see.
        const model = await buildExportModel(source, nodes, edges, selectedRef);
        const stem = fileStem(model);
        if (format === "csv") {
          downloadFile(`${stem}-relationships.csv`, "text/csv;charset=utf-8", toCsv(model));
          setNote(`${model.rows.length} relationships exported, each with its evidence id.`);
        } else {
          const image = getGraphImage();
          const graph = image ? await graphDataUrl(image) : undefined;
          downloadFile(
            `${stem}-finding.html`,
            "text/html;charset=utf-8",
            toPrintableHtml(model, graph),
          );
          setNote(`Report exported with ${model.citations.length} citations. Open it and print.`);
        }
      } catch {
        setNote("The export could not be assembled. Nothing was written.");
      } finally {
        setBusy(null);
      }
    },
    [edges, nodes, selectedRef, source, position, getGraphImage],
  );

  const empty = nodes.length === 0;
  const ref = useDismiss();

  return (
    <details ref={ref} className="popover export-controls" data-testid="export-controls">
      <summary data-testid="export-toggle">Export ▾</summary>
      <div className="popover-panel menu">
        <button
          type="button"
          className="menu-item"
          disabled={empty || busy !== null}
          data-testid="export-html"
          title="A printable finding: the entity, its properties, its connections and its citations"
          onClick={() => void run("html")}
        >
          <span>{busy === "html" ? "Preparing…" : "Printable report"}</span>
          <small>Graph, properties, connections and citations</small>
        </button>
        <button
          type="button"
          className="menu-item"
          disabled={empty || busy !== null}
          data-testid="export-csv"
          title="Relationships on the canvas, one row per relationship, with evidence ids"
          onClick={() => void run("csv")}
        >
          <span>{busy === "csv" ? "Preparing…" : "Relationships (CSV)"}</span>
          <small>One row per relationship, with evidence ids</small>
        </button>
        <button type="button" className="menu-item" disabled={empty || busy !== null} data-testid="export-png" onClick={() => void run("png")}><span>Graph image (PNG)</span><small>Current view</small></button>
        <button type="button" className="menu-item" disabled={empty || busy !== null} data-testid="export-json" onClick={() => void run("json")}><span>Investigation file (JSON)</span><small>Refs and clocks, no cached facts</small></button>
        {empty ? <p className="export-note">Place something on the canvas to export it.</p> : null}
        {note !== null ? (
          <p className="export-note" role="status" data-testid="export-note">
            {note}
          </p>
        ) : null}
      </div>
    </details>
  );
}
