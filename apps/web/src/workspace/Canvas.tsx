import { useEffect, useMemo, useRef, useState } from "react";
import cytoscape, { type Core, type ElementDefinition } from "cytoscape";

import type {
  CountryRiskPolicy,
  QueryNeighborhoodEdge,
  QueryNeighborhoodNode,
} from "../../../../packages/contracts-codegen/generated/typescript/index";
import { readTokens } from "../shell/theme";
import { NodeIcon, nodeIconUrl } from "./NodeIcon";
import { CATEGORY_ORDER, KIND_ORDER } from "./kinds";

interface CanvasProps {
  readonly onImageExporter: (exporter: (() => Blob) | null) => void;
  readonly policy: CountryRiskPolicy | null;
  readonly nodes: readonly QueryNeighborhoodNode[];
  readonly edges: readonly QueryNeighborhoodEdge[];
  readonly selectedRef: string | null;
  readonly onExpand: (entityRef: string) => void;
  readonly onSelect: (entityRef: string) => void;
  readonly onEdge: (edge: QueryNeighborhoodEdge) => void;
}

/**
 * Edge label. `predicate_label` is served by the API from the CTR-003 registry (ADR-0064);
 * the percentage treatment is appended here because it is per-edge data, not a label.
 * INV-106 forbids composing the relationship name itself from the predicate id.
 */
function edgeLabel(edge: QueryNeighborhoodEdge): string {
  // `carries_share` comes from the registry's required qualifiers, so a company number does not
  // read "unknown %" merely because it shares a DOM-002 category with ownership relations.
  if (edge.carries_share !== true) return [edge.predicate_label, edge.qualifiers?.transaction_status, edge.qualifiers?.role_title].filter(Boolean).join(" · ");
  const share =
    edge.percentage === undefined || edge.percentage === null
      ? "unknown %"
      : `${edge.percentage}%`;
  return `${edge.predicate_label} · ${share}`;
}

/**
 * An ego network is a hub with a wide ring, which `cose` packs too tightly to label. Concentric
 * spreads that ring by distance from the selected node; `cose` is kept for the multi-hub case,
 * where concentric has no meaningful centre.
 */
function layoutFor(nodeCount: number): cytoscape.LayoutOptions {
  if (nodeCount <= 2) return { name: "grid", padding: 60, animate: false };
  return {
    name: "concentric",
    padding: 70,
    animate: false,
    avoidOverlap: true,
    minNodeSpacing: nodeCount > 24 ? 46 : nodeCount > 8 ? 80 : 130,
    concentric: (element: cytoscape.NodeSingular) => -Number(element.data("distance") ?? 1),
    levelWidth: () => 1,
  } as cytoscape.LayoutOptions;
}

function toggle(current: ReadonlySet<string>, value: string): ReadonlySet<string> {
  const next = new Set(current);
  if (next.has(value)) next.delete(value);
  else next.add(value);
  return next;
}

interface ChipProps {
  readonly name: string;
  readonly count: number;
  readonly hidden: boolean;
  readonly onToggle: () => void;
}

function FilterChip({ name, count, hidden, onToggle }: ChipProps) {
  return (
    <button
      type="button"
      className={`filter-chip${hidden ? " off" : ""}`}
      aria-pressed={!hidden}
      data-filter={name}
      title={hidden ? `Show ${name}` : `Hide ${name}`}
      onClick={onToggle}
    >
      {KIND_ORDER.includes(name) && <NodeIcon kind={name} />}
      <span className="filter-chip-name">{name}</span>
      <span className="filter-chip-count">{count}</span>
    </button>
  );
}

