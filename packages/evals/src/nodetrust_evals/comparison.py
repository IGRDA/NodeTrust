"""Deterministic paired architecture comparison; strategy is never a gate."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ._errors import EvaluationContractError


def compare_paired_runs(
    *,
    baseline_days: Sequence[Mapping[str, object]],
    candidate_days: Sequence[Mapping[str, object]],
    rubric: Mapping[str, object] | None,
) -> dict[str, object]:
    if len(baseline_days) != 30 or len(candidate_days) != 30:
        raise EvaluationContractError("paired comparison requires exactly 30 days")
    left = {str(item.get("day")): item for item in baseline_days}
    right = {str(item.get("day")): item for item in candidate_days}
    if len(left) != 30 or set(left) != set(right):
        raise EvaluationContractError("paired dates must match")
    days = sorted(left)
    changed: set[str] = set()
    for day in days:
        a, b = left[day].get("config_projection"), right[day].get("config_projection")
        if not isinstance(a, Mapping) or not isinstance(b, Mapping):
            raise EvaluationContractError("config projection required")
        changed.update(
            key
            for key in set(a) | set(b)
            if key not in {"adapter", "changed_axis"} and a.get(key) != b.get(key)
        )
        if a.get("changed_axis") != b.get("changed_axis"):
            raise EvaluationContractError("declared changed axis must match")
    if changed:
        raise EvaluationContractError("more than one uncontrolled config axis changed")
    metric_deltas: dict[str, float] = {}
    facts: set[str] = set()
    deltas = []
    for day in days:
        lm, rm = left[day].get("metrics"), right[day].get("metrics")
        if not isinstance(lm, Mapping) or not isinstance(rm, Mapping):
            raise EvaluationContractError("metrics required")
        for key in set(lm) & set(rm):
            if isinstance(lm[key], (int, float)) and isinstance(rm[key], (int, float)):
                metric_deltas[key] = (
                    metric_deltas.get(key, 0.0) + (float(rm[key]) - float(lm[key])) / 30
                )
        lf, rf = left[day].get("facts", ()), right[day].get("facts", ())
        if not isinstance(lf, Sequence) or not isinstance(rf, Sequence):
            raise EvaluationContractError("facts must be sequences")
        facts.update(
            set(str(value) for value in rf).symmetric_difference(str(value) for value in lf)
        )
        deltas.append({"day": day})
    calibrated = bool(
        rubric and rubric.get("calibrated") is True and rubric.get("calibration_dataset")
    )
    return {
        "day_deltas": deltas,
        "metric_deltas": metric_deltas,
        "fact_symmetric_difference": tuple(sorted(facts)),
        "strategy_report": {
            "calibrated": calibrated,
            "score": float(
                sum(
                    float(trace.get("tool_calls", 0))
                    for item in right.values()
                    if isinstance(trace := item.get("strategy_trace"), Mapping)
                )
                / 30
            )
            if calibrated
            else None,
            "gating": False,
        },
    }
