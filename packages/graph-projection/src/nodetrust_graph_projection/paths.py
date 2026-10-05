"""Deterministic time-valid path expansion for derived projection equivalence."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

Edge = Mapping[str, object]
PathRecord = dict[str, object]


def evaluate_projected_paths(
    *,
    postgres_edges: Sequence[Edge],
    neo4j_edges: Sequence[Edge],
    as_of: str,
) -> dict[str, object]:
    """Expand only active, acyclic paths and compare the derived closures exactly."""

    postgres_paths = _paths(_valid_edges(postgres_edges, as_of))
    neo4j_paths = _paths(_valid_edges(neo4j_edges, as_of))
    postgres_closure = _canonical(postgres_paths)
    neo4j_closure = _canonical(neo4j_paths)
    return {
        "paths": postgres_closure,
        "postgres_closure": postgres_closure,
        "neo4j_closure": neo4j_closure,
        "closure_equivalent": postgres_closure == neo4j_closure,
    }


def _valid_edges(edges: Sequence[Edge], as_of: str) -> list[Edge]:
    result: list[Edge] = []
    for edge in edges:
        valid_from, valid_to = edge.get("valid_from"), edge.get("valid_to")
        if isinstance(valid_from, str) and isinstance(valid_to, str) and valid_from <= as_of <= valid_to:
            result.append(edge)
    return result


def _paths(edges: Sequence[Edge]) -> list[PathRecord]:
    result: list[PathRecord] = []

    def walk(node: str, nodes: tuple[str, ...], hops: tuple[Edge, ...]) -> None:
        candidates = sorted(
            (edge for edge in edges if edge.get("source") == node),
            key=lambda edge: str(edge.get("target")),
        )
        for edge in candidates:
            target = str(edge.get("target"))
            if target in nodes:
                continue
            next_hops = (*hops, edge)
            next_nodes = (*nodes, target)
            result.append(
                {
                    "nodes": list(next_nodes),
                    "weakest_hop_confidence": min(_confidence(hop) for hop in next_hops),
                    "evidence_ids": [
                        evidence_id
                        for hop in next_hops
                        for evidence_id in _evidence_ids(hop)
                    ],
                }
            )
            walk(target, next_nodes, next_hops)

    for source in sorted({str(edge.get("source")) for edge in edges}):
        walk(source, (source,), ())
    return result


def _confidence(edge: Edge) -> float:
    raw_confidence = edge.get("confidence", 0.0)
    if not isinstance(raw_confidence, int | float) or isinstance(raw_confidence, bool):
        return 0.0
    return float(raw_confidence)


def _evidence_ids(edge: Edge) -> tuple[str, ...]:
    raw_ids = edge.get("evidence_ids", ())
    if isinstance(raw_ids, str | bytes) or not isinstance(raw_ids, Sequence):
        return ()
    return tuple(item for item in raw_ids if isinstance(item, str))


def _canonical(rows: Sequence[PathRecord]) -> list[PathRecord]:
    return sorted(rows, key=lambda row: tuple(str(node) for node in _nodes(row)))


def _nodes(row: Mapping[str, object]) -> tuple[str, ...]:
    raw_nodes = row.get("nodes", ())
    if isinstance(raw_nodes, str | bytes) or not isinstance(raw_nodes, Sequence):
        return ()
    return tuple(str(node) for node in raw_nodes)
