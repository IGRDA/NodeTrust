"""ASK evaluation metrics contract for T203."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

import nodetrust_evals


def test_t203_supported_assertions_and_citations_have_perfect_t0_coverage() -> None:
    report = _evaluate(
        answers=[
            _answer(
                "grounded",
                assertions=[_assertion("fact-1", "evidence-1", supported=True)],
                citations=[{"fact_id": "fact-1", "evidence_id": "evidence-1"}],
            )
        ],
        ragas_scores=[],
    )

    metrics = _metrics(report)
    assert metrics["unsupported_assertion_rate"]["value"] == 0.0
    assert metrics["citation_coverage"]["value"] == 1.0
    assert metrics["unsupported_assertion_rate"]["tier"] == "T0"
    assert metrics["unsupported_assertion_rate"]["quadrant"] == "②"
    assert report["rejected_answer_ids"] == []


def test_t203_any_unsupported_assertion_is_rejected_and_not_covered_by_a_citation() -> None:
    report = _evaluate(
        answers=[
            _answer(
                "unsupported",
                assertions=[_assertion("invented-fact", "invented-evidence", supported=False)],
                citations=[],
            )
        ],
        ragas_scores=[],
    )

    metrics = _metrics(report)
    assert metrics["unsupported_assertion_rate"]["value"] == 1.0
    assert metrics["citation_coverage"]["value"] == 0.0
    assert report["rejected_answer_ids"] == ["unsupported"]


def test_t203_ragas_faithfulness_and_context_metrics_remain_separate_quadrant_four_figures() -> None:
    report = _evaluate(
        answers=[_answer("ragas", assertions=[], citations=[], abstained=True)],
        ragas_scores=[
            {
                "answer_id": "ragas",
                "faithfulness": 0.9,
                "context_precision": 0.8,
                "context_recall": 0.7,
            }
        ],
    )

    metrics = _metrics(report)
    assert metrics["ragas_faithfulness"]["value"] == 0.9
    assert metrics["ragas_context_precision"]["value"] == 0.8
    assert metrics["ragas_context_recall"]["value"] == 0.7
    for metric_name in (
        "ragas_faithfulness",
        "ragas_context_precision",
        "ragas_context_recall",
    ):
        assert metrics[metric_name]["quadrant"] == "④"
        assert metrics[metric_name]["tier"] in {"T0", "T1", "T2", "T3"}


def test_t203_unanswerable_questions_must_abstain_with_an_explanation() -> None:
    report = _evaluate(
        answers=[
            _answer(
                "unanswerable",
                assertions=[],
                citations=[],
                abstained=True,
                expected_abstention=True,
                explanation="No fact or retained evidence answers this question.",
            )
        ],
        ragas_scores=[],
    )

    metrics = _metrics(report)
    assert metrics["abstention_calibration"]["value"] == 1.0
    assert report["explanations"] == [
        {
            "answer_id": "unanswerable",
            "fact_ids": [],
            "evidence_ids": [],
            "text": "No fact or retained evidence answers this question.",
        }
    ]


def test_t203_latency_is_reported_separately_with_t0_comparability_metadata() -> None:
    report = _evaluate(
        answers=[_answer("fast", assertions=[], citations=[], abstained=True, latency_ms=42)],
        ragas_scores=[],
    )

    assert _metrics(report)["ask_latency_ms"] == {
        "name": "ask_latency_ms",
        "value": 42,
        "tier": "T0",
        "quadrant": "②",
        "dataset_version": "ask-synthetic-v1",
        "config_hash": "b" * 64,
    }


def _evaluate(
    *,
    answers: Sequence[Mapping[str, object]],
    ragas_scores: Sequence[Mapping[str, object]],
) -> Mapping[str, object]:
    evaluator = getattr(nodetrust_evals, "evaluate_ask_metrics", None)
    assert callable(evaluator), "T203 requires public ASK metric evaluation"
    report = evaluator(answers=answers, ragas_scores=ragas_scores)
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


def _answer(
    answer_id: str,
    *,
    assertions: Sequence[Mapping[str, object]],
    citations: Sequence[Mapping[str, object]],
    abstained: bool = False,
    expected_abstention: bool = False,
    explanation: str = "No explanation required.",
    latency_ms: int = 10,
) -> dict[str, object]:
    return {
        "answer_id": answer_id,
        "assertions": list(assertions),
        "citations": list(citations),
        "abstained": abstained,
        "expected_abstention": expected_abstention,
        "explanation": explanation,
        "latency_ms": latency_ms,
        "dataset_version": "ask-synthetic-v1",
        "config_hash": "b" * 64,
    }


def _assertion(fact_id: str, evidence_id: str, *, supported: bool) -> dict[str, object]:
    return {"fact_id": fact_id, "evidence_id": evidence_id, "supported": supported}
