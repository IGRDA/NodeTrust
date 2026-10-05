"""Public, separately reported invariant metrics for grounded ASK answers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ._errors import EvaluationContractError


def evaluate_ask_metrics(
    *,
    answers: Sequence[Mapping[str, object]],
    ragas_scores: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """Measure ASK grounding without conflating safety invariants with RAGAS figures."""

    rejected_answer_ids: list[str] = []
    explanations: list[dict[str, object]] = []
    assertion_count = unsupported_count = cited_assertion_count = 0
    latency_samples: list[int | float] = []
    latency_context: tuple[str, str] | None = None
    abstention_matches = 0

    for answer in answers:
        answer_id = _nonblank(answer.get("answer_id"), "ASK answer_id")
        assertions = _mappings(answer.get("assertions"), "ASK assertions")
        citations = _mappings(answer.get("citations"), "ASK citations")
        citation_pairs = {_pair(citation, "ASK citation") for citation in citations}
        unsupported_or_uncited = False
        fact_ids: list[str] = []
        evidence_ids: list[str] = []
        for assertion in assertions:
            fact_id, evidence_id = _pair(assertion, "ASK assertion")
            fact_ids.append(fact_id)
            evidence_ids.append(evidence_id)
            assertion_count += 1
            supported = assertion.get("supported") is True
            cited = (fact_id, evidence_id) in citation_pairs
            unsupported_count += int(not supported)
            cited_assertion_count += int(cited)
            unsupported_or_uncited = unsupported_or_uncited or not supported or not cited
        if unsupported_or_uncited:
            rejected_answer_ids.append(answer_id)

        abstained = _bool(answer.get("abstained"), "ASK abstained")
        expected_abstention = _bool(answer.get("expected_abstention"), "ASK expected_abstention")
        abstention_matches += int(abstained == expected_abstention)
        if abstained:
            explanations.append(
                {
                    "answer_id": answer_id,
                    "fact_ids": fact_ids,
                    "evidence_ids": evidence_ids,
                    "text": _nonblank(answer.get("explanation"), "ASK abstention explanation"),
                }
            )

        latency = answer.get("latency_ms")
        if not isinstance(latency, int | float) or isinstance(latency, bool) or latency < 0:
            raise EvaluationContractError("ASK latency_ms must be nonnegative")
        context = (_nonblank(answer.get("dataset_version"), "ASK dataset_version"), _config_hash(answer.get("config_hash")))
        if latency_context is None:
            latency_context = context
        elif latency_context != context:
            raise EvaluationContractError("ASK latency inputs must share one dataset and config")
        latency_samples.append(latency)

    total_answers = len(answers)
    metrics = [
        _metric("unsupported_assertion_rate", _ratio(unsupported_count, assertion_count), quadrant="②"),
        _metric("citation_coverage", _ratio(cited_assertion_count, assertion_count), quadrant="②"),
        _metric("abstention_calibration", _ratio(abstention_matches, total_answers), quadrant="②"),
        *_ragas_metrics(ragas_scores),
    ]
    if latency_context is not None:
        metrics.append(
            {
                "name": "ask_latency_ms",
                "value": max(latency_samples),
                "tier": "T0",
                "quadrant": "②",
                "dataset_version": latency_context[0],
                "config_hash": latency_context[1],
            }
        )
    return {
        "rejected_answer_ids": rejected_answer_ids,
        "explanations": explanations,
        "metrics": metrics,
    }


def _ragas_metrics(scores: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    names = ("faithfulness", "context_precision", "context_recall")
    result: list[dict[str, object]] = []
    for name in names:
        samples: list[float] = []
        for score in scores:
            _nonblank(score.get("answer_id"), "RAGAS answer_id")
            value = score.get(name)
            if not isinstance(value, int | float) or isinstance(value, bool) or not 0 <= value <= 1:
                raise EvaluationContractError(f"RAGAS {name} must be a share")
            samples.append(float(value))
        result.append(_metric(f"ragas_{name}", _ratio_sum(samples), quadrant="④"))
    return result


def _mappings(value: object, label: str) -> tuple[Mapping[str, object], ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise EvaluationContractError(f"{label} must be a sequence")
    if not all(isinstance(item, Mapping) for item in value):
        raise EvaluationContractError(f"{label} must contain objects")
    return tuple(value)


def _pair(value: Mapping[str, object], label: str) -> tuple[str, str]:
    return _nonblank(value.get("fact_id"), f"{label} fact_id"), _nonblank(value.get("evidence_id"), f"{label} evidence_id")


def _nonblank(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EvaluationContractError(f"{label} must be nonblank")
    return value


def _bool(value: object, label: str) -> bool:
    if not isinstance(value, bool):
        raise EvaluationContractError(f"{label} must be boolean")
    return value


def _config_hash(value: object) -> str:
    config_hash = _nonblank(value, "ASK config_hash")
    if len(config_hash) != 64:
        raise EvaluationContractError("ASK config_hash must be a 64-character digest")
    return config_hash


def _metric(name: str, value: float, *, quadrant: str) -> dict[str, object]:
    return {"name": name, "value": value, "tier": "T0", "quadrant": quadrant}


def _ratio(numerator: int, denominator: int) -> float:
    return 1.0 if denominator == 0 else numerator / denominator


def _ratio_sum(values: Sequence[float]) -> float:
    return 0.0 if not values else sum(values) / len(values)
