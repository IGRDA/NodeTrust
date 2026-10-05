"""T158: deterministic, paired 30-day architecture comparison contract."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any

import nodetrust_evals as evals
import pytest


def _compare() -> Any:
    comparison = getattr(evals, "compare_paired_runs", None)
    assert callable(comparison), "M5 paired-run comparison must be exported publicly"
    return comparison


def _day(
    offset: int,
    *,
    adapter: str,
    facts: Sequence[str] = ("fact-stable",),
    precision: float = 0.8,
) -> dict[str, object]:
    return {
        "day": (date(2026, 1, 1) + timedelta(days=offset)).isoformat(),
        "config_projection": {
            "source_snapshot": "recording-v1",
            "model": "fixed-model@2026-01-01",
            "prompts": "prompt-set-v1",
            "policy": "policy-v1",
            "changed_axis": "adapter",
            "adapter": adapter,
        },
        "metrics": {"precision": precision, "cost_usd": 1.0},
        "facts": tuple(facts),
        "strategy_trace": {"tool_calls": 2, "authoritative_sources": 1},
    }


def _paired_days() -> tuple[tuple[dict[str, object], ...], tuple[dict[str, object], ...]]:
    baseline = tuple(_day(index, adapter="blackboard") for index in range(30))
    candidate = tuple(
        _day(
            index,
            adapter="crew",
            facts=("fact-stable", "fact-crew-only") if index == 29 else ("fact-stable",),
            precision=0.9 if index == 29 else 0.8,
        )
        for index in range(30)
    )
    return baseline, candidate


def _without_strategy(result: Mapping[str, object]) -> dict[str, object]:
    return {key: value for key, value in result.items() if key != "strategy_report"}


def test_thirty_day_paired_comparison_is_canonical_under_input_ordering() -> None:
    """EVAL-005: comparison moves one declared axis and has stable, canonical output."""

    compare = _compare()
    baseline, candidate = _paired_days()
    rubric = {"calibrated": True, "calibration_dataset": "quadrant-1-v1"}

    forward = compare(baseline_days=baseline, candidate_days=candidate, rubric=rubric)
    reversed_inputs = compare(
        baseline_days=tuple(reversed(baseline)),
        candidate_days=tuple(reversed(candidate)),
        rubric=rubric,
    )

    assert forward == reversed_inputs
    assert tuple(delta["day"] for delta in forward["day_deltas"]) == tuple(
        (date(2026, 1, 1) + timedelta(days=index)).isoformat() for index in range(30)
    )
    assert forward["metric_deltas"]["precision"] == pytest.approx(0.1 / 30)
    assert set(forward["fact_symmetric_difference"]) == {"fact-crew-only"}
    assert forward["strategy_report"] == {
        "calibrated": True,
        "score": pytest.approx(forward["strategy_report"]["score"]),
        "gating": False,
    }
    assert isinstance(forward["strategy_report"]["score"], float)


def test_strategy_rubric_is_calibrated_but_never_changes_promotion_inputs() -> None:
    """EVAL-005/INV-101: a strategy score is quoted only after calibration and never gates."""

    compare = _compare()
    baseline, candidate = _paired_days()
    uncalibrated = compare(
        baseline_days=baseline,
        candidate_days=candidate,
        rubric={"calibrated": False, "calibration_dataset": "quadrant-1-v1"},
    )
    calibrated = compare(
        baseline_days=baseline,
        candidate_days=candidate,
        rubric={"calibrated": True, "calibration_dataset": "quadrant-1-v1"},
    )

    assert _without_strategy(uncalibrated) == _without_strategy(calibrated)
    assert uncalibrated["strategy_report"] == {
        "calibrated": False,
        "score": None,
        "gating": False,
    }
    assert calibrated["strategy_report"]["calibrated"] is True
    assert isinstance(calibrated["strategy_report"]["score"], float)
    assert calibrated["strategy_report"]["gating"] is False


def test_comparison_rejects_non_paired_dates_lengths_and_multi_axis_configs() -> None:
    """A comparison with uncontrolled variables is invalid rather than statistically suggestive."""

    compare = _compare()
    baseline, candidate = _paired_days()

    with pytest.raises(evals.EvaluationContractError):
        compare(baseline_days=baseline[:-1], candidate_days=candidate, rubric=None)

    date_mismatch = list(candidate)
    date_mismatch[0] = _day(30, adapter="crew")
    with pytest.raises(evals.EvaluationContractError):
        compare(baseline_days=baseline, candidate_days=date_mismatch, rubric=None)

    uncontrolled_candidate = list(candidate)
    mutated = dict(uncontrolled_candidate[0])
    mutated["config_projection"] = {
        **cast_mapping(mutated["config_projection"]),
        "model": "different-model@2026-01-01",
    }
    uncontrolled_candidate[0] = mutated
    with pytest.raises(evals.EvaluationContractError):
        compare(baseline_days=baseline, candidate_days=uncontrolled_candidate, rubric=None)


def cast_mapping(value: object) -> Mapping[str, object]:
    assert isinstance(value, Mapping)
    return value
