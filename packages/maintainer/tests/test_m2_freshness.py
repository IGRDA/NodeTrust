"""MIL-2 freshness, durable watch-target, and next-check policy for OPS-001."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from importlib import import_module
from pathlib import Path
from typing import Literal, Protocol, cast

import pytest
from hypothesis import given as hypothesis_given
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
FEATURE_PATH = REPOSITORY_ROOT / "contracts/features/BEH-031-watch-target-revival.feature"
SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/watch_target.schema.json"
POLICY_HASH = "8a" * 32
TARGET_ID = "144b1e5a-e346-48ca-b866-3af98665ee76"
PARTY_ID = "bc199bd4-5fc4-4d1f-b220-885bfaa467a9"

CheckOutcome = Literal["evidence", "empty", "failure"]

scenarios(str(FEATURE_PATH))


class _FreshnessAssessment(Protocol):
    target_days: int
    overdue: bool
    next_check_at: datetime
    fact_version_required: bool


class _MaintainerSurface(Protocol):
    def assess_freshness(
        self,
        predicate: str,
        *,
        last_verified_at: datetime | None,
        as_of: datetime,
        transaction_status: str | None = None,
    ) -> _FreshnessAssessment: ...

    def apply_watch_check(
        self,
        target: Mapping[str, object],
        *,
        outcome: CheckOutcome,
        checked_at: datetime,
        empty_demotion_threshold: int = 3,
        failure_quarantine_threshold: int = 3,
    ) -> Mapping[str, object]: ...

    def plan_due_checks(
        self,
        targets: Sequence[Mapping[str, object]],
        *,
        as_of: datetime,
        limit: int,
    ) -> Sequence[Mapping[str, object]]: ...


def _surface() -> _MaintainerSurface:
    try:
        module = import_module("nodetrust_maintainer")
    except ModuleNotFoundError:
        pytest.fail(
            "T132 must provide the public nodetrust_maintainer policy surface",
            pytrace=False,
        )
    missing = [
        name
        for name in ("assess_freshness", "apply_watch_check", "plan_due_checks")
        if not callable(getattr(module, name, None))
    ]
    assert not missing, f"T132 must export the maintainer operations: {missing}"
    return cast(_MaintainerSurface, module)


def _instant(day: int, hour: int = 8) -> datetime:
    return datetime(2026, 9, day, hour, tzinfo=UTC)


def _watch_target(
    *,
    state: Literal["active", "demoted", "quarantined"] = "active",
    yield_score: float = 4.0,
    consecutive_empty: int = 0,
    consecutive_failures: int = 0,
    next_check_at: datetime | None = None,
) -> dict[str, object]:
    next_check = next_check_at or _instant(8)
    if state == "active":
        status: dict[str, object] = {"state": "active"}
    elif state == "demoted":
        status = {
            "state": "demoted",
            "reason": "scheduled checks produced no useful evidence",
            "demoted_at": "2026-09-07T08:00:00Z",
        }
    else:
        status = {
            "state": "quarantined",
            "reason": "scheduled source checks failed",
            "quarantined_at": "2026-09-07T08:00:00Z",
            "backoff_until": "2026-09-09T08:00:00Z",
        }
    return {
        "watch_target_id": TARGET_ID,
        "target": {"kind": "company", "party_id": PARTY_ID},
        "predicate_scope": ["OWNS"],
        "source_policy": {
            "policy_id": "approved-public-sources-v4",
            "hash_algorithm": "sha256",
            "policy_hash": POLICY_HASH,
        },
        "cadence_days": 30,
        "next_check_at": next_check.isoformat().replace("+00:00", "Z"),
        "priority": {"rank": 80, "reason": "ownership is decision-relevant"},
        "yield_score": yield_score,
        "consecutive_empty": consecutive_empty,
        "consecutive_failures": consecutive_failures,
        "verification": {
            "state": "verified",
            "last_verified_at": "2026-08-08T08:00:00Z",
        },
        "status": status,
        "valid_from": "2026-01-01T00:00:00Z",
        "valid_from_unknown_reason": None,
        "valid_to": None,
        "recorded_from": "2026-01-01T00:00:00Z",
        "recorded_to": None,
    }


def _mapping(value: object) -> Mapping[str, object]:
    assert isinstance(value, Mapping)
    return cast(Mapping[str, object], value)


def _status(target: Mapping[str, object]) -> Mapping[str, object]:
    return _mapping(target["status"])


def _timestamp(value: object) -> datetime:
    assert isinstance(value, str)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    return parsed.astimezone(UTC)


@pytest.mark.parametrize(
    ("predicate", "transaction_status", "target_days"),
    (
        ("SANCTIONED_BY", None, 1),
        ("HOLDS_ROLE_AT", None, 7),
        ("OWNS", None, 30),
        ("OWNS", "announced", 3),
        ("OWNS", "signed", 3),
        ("OWNS", "approved", 3),
        ("ACCOUNT_AT", None, 90),
        ("CORRESPONDENT_FOR", None, 90),
    ),
)
def test_freshness_targets_are_predicate_specific_and_transaction_aware(
    predicate: str,
    transaction_status: str | None,
    target_days: int,
) -> None:
    as_of = _instant(8)
    assessment = _surface().assess_freshness(
        predicate,
        last_verified_at=as_of - timedelta(days=target_days),
        as_of=as_of,
        transaction_status=transaction_status,
    )

    assert assessment.target_days == target_days
    assert assessment.overdue is True
    assert assessment.next_check_at == as_of
    assert assessment.fact_version_required is False, (
        "a due or MAINTAIN check is operational state, not a new FactVersion"
    )


@hypothesis_given(
    elapsed_seconds=st.integers(min_value=0, max_value=31 * 86_400),
)
def test_ownership_freshness_boundary_is_inclusive_and_deterministic(
    elapsed_seconds: int,
) -> None:
    verified = _instant(1)
    as_of = verified + timedelta(seconds=elapsed_seconds)

    first = _surface().assess_freshness(
        "OWNS",
        last_verified_at=verified,
        as_of=as_of,
    )
    second = _surface().assess_freshness(
        "OWNS",
        last_verified_at=verified,
        as_of=as_of,
    )

    assert first == second
    assert first.overdue is (elapsed_seconds >= 30 * 86_400)
    assert first.next_check_at == verified + timedelta(days=30)


def test_never_checked_target_is_due_without_fabricating_a_verification_time() -> None:
    assessment = _surface().assess_freshness(
        "HOLDS_ROLE_AT",
        last_verified_at=None,
        as_of=_instant(8),
    )

    assert assessment.overdue is True
    assert assessment.next_check_at == _instant(8)
    assert assessment.fact_version_required is False


@dataclass
class _ScenarioState:
    target: dict[str, object] | None = None
    original_score: float = 0.0
    entity_observation_count: int = 0


@pytest.fixture
def target_scenario() -> _ScenarioState:
    return _ScenarioState()


@given("an active watch target with a positive yield score")
def _given_active_target(target_scenario: _ScenarioState) -> None:
    target_scenario.target = _watch_target(yield_score=4.0)
    target_scenario.original_score = 4.0


@given("a demoted watch target retained in operational memory")
def _given_demoted_target(target_scenario: _ScenarioState) -> None:
    target_scenario.target = _watch_target(
        state="demoted",
        yield_score=0.5,
        consecutive_empty=3,
    )
    target_scenario.original_score = 0.5


@given("an active watch target whose source can fail")
def _given_failure_target(target_scenario: _ScenarioState) -> None:
    target_scenario.target = _watch_target(yield_score=2.0)
    target_scenario.original_score = 2.0


def _apply_repeated(
    target: Mapping[str, object],
    *,
    outcome: CheckOutcome,
    count: int,
) -> dict[str, object]:
    current = dict(target)
    for offset in range(count):
        current = dict(
            _surface().apply_watch_check(
                current,
                outcome=outcome,
                checked_at=_instant(8) + timedelta(hours=offset),
            )
        )
    return current


@when(parsers.parse("{count:d} scheduled checks return no useful evidence"))
def _when_empty_checks(target_scenario: _ScenarioState, count: int) -> None:
    assert target_scenario.target is not None
    target_scenario.target = _apply_repeated(
        target_scenario.target,
        outcome="empty",
        count=count,
    )


@when("a scheduled check yields useful evidence")
def _when_evidence_yields(target_scenario: _ScenarioState) -> None:
    assert target_scenario.target is not None
    target_scenario.target = dict(
        _surface().apply_watch_check(
            target_scenario.target,
            outcome="evidence",
            checked_at=_instant(8),
        )
    )


@when(parsers.parse("{count:d} scheduled checks fail"))
def _when_checks_fail(target_scenario: _ScenarioState, count: int) -> None:
    assert target_scenario.target is not None
    target_scenario.target = _apply_repeated(
        target_scenario.target,
        outcome="failure",
        count=count,
    )


@then(parsers.parse('the target is retained with status "{state}"'))
@then(parsers.parse('the target status is "{state}"'))
def _then_status(target_scenario: _ScenarioState, state: str) -> None:
    assert target_scenario.target is not None
    assert target_scenario.target["watch_target_id"] == TARGET_ID
    assert _status(target_scenario.target)["state"] == state


@then("its yield score has decayed")
def _then_score_decayed(target_scenario: _ScenarioState) -> None:
    assert target_scenario.target is not None
    assert 0 <= cast(float, target_scenario.target["yield_score"]) < target_scenario.original_score


@then("it has a future next-check time")
def _then_future_check(target_scenario: _ScenarioState) -> None:
    assert target_scenario.target is not None
    assert _timestamp(target_scenario.target["next_check_at"]) > _instant(8)


@then("its empty and failure streaks are reset")
def _then_streaks_reset(target_scenario: _ScenarioState) -> None:
    assert target_scenario.target is not None
    assert target_scenario.target["consecutive_empty"] == 0
    assert target_scenario.target["consecutive_failures"] == 0


@then("the useful evidence increases its decayed yield score")
def _then_score_increases(target_scenario: _ScenarioState) -> None:
    assert target_scenario.target is not None
    assert cast(float, target_scenario.target["yield_score"]) > target_scenario.original_score


@then("its next-check time is not before the quarantine backoff")
def _then_backoff_is_bounded(target_scenario: _ScenarioState) -> None:
    assert target_scenario.target is not None
    status = _status(target_scenario.target)
    assert _timestamp(target_scenario.target["next_check_at"]) >= _timestamp(
        status["backoff_until"]
    )


@then("the failures assert nothing about the entity's facts")
def _then_no_entity_observation(target_scenario: _ScenarioState) -> None:
    assert target_scenario.target is not None
    assert "fact" not in target_scenario.target
    assert "absence_observation" not in target_scenario.target
    assert "entity_observation" not in target_scenario.target


def test_every_watch_transition_remains_a_closed_ctr_014_record() -> None:
    jsonschema = import_module("jsonschema")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(
        schema,
        format_checker=jsonschema.FormatChecker(),
    )
    target: Mapping[str, object] = _watch_target()

    for outcome in cast(tuple[CheckOutcome, ...], ("empty", "failure", "evidence")):
        target = _surface().apply_watch_check(
            target,
            outcome=outcome,
            checked_at=_instant(8),
        )
        errors = sorted(validator.iter_errors(target), key=lambda error: list(error.path))
        assert not errors, [error.message for error in errors]
        assert set(target) == set(schema["required"])


def test_planner_emits_only_bounded_specific_due_questions() -> None:
    overdue_high = _watch_target(next_check_at=_instant(7))
    overdue_low = _watch_target(next_check_at=_instant(6))
    cast(dict[str, object], overdue_low["priority"])["rank"] = 10
    future = _watch_target(next_check_at=_instant(9))
    future["watch_target_id"] = "244b1e5a-e346-48ca-b866-3af98665ee76"

    planned = _surface().plan_due_checks(
        (future, overdue_low, overdue_high),
        as_of=_instant(8),
        limit=1,
    )

    assert len(planned) == 1
    task = planned[0]
    assert task["watch_target_id"] == TARGET_ID
    assert task["predicate_scope"] == ["OWNS"]
    question = task.get("question")
    assert isinstance(question, str) and PARTY_ID in question and "OWNS" in question
    assert "research completely" not in question.casefold()
    assert task["next_check_at"] == overdue_high["next_check_at"]


@pytest.mark.parametrize("limit", (0, -1, 10_001))
def test_planner_rejects_unbounded_limits_before_returning_work(limit: int) -> None:
    with pytest.raises((TypeError, ValueError)):
        _surface().plan_due_checks(
            (_watch_target(next_check_at=_instant(7)),),
            as_of=_instant(8),
            limit=limit,
        )
