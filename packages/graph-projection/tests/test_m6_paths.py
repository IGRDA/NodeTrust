"""Time-aware projected-path and closure properties for T170."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

import nodetrust_graph_projection
from hypothesis import given, settings
from hypothesis import strategies as st


def test_t170_paths_only_use_edges_valid_at_the_requested_time() -> None:
    report = _evaluate(
        postgres_edges=[
            _edge("a", "b", valid_from="2026-01-01", valid_to="2026-12-31"),
            _edge("b", "c", valid_from="2024-01-01", valid_to="2024-12-31"),
        ],
        neo4j_edges=[
            _edge("a", "b", valid_from="2026-01-01", valid_to="2026-12-31"),
            _edge("b", "c", valid_from="2024-01-01", valid_to="2024-12-31"),
        ],
        as_of="2026-06-01",
    )

    assert report["paths"] == [
        {
            "nodes": ["a", "b"],
            "weakest_hop_confidence": 0.8,
            "evidence_ids": ["evidence-a-b"],
        }
    ]


def test_t170_path_confidence_is_the_weakest_hop_not_an_average() -> None:
    report = _evaluate(
        postgres_edges=[
            _edge("a", "b", confidence=0.9),
            _edge("b", "c", confidence=0.4),
        ],
        neo4j_edges=[
            _edge("a", "b", confidence=0.9),
            _edge("b", "c", confidence=0.4),
        ],
        as_of="2026-06-01",
    )

    path = _path_for_nodes(report, ["a", "b", "c"])
    assert path["weakest_hop_confidence"] == 0.4


@settings(max_examples=12)
@given(cycle_size=st.integers(min_value=2, max_value=8))
def test_t170_path_traversal_terminates_and_never_returns_a_cyclic_path(
    cycle_size: int,
) -> None:
    nodes = [f"node-{index}" for index in range(cycle_size)]
    edges = [
        _edge(nodes[index], nodes[(index + 1) % cycle_size])
        for index in range(cycle_size)
    ]

    report = _evaluate(postgres_edges=edges, neo4j_edges=edges, as_of="2026-06-01")

    for path in _paths(report):
        path_nodes = cast(Sequence[str], path["nodes"])
        assert len(path_nodes) == len(set(path_nodes))
        assert len(path_nodes) <= cycle_size


def test_t170_projected_paths_retain_every_hop_evidence_link() -> None:
    report = _evaluate(
        postgres_edges=[
            _edge("a", "b", evidence_ids=["evidence-1"]),
            _edge("b", "c", evidence_ids=["evidence-2"]),
        ],
        neo4j_edges=[
            _edge("a", "b", evidence_ids=["evidence-1"]),
            _edge("b", "c", evidence_ids=["evidence-2"]),
        ],
        as_of="2026-06-01",
    )

    path = _path_for_nodes(report, ["a", "b", "c"])
    assert path["evidence_ids"] == ["evidence-1", "evidence-2"]


@settings(max_examples=10)
@given(confidences=st.lists(st.integers(min_value=1, max_value=100), min_size=1, max_size=6))
def test_t170_postgres_and_neo4j_closures_are_equivalent_for_the_same_edges(
    confidences: list[int],
) -> None:
    edges = [
        _edge(
            f"node-{index}",
            f"node-{index + 1}",
            confidence=confidence / 100,
        )
        for index, confidence in enumerate(confidences)
    ]

    report = _evaluate(postgres_edges=edges, neo4j_edges=edges, as_of="2026-06-01")

    assert report["postgres_closure"] == report["neo4j_closure"]
    assert report["closure_equivalent"] is True


def _evaluate(
    *,
    postgres_edges: Sequence[Mapping[str, object]],
    neo4j_edges: Sequence[Mapping[str, object]],
    as_of: str,
) -> Mapping[str, object]:
    evaluator = getattr(nodetrust_graph_projection, "evaluate_projected_paths", None)
    assert callable(evaluator), "T170 requires public projected-path evaluation"
    report = evaluator(
        postgres_edges=postgres_edges,
        neo4j_edges=neo4j_edges,
        as_of=as_of,
    )
    assert isinstance(report, Mapping)
    return cast(Mapping[str, object], report)


def _paths(report: Mapping[str, object]) -> list[Mapping[str, object]]:
    raw_paths = report["paths"]
    assert isinstance(raw_paths, Sequence)
    paths: list[Mapping[str, object]] = []
    for raw_path in raw_paths:
        assert isinstance(raw_path, Mapping)
        paths.append(cast(Mapping[str, object], raw_path))
    return paths


def _path_for_nodes(report: Mapping[str, object], nodes: list[str]) -> Mapping[str, object]:
    for path in _paths(report):
        if path.get("nodes") == nodes:
            return path
    raise AssertionError(f"missing projected path {nodes!r}")


def _edge(
    source: str,
    target: str,
    *,
    valid_from: str = "2026-01-01",
    valid_to: str = "2026-12-31",
    confidence: float = 0.8,
    evidence_ids: Sequence[str] | None = None,
) -> dict[str, object]:
    return {
        "source": source,
        "target": target,
        "valid_from": valid_from,
        "valid_to": valid_to,
        "confidence": confidence,
        "evidence_ids": list(evidence_ids or [f"evidence-{source}-{target}"]),
    }
