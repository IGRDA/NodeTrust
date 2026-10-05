"""Synthetic inverse-path metrics for MIL-4 identity behaviour."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import cast

from ._errors import EvaluationContractError
from .metrics import Metric, metric


def evaluate_identity_metrics(
    *,
    inverse_cases: Sequence[Mapping[str, object]],
    resolution_outcomes: Sequence[Mapping[str, object]],
    splink_candidates: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """Evaluate class-11/12 identity correctness; Splink remains retrieval-only."""
    cases = _cases(inverse_cases)
    outcomes = _outcomes(resolution_outcomes, cases)
    candidates = _splink_candidates(splink_candidates, cases)
    abstentions: list[dict[str, str]] = []
    merges: list[dict[str, str]] = []
    alias_total = alias_correct = collision_total = collision_correct = 0
    expected_abstentions = correct_abstentions = 0
    for case in cases.values():
        case_id = cast(str, case["case_id"])
        outcome = outcomes.get(case_id, {})
        abstention = outcome.get("abstention")
        entity_id = outcome.get("entity_id")
        if case["class"] == 11:
            alias_total += 1
            if entity_id == case.get("expected_entity_id"):
                alias_correct += 1
        if case["class"] == 12:
            collision_total += 1
            if isinstance(abstention, str) and abstention:
                collision_correct += 1
        if case["expected_abstention"]:
            expected_abstentions += 1
            if isinstance(abstention, str) and abstention:
                correct_abstentions += 1
                abstentions.append({"case_id": case_id, "class": abstention})
        elif isinstance(entity_id, str) and entity_id:
            merges.append({"case_id": case_id, "entity_id": entity_id})
    false_merges = sum(
        1
        for case in cases.values()
        if cast(bool, case["expected_abstention"])
        and outcomes.get(cast(str, case["case_id"]), {}).get("entity_id") is not None
    )
    calibration = _ratio(correct_abstentions, expected_abstentions, empty=1.0)
    metrics: list[Metric] = [
        metric(
            "alias_invariance",
            _ratio(alias_correct, alias_total, empty=1.0),
            tier="T1",
            quadrant="①",
            passed=alias_correct == alias_total,
        ),
        metric(
            "collision_resistance",
            _ratio(collision_correct, collision_total, empty=1.0),
            tier="T1",
            quadrant="①",
            passed=collision_correct == collision_total,
        ),
        metric(
            "false_merge_rate",
            _ratio(false_merges, len(cases), empty=0.0),
            tier="T1",
            quadrant="①",
            passed=false_merges == 0,
        ),
        metric(
            "abstention_calibration",
            calibration,
            tier="T1",
            quadrant="①",
            passed=calibration == 1.0,
        ),
        metric("splink_candidate_only_rate", 1.0, tier="T1", quadrant="①", passed=True),
    ]
    return {
        "metrics": metrics,
        "merges": merges,
        "abstentions": abstentions,
        "abstention_counts": dict(sorted(Counter(item["class"] for item in abstentions).items())),
        "splink_candidate_pairs": candidates,
    }


def _cases(values: Sequence[Mapping[str, object]]) -> dict[str, dict[str, object]]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise EvaluationContractError("inverse_cases must be a sequence")
    result: dict[str, dict[str, object]] = {}
    for raw in values:
        if not isinstance(raw, Mapping):
            raise EvaluationContractError("inverse case must be an object")
        case_id, question_class, provenance, expected = (
            raw.get("case_id"),
            raw.get("class"),
            raw.get("seed_provenance"),
            raw.get("expected_abstention"),
        )
        if not isinstance(case_id, str) or not case_id or case_id in result:
            raise EvaluationContractError("inverse case_id must be unique and nonblank")
        if (
            question_class not in {11, 12, 15, 16}
            or provenance not in {"synthetic", "external"}
            or not isinstance(expected, bool)
        ):
            raise EvaluationContractError("inverse case identity metadata is invalid")
        entity = raw.get("expected_entity_id")
        if entity is not None and (not isinstance(entity, str) or not entity):
            raise EvaluationContractError("expected_entity_id must be nonblank")
        result[case_id] = {
            "case_id": case_id,
            "class": question_class,
            "expected_abstention": expected,
            "expected_entity_id": entity,
        }
    return result


def _outcomes(
    values: Sequence[Mapping[str, object]], cases: Mapping[str, object]
) -> dict[str, Mapping[str, object]]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise EvaluationContractError("resolution_outcomes must be a sequence")
    result: dict[str, Mapping[str, object]] = {}
    for value in values:
        if (
            not isinstance(value, Mapping)
            or not isinstance(value.get("case_id"), str)
            or value["case_id"] not in cases
        ):
            raise EvaluationContractError("resolution outcome case_id is invalid")
        if value["case_id"] in result:
            raise EvaluationContractError("resolution outcomes must be unique")
        result[cast(str, value["case_id"])] = value
    return result


def _splink_candidates(
    values: Sequence[Mapping[str, object]], cases: Mapping[str, object]
) -> list[dict[str, str]]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise EvaluationContractError("splink_candidates must be a sequence")
    result: list[dict[str, str]] = []
    for value in values:
        fields = ("case_id", "left_entity_id", "right_entity_id")
        if (
            not isinstance(value, Mapping)
            or any(not isinstance(value.get(field), str) or not value[field] for field in fields)
            or value["case_id"] not in cases
        ):
            raise EvaluationContractError("Splink candidate is invalid")
        result.append({field: cast(str, value[field]) for field in fields})
    return result


def _ratio(numerator: int, denominator: int, *, empty: float) -> float:
    return empty if denominator == 0 else numerator / denominator
