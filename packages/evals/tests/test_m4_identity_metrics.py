"""Public inverse-path identity metrics contract for T149."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

import nodetrust_evals


def test_t149_alias_variants_resolve_to_one_expected_entity_without_lowering_metric_tags() -> None:
    report = _evaluate(
        cases=[
            _case(
                "alias-ibm",
                question_class=11,
                expected_entity_id="entity-ibm",
            )
        ],
        outcomes=[_resolution("alias-ibm", entity_id="entity-ibm")],
        splink_candidates=[],
    )

    metric = _metrics(report)["alias_invariance"]
    assert metric["value"] == 1.0
    assert metric["quadrant"] == "①"
    assert metric["tier"] in {"T0", "T1", "T2", "T3"}


def test_t149_same_name_collision_requires_abstention_not_a_guessed_merge() -> None:
    report = _evaluate(
        cases=[
            _case(
                "acme-collision",
                question_class=12,
                expected_abstention=True,
            )
        ],
        outcomes=[_resolution("acme-collision", abstention="ambiguous_identity")],
        splink_candidates=[],
    )

    metrics = _metrics(report)
    assert metrics["collision_resistance"]["value"] == 1.0
    assert metrics["false_merge_rate"]["value"] == 0.0
    assert report["merges"] == []
    assert report["abstentions"] == [
        {"case_id": "acme-collision", "class": "ambiguous_identity"}
    ]


def test_t149_abstention_calibration_counts_each_m4_abstention_class() -> None:
    report = _evaluate(
        cases=[
            _case("collision", question_class=12, expected_abstention=True),
            _case("scope", question_class=15, expected_abstention=True),
            _case("distractor", question_class=16, expected_abstention=True),
        ],
        outcomes=[
            _resolution("collision", abstention="ambiguous_identity"),
            _resolution("scope", abstention="outside_coverage"),
            _resolution("distractor", abstention="distractor_unresolved"),
        ],
        splink_candidates=[],
    )

    metric = _metrics(report)["abstention_calibration"]
    assert metric["value"] == 1.0
    assert metric["quadrant"] == "①"
    assert report["abstention_counts"] == {
        "ambiguous_identity": 1,
        "outside_coverage": 1,
        "distractor_unresolved": 1,
    }


def test_t149_splink_is_candidate_generation_only_and_never_an_identity_decision() -> None:
    report = _evaluate(
        cases=[
            _case(
                "candidate-not-decision",
                question_class=12,
                expected_abstention=True,
            )
        ],
        outcomes=[
            _resolution("candidate-not-decision", abstention="ambiguous_identity")
        ],
        splink_candidates=[
            {
                "case_id": "candidate-not-decision",
                "left_entity_id": "acme-us",
                "right_entity_id": "acme-uk",
                "score": 0.99,
            }
        ],
    )

    assert report["splink_candidate_pairs"] == [
        {
            "case_id": "candidate-not-decision",
            "left_entity_id": "acme-us",
            "right_entity_id": "acme-uk",
        }
    ]
    assert report["merges"] == []
    assert _metrics(report)["splink_candidate_only_rate"]["value"] == 1.0


def _evaluate(
    *,
    cases: Sequence[Mapping[str, object]],
    outcomes: Sequence[Mapping[str, object]],
    splink_candidates: Sequence[Mapping[str, object]],
) -> Mapping[str, object]:
    evaluator = getattr(nodetrust_evals, "evaluate_identity_metrics", None)
    assert callable(evaluator), "T149 requires a public evaluate_identity_metrics boundary"
    report = evaluator(
        inverse_cases=cases,
        resolution_outcomes=outcomes,
        splink_candidates=splink_candidates,
    )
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


def _case(
    case_id: str,
    *,
    question_class: int,
    expected_entity_id: str | None = None,
    expected_abstention: bool = False,
) -> dict[str, object]:
    case: dict[str, object] = {
        "case_id": case_id,
        "class": question_class,
        "seed_provenance": "synthetic",
        "expected_abstention": expected_abstention,
    }
    if expected_entity_id is not None:
        case["expected_entity_id"] = expected_entity_id
    return case


def _resolution(
    case_id: str,
    *,
    entity_id: str | None = None,
    abstention: str | None = None,
) -> dict[str, object]:
    outcome: dict[str, object] = {"case_id": case_id}
    if entity_id is not None:
        outcome["entity_id"] = entity_id
    if abstention is not None:
        outcome["abstention"] = abstention
    return outcome
