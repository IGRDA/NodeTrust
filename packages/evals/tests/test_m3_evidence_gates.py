"""Public nightly evidence-gate contract for T141.

The evaluation ladder deliberately keeps T0, T1, and T2 separate.  This
fixture contains only public, synthetic evidence metadata; it contains no
sealed labels or reference-source content.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

import nodetrust_evals


def test_t141_nightly_report_runs_t0_t1_and_t2_with_mandatory_metric_tags() -> None:
    report = _nightly_report(
        candidates=[
            _candidate(
                "accepted-grounded",
                status="accepted",
                evidence=[_support("primary-registry", "registry-1")],
            )
        ],
        reference_edges=["accepted-grounded"],
    )

    metrics = _metrics_by_name(report)
    assert _tiers(metrics) == {"T0", "T1", "T2"}
    for metric in metrics.values():
        assert metric["tier"] in {"T0", "T1", "T2"}
        assert metric["quadrant"] in {"①", "②", "③", "④"}


def test_t141_t0_blocks_a_nightly_promotion_unless_evidence_presence_is_exactly_one() -> None:
    report = _nightly_report(
        candidates=[
            _candidate(
                "accepted-grounded",
                status="accepted",
                evidence=[_support("primary-registry", "registry-1")],
            ),
            _candidate("accepted-unsourced", status="accepted", evidence=[]),
        ],
        reference_edges=["accepted-grounded", "accepted-unsourced"],
    )

    metrics = _metrics_by_name(report)
    assert metrics["evidence_presence_rate"]["value"] == 0.5
    assert metrics["evidence_presence_rate"]["tier"] == "T0"
    assert metrics["evidence_presence_rate"]["quadrant"] == "②"
    assert report["promotion_allowed"] is False


def test_t141_hallucinated_edges_are_zero_and_syndicated_support_abstains() -> None:
    report = _nightly_report(
        candidates=[
            _candidate(
                "wire-only",
                status="accepted",
                evidence=[
                    _support("wire-a", "syndicated-story-44"),
                    _support("wire-b", "syndicated-story-44"),
                ],
            )
        ],
        reference_edges=[],
    )

    metrics = _metrics_by_name(report)
    assert metrics["hallucinated_edge_rate"]["value"] == 0.0
    assert metrics["hallucinated_edge_rate"]["tier"] == "T0"
    assert metrics["hallucinated_edge_rate"]["quadrant"] == "②"
    assert report["accepted_edge_ids"] == []
    assert report["abstentions"] == [
        {"edge_id": "wire-only", "class": "syndicated_story_only"}
    ]


def test_t141_abstention_classes_and_t2_reference_floor_remain_reported_separately() -> None:
    report = _nightly_report(
        candidates=[
            _candidate("no-support", status="proposed", evidence=[]),
            _candidate(
                "conflicting-support",
                status="proposed",
                evidence=[
                    _support("primary-a", "a", entails=True),
                    _support("primary-b", "b", entails=False),
                ],
            ),
        ],
        reference_edges=["missing-reference-edge"],
    )

    metrics = _metrics_by_name(report)
    assert metrics["reference_floor_recall"]["value"] == 0.0
    assert metrics["reference_floor_recall"]["tier"] == "T2"
    assert metrics["reference_floor_recall"]["quadrant"] == "①"
    assert report["abstentions"] == [
        {"edge_id": "no-support", "class": "insufficient_evidence"},
        {"edge_id": "conflicting-support", "class": "conflicting_evidence"},
    ]


def _nightly_report(
    *,
    candidates: Sequence[Mapping[str, object]],
    reference_edges: Sequence[str],
) -> Mapping[str, object]:
    evaluator = getattr(nodetrust_evals, "evaluate_nightly_evidence_gates", None)
    assert callable(evaluator), (
        "T141 requires the public evaluate_nightly_evidence_gates boundary"
    )
    report = evaluator(
        candidates=candidates,
        reference_edge_ids=reference_edges,
    )
    assert isinstance(report, Mapping)
    return cast(Mapping[str, object], report)


def _metrics_by_name(report: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    raw_metrics = report["metrics"]
    assert isinstance(raw_metrics, Sequence)
    metrics: dict[str, Mapping[str, object]] = {}
    for raw_metric in raw_metrics:
        assert isinstance(raw_metric, Mapping)
        name = raw_metric.get("name")
        assert isinstance(name, str)
        metrics[name] = cast(Mapping[str, object], raw_metric)
    return metrics


def _tiers(metrics: Mapping[str, Mapping[str, object]]) -> set[str]:
    return {
        tier
        for metric in metrics.values()
        if isinstance(tier := metric.get("tier"), str)
    }


def _candidate(
    edge_id: str,
    *,
    status: str,
    evidence: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    return {"edge_id": edge_id, "status": status, "evidence": list(evidence)}


def _support(source_id: str, story_id: str, *, entails: bool = True) -> dict[str, object]:
    return {"source_id": source_id, "story_id": story_id, "entails": entails}