export function Canvas({
  policy, nodes, edges, selectedRef, onExpand, onSelect, onEdge, onImageExporter,
}: CanvasProps) {
  const container = useRef<HTMLDivElement>(null);
  const graph = useRef<Core | null>(null);
  const [hiddenKinds, setHiddenKinds] = useState<ReadonlySet<string>>(new Set());
  const [hiddenCategories, setHiddenCategories] = useState<ReadonlySet<string>>(new Set());

  // Only edges whose both endpoints are on the canvas can be drawn; counting the rest would
  // claim relationships the analyst cannot see.
  const drawable = useMemo(
    () =>
      edges.filter(
        (edge) =>
          nodes.some((node) => node.entity_ref === edge.from_entity_ref) &&
          nodes.some((node) => node.entity_ref === edge.to_entity_ref),
      ),
    [nodes, edges],
  );

  const kindCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const node of nodes) counts.set(node.entity_type, (counts.get(node.entity_type) ?? 0) + 1);
    return counts;
  }, [nodes]);

  const categoryCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const edge of drawable) {
      counts.set(edge.predicate_category, (counts.get(edge.predicate_category) ?? 0) + 1);
    }
    return counts;
  }, [drawable]);

  /**
   * Filtering is a view concern. It narrows what is drawn from the *loaded* working set and
   * never refetches, so nothing here can change what the analyst has gathered — clearing the
   * filters restores exactly the graph that was there before.
   */
  const visibleNodes = useMemo(
    () => nodes.filter((node) => !hiddenKinds.has(node.entity_type)),
    [nodes, hiddenKinds],
  );

  const visibleEdges = useMemo(() => {
    const shown = new Set(visibleNodes.map((node) => node.entity_ref));
    return drawable.filter(
      (edge) =>
        !hiddenCategories.has(edge.predicate_category) &&
        shown.has(edge.from_entity_ref) &&
        shown.has(edge.to_entity_ref),
    );
  }, [drawable, visibleNodes, hiddenCategories]);

  // A filter belongs to a canvas. When the canvas empties — an investigation
  // being opened — a "Filtered view, 0 hidden" caption over nothing is noise at best and, once
  // something is placed again, a filter the analyst never set.
  useEffect(() => {
    if (nodes.length > 0) return;
    setHiddenKinds((current) => (current.size === 0 ? current : new Set()));
    setHiddenCategories((current) => (current.size === 0 ? current : new Set()));
  }, [nodes.length]);

  const hiddenNodeCount = nodes.length - visibleNodes.length;
  const hiddenEdgeCount = drawable.length - visibleEdges.length;
  const filtering = hiddenKinds.size > 0 || hiddenCategories.size > 0;

  useEffect(() => {
    if (container.current === null) return undefined;
    // Cytoscape paints to a canvas, so resolve the shared CSS palette before rendering.
    const color = readTokens(["bg", "panel", "line2", "ink", "ink2", "ink3", "accent", "accentSoft", "red", "amber"] as const);
    const elements: ElementDefinition[] = [
      ...visibleNodes.map((node) => ({
        data: {
          id: node.entity_ref,
          label: `${node.label}${policy?.ratings.some(r => r.country_code === node.jurisdiction && r.level !== "unrated") ? ` · ${node.jurisdiction} (${policy.ratings.find(r => r.country_code === node.jurisdiction)?.level === "red" ? "high" : "elevated"} country policy)` : ""}`,
          kind: node.entity_type,
          risk: policy?.ratings.find(r => r.country_code === node.jurisdiction)?.level ?? "unrated",
          distance: node.distance,
          designated: node.designation_status === "designated" ? "yes" : "no",
          candidate: node.designation_status === "unresolved_candidate" ? "yes" : "no",
        },
      })),
      ...visibleEdges.map((edge) => ({
          data: {
            id: edge.fact_id,
            source: edge.from_entity_ref,
            target: edge.to_entity_ref,
            label: edgeLabel(edge),
            // Links touching a designated party, and shares nobody has evidenced, are drawn
            // distinctly so neither reads as an ordinary relationship.
            risky: visibleNodes.some(
              (node) =>
                node.designation_status === "designated" &&
                (node.entity_ref === edge.from_entity_ref || node.entity_ref === edge.to_entity_ref),
            ) ? "yes" : "no",
            unknownShare:
              edge.carries_share === true && (edge.percentage === undefined || edge.percentage === null)
                ? "yes"
                : "no",
          },
      })),
    ];

    const instance = cytoscape({
      container: container.current,
      elements,
      style: [
        {
          selector: "node",
          style: {
            width: 42,
            height: 42,
            "background-color": color.panel,
            "background-image": (element: cytoscape.NodeSingular) =>
              nodeIconUrl(element.data("kind") as string, color.ink2),
            "background-width": "48%",
            "background-height": "48%",
            label: "data(label)",
            "font-size": 11.5,
            "font-weight": 500,
            "font-family": "Geist, system-ui, sans-serif",
            color: color.ink,
            "text-valign": "bottom",
            "text-halign": "center",
            "text-margin-y": 6,
            "text-wrap": "ellipsis",
            "text-max-width": "150px",
            // A label under the node with an opaque plate: an ego network puts many nodes at
            // one radius, and side-set labels collide into an unreadable stack.
            "text-background-color": color.bg,
            "text-background-opacity": 1,
            "text-background-padding": "2px",
            "text-background-shape": "roundrectangle",
            "border-width": 1,
            "border-color": color.line2,
          },
        },
        { selector: 'node[risk = "red"]', style: { "underlay-color": color.red, "underlay-opacity": 0.18, "underlay-padding": 6, "underlay-shape": "ellipse" } },
        { selector: 'node[risk = "yellow"]', style: { "underlay-color": color.amber, "underlay-opacity": 0.2, "underlay-padding": 6, "underlay-shape": "ellipse" } },
        {
          selector: 'node[designated = "yes"]',
          style: { "border-color": color.red, "border-width": 2 },
        },
        {
          selector: 'node[candidate = "yes"]',
          style: { "border-color": color.amber, "border-width": 2, "border-style": "dashed" },
        },
        {
          selector: "node:selected",
          style: {
            width: 52,
            height: 52,
            "border-color": color.accent,
            "border-width": 2,
            "background-image": (element: cytoscape.NodeSingular) =>
              nodeIconUrl(element.data("kind") as string, color.accent),
            "font-weight": 600,
            "overlay-color": color.accent,
            "overlay-opacity": 0,
            "underlay-color": color.accentSoft,
            "underlay-opacity": 1,
            "underlay-padding": 5,
            "underlay-shape": "ellipse",
          },
        },
        {
          selector: "edge",
          style: {
            width: 1.2,
            "line-color": color.ink3,
            "line-opacity": 0.55,
            "target-arrow-color": color.ink3,
            "target-arrow-shape": "triangle",
            "arrow-scale": 0.8,
            "curve-style": "bezier",
            label: "data(label)",
            "font-size": 10.5,
            "font-family": "Geist, system-ui, sans-serif",
            color: color.ink2,
            "text-background-color": color.bg,
            "text-background-opacity": 1,
            "text-background-padding": "2px",
            // Horizontal labels on an opaque plate stay readable at any edge angle.
            "text-rotation": "none",
          },
        },
        { selector: "edge.focal", style: { "line-color": color.accent, "target-arrow-color": color.accent, "line-opacity": 1, width: 1.6 } },
        { selector: 'node:selected[designated = "yes"]', style: { "border-color": color.red } },
        { selector: 'node:selected[candidate = "yes"]', style: { "border-color": color.amber, "border-style": "dashed" } },
        {
          selector: 'edge[unknownShare = "yes"]',
          style: { "line-color": color.amber, "target-arrow-color": color.amber, "line-style": "dashed", "line-opacity": 1, color: color.amber },
        },
        {
          selector: 'edge[risky = "yes"]',
          style: { "line-color": color.red, "target-arrow-color": color.red, "line-style": "dashed", "line-opacity": 1, width: 1.6, color: color.red },
        },
      ],
      layout: layoutFor(visibleNodes.length),
      wheelSensitivity: 0.2,
      minZoom: 0.2,
      maxZoom: 2.5,
    });

    instance.on("tap", "node", (event) => onSelect(event.target.id() as string));
    instance.on("dbltap", "node", (event) => onExpand(event.target.id() as string));
    instance.on("tap", "edge", (event) => {
      const edge = edges.find((candidate) => candidate.fact_id === event.target.id());
      if (edge !== undefined) onEdge(edge);
    });
    graph.current = instance;
    onImageExporter(() => instance.png({ output: "blob", bg: color.bg, full: false, scale: 2 }));
    return () => {
      onImageExporter(null);
      instance.destroy();
      graph.current = null;
    };
  }, [policy, visibleNodes, visibleEdges, edges, onExpand, onSelect, onEdge, onImageExporter]);

  useEffect(() => {
    const instance = graph.current;
    if (instance === null) return;
    instance.nodes().unselect();
    instance.edges().removeClass("focal");
    if (selectedRef !== null) {
      const selected = instance.getElementById(selectedRef);
      selected.select();
      selected.connectedEdges().addClass("focal");
    }
  }, [selectedRef]);

  const zoom = (factor: number) => {
    const instance = graph.current;
    if (instance === null) return;
    instance.zoom({
      level: instance.zoom() * factor,
      renderedPosition: { x: instance.width() / 2, y: instance.height() / 2 },
    });
  };

  return (
    <section className="canvas-pane" aria-label="Relationship graph">
      <div className="canvas-filters" aria-label="Canvas filters" data-testid="canvas-filters">
        <div className="filter-row">
          <span className="filter-legend">Kinds</span>
          {KIND_ORDER.filter((kind) => kindCounts.has(kind)).map((kind) => (
            <FilterChip
              key={kind}
              name={kind}
              count={kindCounts.get(kind) ?? 0}
              hidden={hiddenKinds.has(kind)}
              onToggle={() => setHiddenKinds((current) => toggle(current, kind))}
            />
          ))}
          {kindCounts.size === 0 ? <span className="filter-empty">nothing placed yet</span> : null}
        </div>
        <div className="filter-row">
          <span className="filter-legend">Relationships</span>
          {CATEGORY_ORDER.filter((category) => categoryCounts.has(category)).map((category) => (
            <FilterChip
              key={category}
              name={category}
              count={categoryCounts.get(category) ?? 0}
              hidden={hiddenCategories.has(category)}
              onToggle={() => setHiddenCategories((current) => toggle(current, category))}
            />
          ))}
          {categoryCounts.size === 0 ? (
            <span className="filter-empty">no drawable relationship yet</span>
          ) : null}
        </div>
      </div>

      <div className="canvas-bar">
        <span>
          {visibleNodes.length} node{visibleNodes.length === 1 ? "" : "s"} ·{" "}
          {visibleEdges.length} relationship{visibleEdges.length === 1 ? "" : "s"} drawn
        </span>
        {/* A filtered view must never be mistaken for a complete one. */}
        {filtering ? (
          <span className="filter-warning" role="status" data-testid="filter-hidden">
            Filtered view — {hiddenNodeCount} node{hiddenNodeCount === 1 ? "" : "s"} and{" "}
            {hiddenEdgeCount} relationship{hiddenEdgeCount === 1 ? "" : "s"} hidden
            <button
              type="button"
              className="link"
              data-testid="filter-clear"
              onClick={() => {
                setHiddenKinds(new Set());
                setHiddenCategories(new Set());
              }}
            >
              Clear filters
            </button>
          </span>
        ) : null}
        <span className="canvas-hint">Click to inspect · double-click to expand</span>
      </div>
      {/* The stage anchors the empty-state overlay to the drawing area, not to the pane, so the
          filter bar above it does not push the message off centre. */}
      <div className="canvas-stage">
        {nodes.length === 0 ? (
          <div className="canvas-empty" data-testid="canvas-empty">
            <p>Search on the left, then use <strong>+</strong> to place a node here.</p>
          </div>
        ) : visibleNodes.length === 0 ? (
          <div className="canvas-empty" data-testid="canvas-filtered-empty">
            <p>
              Every one of the {nodes.length} entities on this canvas is hidden by the current
              filters. Nothing has been removed from the investigation.
            </p>
          </div>
        ) : null}
        <div ref={container} className="canvas" data-testid="graph-canvas" />
      </div>
      <div className="canvas-footer">
        <div className="canvas-legend" aria-label="Legend">
          <span><i className="legend-ring" aria-hidden="true" />Designated</span>
          <span><i className="legend-ring candidate" aria-hidden="true" />Unresolved</span>
          <span><i className="legend-line" aria-hidden="true" />Share unknown</span>
          <span title="Your country policy, not a sanctions finding">
            <i className="legend-ring elevated" aria-hidden="true" />Country policy elevated or high
          </span>
        </div>
        <div className="zoom-controls" role="group" aria-label="Zoom">
          <button type="button" aria-label="Zoom in" onClick={() => zoom(1.25)}>+</button>
          <button type="button" aria-label="Zoom out" onClick={() => zoom(0.8)}>−</button>
          <button type="button" aria-label="Fit graph to view" onClick={() => graph.current?.fit(undefined, 60)}>Fit</button>
        </div>
      </div>
    </section>
  );
}
