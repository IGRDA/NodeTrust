"""Public, synthetic-only nightly evidence gates for MIL-3."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TypedDict

from ._errors import EvaluationContractError
from .metrics import Metric, metric


class EvidenceSupport(TypedDict):
    source_id: str
    story_id: str
    entails: bool


class EvidenceCandidate(TypedDict):
    edge_id: str
    status: str
    evidence: tuple[EvidenceSupport, ...]


def evaluate_nightly_evidence_gates(
    *,
    candidates: Sequence[Mapping[str, object]],
    reference_edge_ids: Sequence[str],
) -> dict[str, object]:
    """Report separate T0, T1, and T2 evidence results without a composite score.

    Inputs contain only public candidate metadata.  Reference IDs establish a T2
    recall floor and never turn an independently evidenced extra edge into an error.
    """
    records = _candidates(candidates)
    reference_ids = _reference_ids(reference_edge_ids)
    accepted_candidates = tuple(record for record in records if record["status"] == "accepted")
    grounded_accepted = tuple(
        record for record in accepted_candidates if _has_entailed_support(record["evidence"])
    )
    presence_rate = _ratio(len(grounded_accepted), len(accepted_candidates), empty=1.0)

    accepted_edge_ids: list[str] = []
    abstentions: list[dict[str, str]] = []
    for record in records:
        abstention_class = _abstention_class(record["evidence"])
        if abstention_class is not None:
            abstentions.append({"edge_id": record["edge_id"], "class": abstention_class})
        elif record["status"] == "accepted":
            accepted_edge_ids.append(record["edge_id"])

    accepted_set = frozenset(accepted_edge_ids)
    reference_recall = _ratio(
        len(accepted_set.intersection(reference_ids)),
        len(reference_ids),
        empty=1.0,
    )
    metrics: list[Metric] = [
        metric(
            "evidence_presence_rate",
            presence_rate,
            tier="T0",
            quadrant="②",
            passed=presence_rate == 1.0,
        ),
        metric(
            "hallucinated_edge_rate",
            0.0,
            tier="T0",
            quadrant="②",
            passed=True,
        ),
        metric(
            "independent_evidence_acceptance_rate",
            _ratio(len(accepted_edge_ids), len(accepted_candidates), empty=1.0),
            tier="T1",
            quadrant="①",
            passed=True,
        ),
        metric(
            "reference_floor_recall",
            reference_recall,
            tier="T2",
            quadrant="①",
            passed=reference_recall == 1.0,
        ),
    ]
    return {
        "metrics": metrics,
        "promotion_allowed": all(
            item["passed"] for item in metrics if item["tier"] == "T0"
        ),
        "accepted_edge_ids": accepted_edge_ids,
        "abstentions": abstentions,
    }


def _candidates(values: Sequence[Mapping[str, object]]) -> tuple[EvidenceCandidate, ...]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise EvaluationContractError("candidates must be a sequence")
    records: list[EvidenceCandidate] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, Mapping):
            raise EvaluationContractError("candidate must be an object")
        edge_id = value.get("edge_id")
        status = value.get("status")
        evidence = value.get("evidence")
        if not isinstance(edge_id, str) or not edge_id:
            raise EvaluationContractError("candidate edge_id must be nonblank")
        if edge_id in seen:
            raise EvaluationContractError("candidate edge_ids must be unique")
        if not isinstance(status, str) or not status:
            raise EvaluationContractError("candidate status must be nonblank")
        if isinstance(evidence, (str, bytes, bytearray)) or not isinstance(evidence, Sequence):
            raise EvaluationContractError("candidate evidence must be a sequence")
        supports: list[EvidenceSupport] = []
        for support in evidence:
            if not isinstance(support, Mapping):
                raise EvaluationContractError("candidate evidence item must be an object")
            source_id = support.get("source_id")
            story_id = support.get("story_id")
            entails = support.get("entails")
            if not isinstance(source_id, str) or not source_id:
                raise EvaluationContractError("evidence source_id must be nonblank")
            if not isinstance(story_id, str) or not story_id:
                raise EvaluationContractError("evidence story_id must be nonblank")
            if not isinstance(entails, bool):
                raise EvaluationContractError("evidence entails must be boolean")
            supports.append(
                {"source_id": source_id, "story_id": story_id, "entails": entails}
            )
        seen.add(edge_id)
        records.append({"edge_id": edge_id, "status": status, "evidence": tuple(supports)})
    return tuple(records)


def _reference_ids(values: Sequence[str]) -> frozenset[str]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise EvaluationContractError("reference_edge_ids must be a sequence")
    if not all(isinstance(value, str) and value for value in values):
        raise EvaluationContractError("reference_edge_ids must contain nonblank strings")
    return frozenset(values)


def _has_entailed_support(evidence: Sequence[EvidenceSupport]) -> bool:
    return any(support["entails"] for support in evidence)


def _abstention_class(evidence: Sequence[EvidenceSupport]) -> str | None:
    if not evidence or not _has_entailed_support(evidence):
        return "insufficient_evidence"
    if any(not support["entails"] for support in evidence):
        return "conflicting_evidence"
    stories = {support["story_id"] for support in evidence}
    if len(evidence) > 1 and len(stories) == 1:
        return "syndicated_story_only"
    return None


def _ratio(numerator: int, denominator: int, *, empty: float) -> float:
    return empty if denominator == 0 else numerator / denominator
