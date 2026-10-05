"""BEH-003 MIL-2 reconciliation and bounded re-research contract."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from importlib import import_module
from typing import Literal, Protocol, cast

import pytest

FACT_ID = "40000000-0000-4000-8000-000000000004"
CLAIM_ID = "30000000-0000-4000-8000-000000000003"
RUN_ID = "20000000-0000-4000-8000-000000000002"
PERSON_ID = "50000000-0000-4000-8000-000000000005"
COMPANY_ID = "60000000-0000-4000-8000-000000000006"
DECIDED_AT = "2026-07-08T09:30:00Z"
AS_OF = "2026-07-08"

Budget = Mapping[str, int | float]


class _Result(Protocol):
    @property
    def disposition(self) -> Literal["accept", "reject", "abstain", "follow_up"]: ...

    @property
    def operation(self) -> Literal["create", "maintain", "retire", "supersede"] | None: ...

    @property
    def delta_cause(self) -> Literal["new_evidence", "re_evaluation", "correction"] | None: ...

    @property
    def fact_projection(self) -> Mapping[str, object] | None: ...

    @property
    def maintenance_update(self) -> Mapping[str, object] | None: ...

    @property
    def absence_observation(self) -> Mapping[str, object] | None: ...

    @property
    def follow_up_tasks(self) -> tuple[Mapping[str, object], ...]: ...

    @property
    def actionable_options(self) -> tuple[Mapping[str, object], ...]: ...


class _PolicyFactory(Protocol):
    def __call__(
        self,
        *,
        policy_version: str,
        minimum_creation_independence_groups: int,
        authoritative_source_rank_max: int,
        max_research_rounds: int,
        allowed_follow_up_sources: Sequence[str],
        follow_up_budget: Budget,
    ) -> object: ...


class _Reconcile(Protocol):
    def __call__(
        self,
        candidate: Mapping[str, object],
        *,
        existing_fact: Mapping[str, object] | None,
        judged_evidence: Sequence[Mapping[str, object]],
        signal: Mapping[str, object],
        policy: object,
        decided_at: str,
        research_round: int,
        remaining_budget: Budget,
    ) -> _Result: ...


def _api() -> tuple[_PolicyFactory, _Reconcile]:
    public = import_module("nodetrust_adjudication")
    missing = [
        name
        for name in ("ChangePolicy", "ReconciliationResult", "reconcile_change")
        if getattr(public, name, None) is None
    ]
    assert not missing, f"BEH-003 MIL-2 public reconciliation surface is missing: {missing}"
    policy = getattr(public, "ChangePolicy")
    reconcile = getattr(public, "reconcile_change")
    assert callable(policy)
    assert callable(reconcile)
    return cast(_PolicyFactory, policy), cast(_Reconcile, reconcile)


def _budget(**changes: int | float) -> dict[str, int | float]:
    value: dict[str, int | float] = {
        "max_tokens_in": 1024,
        "max_tokens_out": 256,
        "max_cost_usd": 0.25,
        "max_tool_calls": 2,
        "max_wall_seconds": 30,
    }
    value.update(changes)
    return value


def _policy() -> object:
    factory, _ = _api()
    return factory(
        policy_version="m2-change-policy-v1",
        minimum_creation_independence_groups=2,
        authoritative_source_rank_max=1,
        max_research_rounds=2,
        allowed_follow_up_sources=("approved_web", "company_primary", "registry"),
        follow_up_budget=_budget(),
    )


def _candidate(
    *,
    role: str = "CEO",
    valid_to: str | None = None,
    policy_version: str = "m2-change-policy-v1",
    extractor_version: str = "extractor-2.0.0",
    subject_id: str = PERSON_ID,
) -> dict[str, object]:
    return {
        "claim_id": CLAIM_ID,
        "run_id": RUN_ID,
        "subject_id": subject_id,
        "predicate": "HOLDS_ROLE_AT",
        "object_id": COMPANY_ID,
        "qualifiers": {"role": role, "exclusive": True},
        "valid_from": "2026-01-01",
        "valid_to": valid_to,
        "date_unknown_reason": None,
        "as_of": AS_OF,
        "policy_version": policy_version,
        "extractor_version": extractor_version,
        "taxonomy_version": "taxonomy-1.0.0",
    }


def _existing_fact() -> dict[str, object]:
    return {
        "fact_id": FACT_ID,
        "version_no": 1,
        "subject_id": PERSON_ID,
        "predicate": "HOLDS_ROLE_AT",
        "object_id": COMPANY_ID,
        "qualifiers": {"role": "CEO", "exclusive": True},
        "valid_from": "2026-01-01",
        "valid_to": None,
        "date_unknown_reason": None,
        "recorded_from": "2026-01-02T10:00:00Z",
        "recorded_to": None,
        "status": "accepted",
        "change_op": "create",
        "evidence_ids": ["evidence-retained"],
        "independence_groups": ["origin-company"],
        "confidence": 1.0,
        "last_verified_at": "2026-07-01T09:30:00Z",
        "retirement_evidence_id": None,
        "policy_version": "m1-change-policy-v1",
        "extractor_version": "extractor-1.0.0",
        "taxonomy_version": "taxonomy-1.0.0",
        "run_id": "10000000-0000-4000-8000-000000000001",
    }


def _evidence(
    ordinal: int,
    *,
    verdict: str = "entailed",
    independence_group: str | None = None,
    authority_rank: int = 2,
    evidence_id: str | None = None,
    supports_ending: bool = False,
) -> dict[str, object]:
    selected_id = evidence_id or f"evidence-{ordinal}"
    return {
        "evidence_id": selected_id,
        "document_version_id": f"document-{ordinal}",
        "source_id": f"source-{ordinal}",
        "quoted_text": (
            "Person P stepped down on 2026-06-30."
            if supports_ending
            else "Person P is chief executive of Company C."
        ),
        "entailment": {"verdict": verdict},
        "independence_group": independence_group or f"origin-{ordinal}",
        "source_authority_rank": authority_rank,
        "supports_ending": supports_ending,
    }


def _reconcile(
    candidate: Mapping[str, object],
    evidence: Sequence[Mapping[str, object]],
    *,
    existing_fact: Mapping[str, object] | None = None,
    signal: Mapping[str, object] | None = None,
    research_round: int = 0,
    remaining_budget: Budget | None = None,
) -> _Result:
    _, reconcile = _api()
    return reconcile(
        candidate,
        existing_fact=existing_fact,
        judged_evidence=evidence,
        signal={"kind": "claim"} if signal is None else signal,
        policy=_policy(),
        decided_at=DECIDED_AT,
        research_round=research_round,
        remaining_budget=_budget() if remaining_budget is None else remaining_budget,
    )


def _fact(result: _Result) -> Mapping[str, object]:
    assert result.fact_projection is not None
    return result.fact_projection


def test_beh_003_m2_public_reconciliation_surface_exists() -> None:
    _api()


@pytest.mark.parametrize(
    ("evidence", "expected_disposition"),
    (
        ([_evidence(1, authority_rank=1)], "accept"),
        ([_evidence(1), _evidence(2)], "accept"),
        (
            [
                _evidence(1, independence_group="syndicated-origin"),
                _evidence(2, independence_group="syndicated-origin"),
            ],
            "follow_up",
        ),
        ([_evidence(1, verdict="not_entailed", authority_rank=1)], "reject"),
    ),
)
def test_create_uses_the_high_authority_or_independent_corroboration_bar(
    evidence: list[dict[str, object]],
    expected_disposition: str,
) -> None:
    candidate = _candidate()
    retained_candidate = deepcopy(candidate)
    retained_evidence = deepcopy(evidence)

    result = _reconcile(candidate, evidence)

    assert result.disposition == expected_disposition
    assert result.operation == "create"
    assert candidate == retained_candidate
    assert evidence == retained_evidence
    if expected_disposition == "accept":
        fact = _fact(result)
        assert fact["version_no"] == 1
        assert fact["status"] == "accepted"
        assert fact["change_op"] == "create"
        assert fact["evidence_ids"] == sorted(
            cast(str, item["evidence_id"])
            for item in evidence
            if cast(Mapping[str, object], item["entailment"])["verdict"] == "entailed"
        )
        assert result.delta_cause == "new_evidence"
        assert result.follow_up_tasks == ()
    else:
        assert result.fact_projection is None
        assert result.delta_cause is None
        assert len(result.follow_up_tasks) <= 1


def test_maintain_refreshes_verification_without_a_fact_version_or_delta() -> None:
    existing = _existing_fact()
    retained = deepcopy(existing)
    evidence = [_evidence(2, authority_rank=2)]

    result = _reconcile(_candidate(), evidence, existing_fact=existing)

    assert result.disposition == "accept"
    assert result.operation == "maintain"
    assert result.delta_cause is None
    assert result.fact_projection is None
    assert result.absence_observation is None
    assert result.follow_up_tasks == ()
    assert result.maintenance_update == {
        "fact_id": FACT_ID,
        "last_verified_at": DECIDED_AT,
        "evidence_ids": ["evidence-2"],
    }
    assert existing == retained


@pytest.mark.parametrize(
    ("candidate", "evidence", "expected_cause"),
    (
        (
            _candidate(role="CO-CEO"),
            [_evidence(2, authority_rank=1)],
            "new_evidence",
        ),
        (
            _candidate(
                role="CO-CEO",
                policy_version="m2-change-policy-v2",
                extractor_version="extractor-2.1.0",
            ),
            [_evidence(1, authority_rank=1, evidence_id="evidence-retained")],
            "re_evaluation",
        ),
    ),
)
def test_supersede_distinguishes_source_change_from_interpretation_change(
    candidate: dict[str, object],
    evidence: list[dict[str, object]],
    expected_cause: str,
) -> None:
    existing = _existing_fact()

    result = _reconcile(candidate, evidence, existing_fact=existing)

    assert result.disposition == "accept"
    assert result.operation == "supersede"
    assert result.delta_cause == expected_cause
    fact = _fact(result)
    assert fact["fact_id"] == FACT_ID
    assert fact["version_no"] == 2
    assert fact["status"] == "accepted"
    assert fact["change_op"] == "supersede"
    assert fact["qualifiers"] == candidate["qualifiers"]
    assert fact["evidence_ids"] == [evidence[0]["evidence_id"]]
    assert fact["policy_version"] == candidate["policy_version"]
    assert fact["extractor_version"] == candidate["extractor_version"]
    if expected_cause == "re_evaluation":
        assert fact["evidence_ids"] == existing["evidence_ids"]


def test_positive_entailed_ending_evidence_is_the_only_retirement_path() -> None:
    existing = _existing_fact()
    ending = _evidence(3, authority_rank=1, supports_ending=True)

    result = _reconcile(
        _candidate(valid_to="2026-06-30"),
        [ending],
        existing_fact=existing,
        signal={
            "kind": "positive_ending",
            "fact_id": FACT_ID,
            "valid_to": "2026-06-30",
            "evidence_id": ending["evidence_id"],
        },
    )

    assert result.disposition == "accept"
    assert result.operation == "retire"
    assert result.delta_cause == "new_evidence"
    retired = _fact(result)
    assert retired["fact_id"] == FACT_ID
    assert retired["version_no"] == 2
    assert retired["status"] == "retired"
    assert retired["change_op"] == "retire"
    assert retired["valid_to"] == "2026-06-30"
    assert retired["retirement_evidence_id"] == ending["evidence_id"]
    assert ending["evidence_id"] in cast(Sequence[object], retired["evidence_ids"])
    assert result.absence_observation is None


def test_absence_records_an_observation_and_never_retires() -> None:
    existing = _existing_fact()
    retained = deepcopy(existing)

    result = _reconcile(
        _candidate(valid_to="2026-06-30"),
        [_evidence(4, authority_rank=1)],
        existing_fact=existing,
        signal={
            "kind": "absence",
            "fact_id": FACT_ID,
            "proposed_valid_to": "2026-06-30",
        },
    )

    assert result.disposition == "follow_up"
    assert result.operation != "retire"
    assert result.delta_cause is None
    assert result.fact_projection is None
    assert result.maintenance_update is None
    assert result.absence_observation is not None
    assert result.absence_observation["fact_id"] == FACT_ID
    assert "valid_to" not in result.absence_observation
    assert "retirement_evidence_id" not in result.absence_observation
    assert len(result.follow_up_tasks) == 1
    assert existing == retained


def test_a_successor_without_departure_or_role_scope_retires_nobody() -> None:
    existing = _existing_fact()
    successor = _candidate(subject_id="70000000-0000-4000-8000-000000000007")

    result = _reconcile(
        successor,
        [_evidence(5, authority_rank=1)],
        existing_fact=existing,
        signal={
            "kind": "successor_conflict",
            "incumbent_fact_id": FACT_ID,
            "role_scope": None,
        },
    )

    assert result.disposition == "follow_up"
    assert result.operation != "retire"
    assert result.fact_projection is None
    assert result.absence_observation is None
    assert len(result.follow_up_tasks) == 1


def test_insufficient_evidence_emits_one_specific_deterministic_bounded_task() -> None:
    candidate = _candidate()
    evidence = [_evidence(1)]

    first = _reconcile(candidate, evidence, research_round=0)
    second = _reconcile(deepcopy(candidate), deepcopy(evidence), research_round=0)

    assert first.disposition == second.disposition == "follow_up"
    assert first.follow_up_tasks == second.follow_up_tasks
    assert len(first.follow_up_tasks) == 1
    task = first.follow_up_tasks[0]
    assert PERSON_ID in cast(str, task["question"])
    assert "HOLDS_ROLE_AT" in cast(str, task["question"])
    assert task["allowed_sources"] == ["approved_web", "company_primary", "registry"]
    assert "opensanctions" not in cast(Sequence[object], task["allowed_sources"])
    assert task["research_round"] == 1
    assert task["as_of"] == AS_OF
    assert task["run_id"] == RUN_ID
    task_budget = cast(Mapping[str, int | float], task["budget"])
    for field, value in task_budget.items():
        assert value <= _budget()[field]


@pytest.mark.parametrize(
    ("research_round", "remaining_budget"),
    (
        (2, _budget()),
        (0, _budget(max_tool_calls=0)),
    ),
)
def test_research_round_or_budget_exhaustion_stops_without_a_human_queue(
    research_round: int,
    remaining_budget: dict[str, int | float],
) -> None:
    result = _reconcile(
        _candidate(),
        [_evidence(1)],
        research_round=research_round,
        remaining_budget=remaining_budget,
    )

    assert result.disposition == "abstain"
    assert result.fact_projection is None
    assert result.follow_up_tasks == ()
    assert result.actionable_options
    serialized = repr(result.actionable_options).casefold()
    assert "human" not in serialized
    assert "review_queue" not in serialized
    assert "next" in serialized or "retry" in serialized or "resume" in serialized


@pytest.mark.parametrize(
    ("changes", "error_fragment"),
    (
        ({"max_research_rounds": -1}, "round"),
        ({"allowed_follow_up_sources": ("opensanctions",)}, "opensanctions"),
        ({"minimum_creation_independence_groups": 0}, "independence"),
    ),
)
def test_change_policy_rejects_unbounded_or_reference_leaking_values(
    changes: dict[str, object],
    error_fragment: str,
) -> None:
    factory, _ = _api()
    arguments: dict[str, object] = {
        "policy_version": "m2-change-policy-v1",
        "minimum_creation_independence_groups": 2,
        "authoritative_source_rank_max": 1,
        "max_research_rounds": 2,
        "allowed_follow_up_sources": ("approved_web", "company_primary", "registry"),
        "follow_up_budget": _budget(),
    }
    arguments.update(changes)

    with pytest.raises((TypeError, ValueError), match=error_fragment):
        factory(**arguments)  # type: ignore[arg-type]
