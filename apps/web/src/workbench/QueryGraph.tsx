import { nodeIconUrl } from "../workspace/NodeIcon";
import { useEffect, useRef } from "react";
import cytoscape, { type ElementDefinition } from "cytoscape";

export function QueryGraph({
  rows,
}: {
  rows: readonly Record<string, unknown>[];
}) {
  const container = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const elements = new Map<string, ElementDefinition>();
    function visit(value: unknown) {
      if (!value || typeof value !== "object") return;
      if (Array.isArray(value)) {
        value.forEach(visit);
        return;
      }
      const item = value as Record<string, unknown>;
      if (item.kind === "node") {
        const properties = item.properties as Record<string, unknown>;
        elements.set(String(item.id), {
          data: {
            id: String(item.id),
            entityType: String(properties.type ?? properties.entity_type ?? (Array.isArray(item.labels) ? item.labels[0] : "Company")),
            label: String(
              properties.name ??
                properties.canonical_name ??
                properties.internal_id ??
                item.id,
            ),
          },
        });
      } else if (item.kind === "relationship") {
        elements.set(String(item.id), {
          data: {
            id: String(item.id),
            source: String(item.source),
            target: String(item.target),
            label: String(item.type),
          },
        });
      } else Object.values(item).forEach(visit);
    }
    rows.forEach(visit);
    const valid = [...elements.values()].filter(
      (item) =>
        !item.data.source ||
        (elements.has(item.data.source) && elements.has(item.data.target!)),
    );
    if (!container.current || !valid.length) return;
    const graph = cytoscape({
      container: container.current,
      elements: valid,
      layout: { name: "circle" },
      style: [
        {
          selector: "node",
          style: {
            "background-color": "#f1f5f9",
            "background-image": node => nodeIconUrl(String(node.data("entityType"))),
            "background-width": "70%",
            "background-height": "70%",
            label: "data(label)",
            color: "#22304a",
            "font-size": 11,
            "text-margin-y": 8,
            "text-valign": "bottom",
          },
        },
        {
          selector: "edge",
          style: {
            width: 2,
            "line-color": "#94b4dd",
            "target-arrow-color": "#94b4dd",
            "target-arrow-shape": "triangle",
            "curve-style": "bezier",
            label: "data(label)",
            "font-size": 9,
          },
        },
      ],
    });
    return () => graph.destroy();
  }, [rows]);
  return (
    <div
      ref={container}
      className="cytoscape-canvas"
      aria-label="Query result graph"
      role="img"
    />
  );
}
