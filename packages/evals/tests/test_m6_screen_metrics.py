"""T189: deterministic SCREEN retention, quality, latency, and capacity metrics."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import nodetrust_evals as evals
import pytest


def _evaluate() -> Any:
    evaluator = getattr(evals, "evaluate_screen_metrics", None)
    assert callable(evaluator), "M6 SCREEN metric evaluator must be exported publicly"
    return evaluator


def _row(
    row_id: str,
    *,
    outcome: str,
    expected_outcome: str,
    decision: str,
    false_merge: bool,
    concern: bool,
    supported: bool,
    latency_ms: float,
) -> dict[str, object]:
    return {
        "row_id": row_id,
        "outcome": outcome,
        "expected_outcome": expected_outcome,
        "decision": decision,
        "false_merge": false_merge,
        "concern": concern,
        "supported": supported,
        "latency_ms": latency_ms,
        "dataset_version": "screen-dev-v1",
        "config_hash": "a" * 64,
    }


def _metric(result: Mapping[str, object], name: str) -> Mapping[str, object]:
    metrics = result["metrics"]
    assert isinstance(metrics, list)
    matching = [metric for metric in metrics if metric["metric_name"] == name]
    assert len(matching) == 1
    metric = matching[0]
    assert isinstance(metric, Mapping)
    return metric


def _number(metric: Mapping[str, object]) -> float:
    value = metric["value"]
    assert isinstance(value, Mapping)
    number = value["value"]
    assert isinstance(number, (int, float)) and not isinstance(number, bool)
    return float(number)


def _screen_rows() -> tuple[dict[str, object], ...]:
    return (
        _row(
            "row-supported",
            outcome="matched",
            expected_outcome="matched",
            decision="merge",
            false_merge=False,
            concern=True,
            supported=True,
            latency_ms=10,
        ),
        _row(
            "row-false-merge",
            outcome="matched",
            expected_outcome="distinct",
            decision="merge",
            false_merge=True,
            concern=True,
            supported=False,
            latency_ms=30,
        ),
        _row(
            "row-calibrated-abstain",
            outcome="ambiguous",
            expected_outcome="ambiguous",
            decision="abstain",
            false_merge=False,
            concern=False,
            supported=True,
            latency_ms=20,
        ),
        _row(
            "row-invalid",
            outcome="invalid",
            expected_outcome="invalid",
            decision="invalid",
            false_merge=False,
            concern=False,
            supported=True,
            latency_ms=8,
        ),
    )


def test_screen_metrics_retain_rows_and_report_each_quality_dimension_separately() -> None:
    """SCREEN quality, safety, support, and speed stay independently inspectable."""

    result = _evaluate()(rows=_screen_rows(), capacity=5)

    assert result["retained_row_ids"] == [
        "row-supported",
        "row-false-merge",
        "row-calibrated-abstain",
        "row-invalid",
    ]
    assert "composite" not in result
    assert {metric["metric_name"] for metric in result["metrics"]} == {
        "screen_row_retention_rate",
        "screen_false_merge_rate",
        "screen_outcome_calibration",
        "unsupported_concern_rate",
        "screen_latency_ms",
        "screen_capacity_utilization",
    }
    for metric in result["metrics"]:
        assert (metric["tier"], metric["quadrant"]) == ("T0", "②")

    assert _number(_metric(result, "screen_row_retention_rate")) == pytest.approx(1.0)
    assert _number(_metric(result, "screen_false_merge_rate")) == pytest.approx(0.25)
    assert _number(_metric(result, "screen_outcome_calibration")) == pytest.approx(0.75)
    assert _number(_metric(result, "unsupported_concern_rate")) == pytest.approx(0.5)
    latency = _metric(result, "screen_latency_ms")
    assert _number(latency) == pytest.approx(30.0)
    assert latency["dataset_version"] == "screen-dev-v1"
    assert latency["config_hash"] == "a" * 64
    assert _number(_metric(result, "screen_capacity_utilization")) == pytest.approx(0.8)


def test_screen_overload_is_reported_without_row_truncation_or_hidden_duplication() -> None:
    """Capacity is an operational measurement, never permission to discard submitted rows."""

    rows: Sequence[Mapping[str, object]] = _screen_rows() + (_screen_rows()[0],)
    result = _evaluate()(rows=rows, capacity=4)

    assert result["retained_row_ids"] == [
        "row-supported",
        "row-false-merge",
        "row-calibrated-abstain",
        "row-invalid",
    ]
    assert _number(_metric(result, "screen_row_retention_rate")) == pytest.approx(0.8)
    assert _number(_metric(result, "screen_capacity_utilization")) == pytest.approx(1.25)
