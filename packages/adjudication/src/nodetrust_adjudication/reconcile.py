"""Pure MIL-2 CREATE, MAINTAIN, RETIRE, and SUPERSEDE reconciliation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal, cast

from .change_policy import BUDGET_FIELDS, Budget, ChangePolicy, validate_budget

Disposition = Literal["accept", "reject", "abstain", "follow_up"]
Operation = Literal["create", "maintain", "retire", "supersede"]
DeltaCause = Literal["new_evidence", "re_evaluation", "correction"]

_FACT_VALUE_FIELDS = (
    "subject_id",
    "predicate",
    "object_id",
    "qualifiers",
    "valid_from",
    "valid_to",
    "date_unknown_reason",
)
_FACT_VERSION_FIELDS = (
    "policy_version",
    "extractor_version",
    "taxonomy_version",
    "run_id",
)
_REQUIRED_CANDIDATE_FIELDS = (
    "claim_id",
    "run_id",
    "subject_id",
    "predicate",
    "object_id",
    "qualifiers",
    "valid_from",
    "valid_to",
    "date_unknown_reason",
    "as_of",
    "policy_version",
    "extractor_version",
    "taxonomy_version",
)
_ENDING_SIGNAL = "positive_ending"
_ABSENCE_SIGNAL = "absence"
_SUCCESSOR_SIGNAL = "successor_conflict"


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    """One immutable decision envelope returned by reconciliation."""

    disposition: Disposition
    operation: Operation | None = None
    delta_cause: DeltaCause | None = None
    fact_projection: Mapping[str, object] | None = None
    maintenance_update: Mapping[str, object] | None = None
    absence_observation: Mapping[str, object] | None = None
    follow_up_tasks: tuple[Mapping[str, object], ...] = ()
    actionable_options: tuple[Mapping[str, object], ...] = ()


def reconcile_change(
    candidate: Mapping[str, object],
    *,
    existing_fact: Mapping[str, object] | None,
    judged_evidence: Sequence[Mapping[str, object]],
    signal: Mapping[str, object],
    policy: object,
    decided_at: str,
    research_round: int,
    remaining_budget: Budget,
) -> ReconciliationResult:
    """Reconcile a candidate without I/O or mutation of caller-owned values."""

    selected_policy = _require_policy(policy)
    _validate_candidate(candidate)
    _validate_existing_fact(existing_fact)
    _validate_signal(signal)
    _require_non_empty_string(decided_at, "decided_at")
    if isinstance(research_round, bool) or not isinstance(research_round, int):
        raise TypeError("research_round must be an integer")
    if research_round < 0:
        raise ValueError("research_round must be non-negative")
    available_budget = validate_budget(
        remaining_budget,
        name="remaining_budget",
        allow_zero=True,
    )
    evidence = _validate_evidence(judged_evidence)
    entailed = tuple(item for item in evidence if _verdict(item) == "entailed")
    signal_kind = cast(str, signal["kind"])

    if signal_kind == _ABSENCE_SIGNAL:
        return _absence_result(
            candidate,
            existing_fact=existing_fact,
            signal=signal,
            policy=selected_policy,
            decided_at=decided_at,
            research_round=research_round,
            remaining_budget=available_budget,
        )
    if signal_kind == _SUCCESSOR_SIGNAL:
        return _follow_up_or_abstain(
            candidate,
            operation=None,
            signal=signal,
            policy=selected_policy,
            research_round=research_round,
            remaining_budget=available_budget,
        )
    if signal_kind == _ENDING_SIGNAL:
        return _retirement_result(
            candidate,
            existing_fact=existing_fact,
            evidence=entailed,
            signal=signal,
            policy=selected_policy,
            decided_at=decided_at,
            research_round=research_round,
            remaining_budget=available_budget,
        )

    operation = _claim_operation(candidate, existing_fact)
    if not entailed:
        if evidence and all(
            _verdict(item) in {"not_entailed", "contradicted"} for item in evidence
        ):
            return ReconciliationResult(disposition="reject", operation=operation)
        return _follow_up_or_abstain(
            candidate,
            operation=operation,
            signal=signal,
            policy=selected_policy,
            research_round=research_round,
            remaining_budget=available_budget,
        )

    if operation == "maintain":
        assert existing_fact is not None
        return ReconciliationResult(
            disposition="accept",
            operation="maintain",
            maintenance_update={
                "fact_id": existing_fact["fact_id"],
                "last_verified_at": decided_at,
                "evidence_ids": _evidence_ids(entailed),
            },
        )

    if not _meets_change_bar(entailed, selected_policy):
        return _follow_up_or_abstain(
            candidate,
            operation=operation,
            signal=signal,
            policy=selected_policy,
            research_round=research_round,
            remaining_budget=available_budget,
        )

    if operation == "create":
        return ReconciliationResult(
            disposition="accept",
            operation="create",
            delta_cause="new_evidence",
            fact_projection=_create_projection(candidate, entailed, decided_at),
        )

    assert existing_fact is not None
    evidence_ids = _evidence_ids(entailed)
    old_evidence_ids = _string_list(existing_fact.get("evidence_ids", ()), "evidence_ids")
    cause: DeltaCause = (
        "re_evaluation" if set(evidence_ids) == set(old_evidence_ids) else "new_evidence"
    )
    return ReconciliationResult(
        disposition="accept",
        operation="supersede",
        delta_cause=cause,
        fact_projection=_supersede_projection(
            candidate,
            existing_fact,
            evidence_ids=evidence_ids,
            decided_at=decided_at,
        ),
    )


def _require_policy(policy: object) -> ChangePolicy:
    if not isinstance(policy, ChangePolicy):
        raise TypeError("policy must be a ChangePolicy")
    return policy


def _validate_candidate(candidate: Mapping[str, object]) -> None:
    if not isinstance(candidate, Mapping):
        raise TypeError("candidate must be a mapping")
    missing = [field for field in _REQUIRED_CANDIDATE_FIELDS if field not in candidate]
    if missing:
        raise ValueError(f"candidate is missing required fields: {missing}")
    for field in (
        "claim_id",
        "run_id",
        "subject_id",
        "predicate",
        "object_id",
        "as_of",
        "policy_version",
        "extractor_version",
        "taxonomy_version",
    ):
        _require_non_empty_string(candidate[field], f"candidate.{field}")
    if not isinstance(candidate["qualifiers"], Mapping):
        raise TypeError("candidate.qualifiers must be a mapping")
    for field in ("valid_from", "valid_to", "date_unknown_reason"):
        value = candidate[field]
        if value is not None:
            _require_non_empty_string(value, f"candidate.{field}")


def _validate_existing_fact(existing_fact: Mapping[str, object] | None) -> None:
    if existing_fact is None:
        return
    if not isinstance(existing_fact, Mapping):
        raise TypeError("existing_fact must be a mapping or None")
    for field in ("fact_id", "version_no", *_FACT_VALUE_FIELDS):
        if field not in existing_fact:
            raise ValueError(f"existing_fact is missing required field {field!r}")
    _require_non_empty_string(existing_fact["fact_id"], "existing_fact.fact_id")
    version = existing_fact["version_no"]
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("existing_fact.version_no must be a positive integer")
    if not isinstance(existing_fact["qualifiers"], Mapping):
        raise TypeError("existing_fact.qualifiers must be a mapping")


def _validate_signal(signal: Mapping[str, object]) -> None:
    if not isinstance(signal, Mapping):
        raise TypeError("signal must be a mapping")
    if "kind" not in signal:
        raise ValueError("signal is missing required field 'kind'")
    _require_non_empty_string(signal["kind"], "signal.kind")


def _validate_evidence(
    judged_evidence: Sequence[Mapping[str, object]],
) -> tuple[Mapping[str, object], ...]:
    if isinstance(judged_evidence, (str, bytes)) or not isinstance(judged_evidence, Sequence):
        raise TypeError("judged_evidence must be a sequence")
    retained: list[Mapping[str, object]] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(judged_evidence):
        if not isinstance(item, Mapping):
            raise TypeError(f"judged_evidence[{index}] must be a mapping")
        for field in (
            "evidence_id",
            "document_version_id",
            "source_id",
            "quoted_text",
            "entailment",
            "independence_group",
            "source_authority_rank",
        ):
            if field not in item:
                raise ValueError(f"judged_evidence[{index}] is missing {field!r}")
        for field in (
            "evidence_id",
            "document_version_id",
            "source_id",
            "quoted_text",
            "independence_group",
        ):
            _require_non_empty_string(item[field], f"judged_evidence[{index}].{field}")
        evidence_id = cast(str, item["evidence_id"])
        if evidence_id in seen_ids:
            raise ValueError("judged evidence IDs must be unique")
        seen_ids.add(evidence_id)
        entailment = item["entailment"]
        if not isinstance(entailment, Mapping):
            raise TypeError(f"judged_evidence[{index}].entailment must be a mapping")
        verdict = entailment.get("verdict")
        _require_non_empty_string(verdict, f"judged_evidence[{index}].entailment.verdict")
        rank = item["source_authority_rank"]
        if isinstance(rank, bool) or not isinstance(rank, int) or rank < 1:
            raise ValueError(
                f"judged_evidence[{index}].source_authority_rank must be a positive integer"
            )
        if "supports_ending" in item and not isinstance(item["supports_ending"], bool):
            raise TypeError(f"judged_evidence[{index}].supports_ending must be boolean")
        retained.append(item)
    return tuple(retained)


def _verdict(evidence: Mapping[str, object]) -> str:
    entailment = cast(Mapping[str, object], evidence["entailment"])
    return cast(str, entailment["verdict"])


def _claim_operation(
    candidate: Mapping[str, object], existing_fact: Mapping[str, object] | None
) -> Operation:
    if existing_fact is None:
        return "create"
    if all(candidate[field] == existing_fact[field] for field in _FACT_VALUE_FIELDS):
        return "maintain"
    return "supersede"


def _meets_change_bar(evidence: Sequence[Mapping[str, object]], policy: ChangePolicy) -> bool:
    authoritative = any(
        cast(int, item["source_authority_rank"]) <= policy.authoritative_source_rank_max
        for item in evidence
    )
    groups = {cast(str, item["independence_group"]) for item in evidence}
    return authoritative or len(groups) >= policy.minimum_creation_independence_groups


def _evidence_ids(evidence: Sequence[Mapping[str, object]]) -> list[str]:
    return sorted(cast(str, item["evidence_id"]) for item in evidence)


def _create_projection(
    candidate: Mapping[str, object],
    evidence: Sequence[Mapping[str, object]],
    decided_at: str,
) -> Mapping[str, object]:
    projection = {
        field: deepcopy(candidate[field]) for field in (*_FACT_VALUE_FIELDS, *_FACT_VERSION_FIELDS)
    }
    projection.update(
        {
            "version_no": 1,
            "status": "accepted",
            "change_op": "create",
            "evidence_ids": _evidence_ids(evidence),
            "independence_groups": sorted(
                {cast(str, item["independence_group"]) for item in evidence}
            ),
            "last_verified_at": decided_at,
            "recorded_from": decided_at,
            "recorded_to": None,
            "retirement_evidence_id": None,
        }
    )
    return projection


def _supersede_projection(
    candidate: Mapping[str, object],
    existing_fact: Mapping[str, object],
    *,
    evidence_ids: list[str],
    decided_at: str,
) -> Mapping[str, object]:
    projection = deepcopy(dict(existing_fact))
    for field in (*_FACT_VALUE_FIELDS, *_FACT_VERSION_FIELDS):
        projection[field] = deepcopy(candidate[field])
    projection.update(
        {
            "version_no": cast(int, existing_fact["version_no"]) + 1,
            "status": "accepted",
            "change_op": "supersede",
            "evidence_ids": list(evidence_ids),
            "last_verified_at": decided_at,
            "recorded_from": decided_at,
            "recorded_to": None,
            "retirement_evidence_id": None,
        }
    )
    return projection


def _retirement_result(
    candidate: Mapping[str, object],
    *,
    existing_fact: Mapping[str, object] | None,
    evidence: Sequence[Mapping[str, object]],
    signal: Mapping[str, object],
    policy: ChangePolicy,
    decided_at: str,
    research_round: int,
    remaining_budget: Budget,
) -> ReconciliationResult:
    matching = _matching_ending_evidence(
        candidate,
        existing_fact=existing_fact,
        evidence=evidence,
        signal=signal,
        policy=policy,
    )
    if existing_fact is None or matching is None:
        return _follow_up_or_abstain(
            candidate,
            operation=None,
            signal=signal,
            policy=policy,
            research_round=research_round,
            remaining_budget=remaining_budget,
        )

    evidence_id = cast(str, matching["evidence_id"])
    retained_ids = _string_list(existing_fact.get("evidence_ids", ()), "evidence_ids")
    retained_ids.append(evidence_id)
    projection = deepcopy(dict(existing_fact))
    projection.update(
        {
            "version_no": cast(int, existing_fact["version_no"]) + 1,
            "status": "retired",
            "change_op": "retire",
            "valid_to": signal["valid_to"],
            "evidence_ids": sorted(set(retained_ids)),
            "retirement_evidence_id": evidence_id,
            "last_verified_at": decided_at,
            "recorded_from": decided_at,
            "recorded_to": None,
            **{field: deepcopy(candidate[field]) for field in _FACT_VERSION_FIELDS},
        }
    )
    return ReconciliationResult(
        disposition="accept",
        operation="retire",
        delta_cause=("re_evaluation" if evidence_id in retained_ids[:-1] else "new_evidence"),
        fact_projection=projection,
    )


def _matching_ending_evidence(
    candidate: Mapping[str, object],
    *,
    existing_fact: Mapping[str, object] | None,
    evidence: Sequence[Mapping[str, object]],
    signal: Mapping[str, object],
    policy: ChangePolicy,
) -> Mapping[str, object] | None:
    if existing_fact is None:
        return None
    required_signal_fields = ("fact_id", "valid_to", "evidence_id")
    if any(field not in signal for field in required_signal_fields):
        return None
    if signal["fact_id"] != existing_fact["fact_id"]:
        return None
    if signal["valid_to"] != candidate["valid_to"] or signal["valid_to"] is None:
        return None
    evidence_id = signal["evidence_id"]
    for item in evidence:
        if (
            item["evidence_id"] == evidence_id
            and item.get("supports_ending") is True
            and cast(int, item["source_authority_rank"]) <= policy.authoritative_source_rank_max
        ):
            return item
    return None


def _absence_result(
    candidate: Mapping[str, object],
    *,
    existing_fact: Mapping[str, object] | None,
    signal: Mapping[str, object],
    policy: ChangePolicy,
    decided_at: str,
    research_round: int,
    remaining_budget: Budget,
) -> ReconciliationResult:
    observation: Mapping[str, object] | None = None
    if existing_fact is not None and signal.get("fact_id") == existing_fact.get("fact_id"):
        observation = {
            "kind": "absence",
            "fact_id": existing_fact["fact_id"],
            "claim_id": candidate["claim_id"],
            "run_id": candidate["run_id"],
            "observed_at": decided_at,
        }
    return _follow_up_or_abstain(
        candidate,
        operation=None,
        signal=signal,
        policy=policy,
        research_round=research_round,
        remaining_budget=remaining_budget,
        absence_observation=observation,
    )


def _follow_up_or_abstain(
    candidate: Mapping[str, object],
    *,
    operation: Operation | None,
    signal: Mapping[str, object],
    policy: ChangePolicy,
    research_round: int,
    remaining_budget: Budget,
    absence_observation: Mapping[str, object] | None = None,
) -> ReconciliationResult:
    exhausted = research_round >= policy.max_research_rounds or any(
        remaining_budget[field] <= 0 for field in BUDGET_FIELDS
    )
    if exhausted:
        return ReconciliationResult(
            disposition="abstain",
            operation=operation,
            absence_observation=absence_observation,
            actionable_options=(
                {
                    "action": "resume_research",
                    "next_step": "retry with a positive bounded budget or a later research round",
                },
            ),
        )

    task_budget = {
        field: min(policy.follow_up_budget[field], remaining_budget[field])
        for field in BUDGET_FIELDS
    }
    task = {
        "question": _follow_up_question(candidate, signal),
        "allowed_sources": list(policy.allowed_follow_up_sources),
        "research_round": research_round + 1,
        "as_of": candidate["as_of"],
        "run_id": candidate["run_id"],
        "budget": task_budget,
    }
    return ReconciliationResult(
        disposition="follow_up",
        operation=operation,
        absence_observation=absence_observation,
        follow_up_tasks=(task,),
    )


def _follow_up_question(candidate: Mapping[str, object], signal: Mapping[str, object]) -> str:
    subject = cast(str, candidate["subject_id"])
    predicate = cast(str, candidate["predicate"])
    object_id = cast(str, candidate["object_id"])
    kind = cast(str, signal["kind"])
    if kind == _ABSENCE_SIGNAL:
        return (
            f"Find authoritative positive ending evidence for {subject} {predicate} "
            f"{object_id}; absence alone cannot retire the fact."
        )
    if kind == _SUCCESSOR_SIGNAL:
        return (
            f"Establish the explicit role scope and departure evidence before reconciling "
            f"{subject} {predicate} {object_id}."
        )
    if kind == _ENDING_SIGNAL:
        return (
            f"Find authoritative entailed evidence with an explicit ending date for "
            f"{subject} {predicate} {object_id}."
        )
    return (
        f"Find authoritative or independently corroborated evidence for "
        f"{subject} {predicate} {object_id}."
    )


def _string_list(value: object, field: str) -> list[str]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError(f"{field} must be a sequence")
    result: list[str] = []
    for item in value:
        _require_non_empty_string(item, field)
        result.append(cast(str, item))
    return result


def _require_non_empty_string(value: object, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
