"""Public path and exposure metric properties for T173."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

import nodetrust_evals
from hypothesis import given, settings
from hypothesis import strategies as st


def test_t173_invalid_exposure_intervals_are_rejected_and_indeterminate_is_preserved() -> None:
    report = _evaluate(
        paths=[
            _path("invalid", lower=0.7, upper=0.4),
            _path("indeterminate", lower=0.4, upper=0.6),
        ],
        prior_exposures=[],
    )

    assert report["rejected_path_ids"] == ["invalid"]
    assert report["exposures"] == [
        {
            "path_id": "indeterminate",
            "lower": 0.4,
            "upper": 0.6,
            "status": "indeterminate",
        }
    ]
    metric = _metrics(report)["exposure_interval_violation_rate"]
    assert metric["value"] == 0.5
    assert metric["tier"] == "T0"
    assert metric["quadrant"] == "②"


def test_t173_derivations_must_link_evidence_and_every_hop_must_be_supported() -> None:
    report = _evaluate(
        paths=[
            _path("missing-derivation", evidence_ids=[]),
            _path("unsupported-hop", supported=False, evidence_ids=[]),
        ],
        prior_exposures=[],
    )

    metrics = _metrics(report)
    rejected_path_ids = report["rejected_path_ids"]
    assert isinstance(rejected_path_ids, Sequence)
    assert all(isinstance(path_id, str) for path_id in rejected_path_ids)
    assert set(cast(Sequence[str], rejected_path_ids)) == {
        "missing-derivation",
        "unsupported-hop",
    }
    assert metrics["derivation_completeness"]["value"] == 0.0
    assert metrics["unsupported_hop_rate"]["value"] == 0.5
    assert metrics["derivation_completeness"]["tier"] == "T0"
    assert metrics["derivation_completeness"]["quadrant"] == "②"


@settings(max_examples=12)
@given(
    previous=st.integers(min_value=0, max_value=100),
    added=st.integers(min_value=0, max_value=100),
)
def test_t173_added_ownership_evidence_never_lowers_the_exposure_lower_bound(
    previous: int,
    added: int,
) -> None:
    before = previous / 100
    after = max(previous, added) / 100
    report = _evaluate(
        paths=[_path("monotone", lower=after, upper=1.0)],
        prior_exposures=[{"path_id": "monotone", "lower": before, "upper": 1.0}],
    )

    assert _metrics(report)["exposure_lower_bound_monotonicity"]["value"] == 1.0


def test_t173_lower_bound_regression_is_a_t0_failure() -> None:
    report = _evaluate(
        paths=[_path("regressed", lower=0.3, upper=0.8)],
        prior_exposures=[{"path_id": "regressed", "lower": 0.4, "upper": 0.8}],
    )

    metric = _metrics(report)["exposure_lower_bound_monotonicity"]
    assert metric["value"] == 0.0
    assert metric["tier"] == "T0"
    assert metric["quadrant"] == "②"
    assert report["rejected_path_ids"] == ["regressed"]


def test_t173_cyclic_paths_are_rejected_before_exposure_is_reported() -> None:
    report = _evaluate(
        paths=[_path("cycle", nodes=["a", "b", "a"])],
        prior_exposures=[],
    )

    assert report["rejected_path_ids"] == ["cycle"]
    assert _metrics(report)["cyclic_path_rate"]["value"] == 1.0


def test_t173_latency_is_a_separately_comparable_t0_metric() -> None:
    report = _evaluate(paths=[_path("fast", latency_ms=125)], prior_exposures=[])

    metric = _metrics(report)["path_latency_ms"]
    assert metric == {
        "name": "path_latency_ms",
        "value": 125,
        "tier": "T0",
        "quadrant": "②",
        "dataset_version": "synthetic-paths-v1",
        "config_hash": "a" * 64,
    }


def _evaluate(
    *,
    paths: Sequence[Mapping[str, object]],
    prior_exposures: Sequence[Mapping[str, object]],
) -> Mapping[str, object]:
    evaluator = getattr(nodetrust_evals, "evaluate_path_metrics", None)
    assert callable(evaluator), "T173 requires public path metric evaluation"
    report = evaluator(paths=paths, prior_exposures=prior_exposures)
    assert isinstance(report, Mapping)
    return cast(Mapping[str, object], report)


def _metrics(report: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    raw_metrics = report["metrics"]
    assert isinstance(raw_metrics, Sequence)
    metrics: dict[str, Mapping[str, object]] = {}
    for raw_metric in raw_metrics:
        assert isinstance(raw_metric, Mapping)
        name = raw_metric.get("name")
        assert isinstance(name, str)
        metrics[name] = cast(Mapping[str, object], raw_metric)
    return metrics


def _path(
    path_id: str,
    *,
    lower: float = 0.4,
    upper: float = 0.8,
    nodes: Sequence[str] | None = None,
    evidence_ids: Sequence[str] | None = None,
    supported: bool = True,
    latency_ms: int = 10,
) -> dict[str, object]:
    path_nodes = list(nodes or ["a", "b"])
    return {
        "path_id": path_id,
        "nodes": path_nodes,
        "hops": [
            {
                "source": path_nodes[0],
                "target": path_nodes[-1],
                "supported": supported,
                "evidence_ids": list(
                    [f"evidence-{path_id}"] if evidence_ids is None else evidence_ids
                ),
            }
        ],
        "exposure": {"lower": lower, "upper": upper},
        "latency_ms": latency_ms,
        "dataset_version": "synthetic-paths-v1",
        "config_hash": "a" * 64,
    }
