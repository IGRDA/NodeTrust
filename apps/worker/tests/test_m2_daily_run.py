"""Contract tests for the finite entity-day scheduler required by OPS-002."""

from __future__ import annotations

import importlib
import importlib.util
import threading
import time
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from copy import deepcopy
from datetime import date, timedelta
from types import ModuleType
from typing import cast

import pytest

_DAY = date(2026, 9, 9)
_CONFIG_HASH = "a" * 64
_MANIFEST_DIGEST = "b" * 64


def _daily_module() -> ModuleType:
    if importlib.util.find_spec("nodetrust_worker.daily") is None:
        pytest.fail("OPS-002 requires the public nodetrust_worker.daily scheduler surface")
    return importlib.import_module("nodetrust_worker.daily")


def _budget(
    daily: ModuleType,
    *,
    max_tokens_in: int = 2_000,
    max_tokens_out: int = 1_000,
    max_cost_usd: str = "0.50",
    max_tool_calls: int = 8,
    max_wall_seconds: int = 30,
    max_fetches_per_source: int = 2,
) -> object:
    return daily.EntityDayBudget(
        max_tokens_in=max_tokens_in,
        max_tokens_out=max_tokens_out,
        max_cost_usd=max_cost_usd,
        max_tool_calls=max_tool_calls,
        max_wall_seconds=max_wall_seconds,
        max_fetches_per_source=max_fetches_per_source,
    )


def _entity(
    daily: ModuleType,
    entity_id: str,
    *,
    priority: int = 0,
    remaining_work: Sequence[str] = (),
    open_questions: Sequence[str] = (),
    retry_checkpoint: object | None = None,
    budget: object | None = None,
) -> object:
    return daily.EntityDayRequest(
        entity_id=entity_id,
        priority=priority,
        budget=_budget(daily) if budget is None else budget,
        remaining_work=remaining_work,
        open_questions=open_questions,
        retry_checkpoint=retry_checkpoint,
    )


def _request(
    daily: ModuleType,
    entities: Sequence[object],
    *,
    mode: object = "deterministic",
    seed: object = 73,
    max_concurrency: object = 1,
    max_entity_jobs: object = 16,
    max_next_day_tasks: object = 16,
) -> object:
    return daily.DailyRunRequest(
        sim_date=_DAY,
        research_mode="synthetic",
        config_hash=_CONFIG_HASH,
        entities=entities,
        mode=mode,
        seed=seed,
        max_concurrency=max_concurrency,
        max_entity_jobs=max_entity_jobs,
        max_next_day_tasks=max_next_day_tasks,
    )


def _verified_manifest(daily: ModuleType) -> object:
    return daily.VerifiedRecoveryManifest(
        checkpoint_id="30000000-0000-4000-8000-000000000001",
        manifest_digest=_MANIFEST_DIGEST,
    )


def _completed(daily: ModuleType) -> object:
    return daily.EntityDayOutcome(
        status="completed",
        coverage=("registry",),
        remaining_work=(),
        open_questions=(),
        recovery_manifest=_verified_manifest(daily),
    )


class _RunIdFactory:
    def __init__(self) -> None:
        self._next = 0

    @property
    def calls(self) -> int:
        return self._next

    def __call__(self) -> str:
        self._next += 1
        return f"20000000-0000-4000-8000-{self._next:012d}"


class _RecordingExecutor:
    def __init__(
        self,
        outcome: object | Callable[[object], object],
    ) -> None:
        self._outcome = outcome
        self.jobs: list[object] = []

    def __call__(self, job: object) -> object:
        self.jobs.append(job)
        if callable(self._outcome):
            return self._outcome(job)
        return self._outcome


class _ConcurrencyProbe:
    def __init__(self, outcome: object) -> None:
        self._outcome = outcome
        self._lock = threading.Lock()
        self._active = 0
        self.max_active = 0
        self.duplicate_in_flight: list[str] = []
        self._active_entities: set[str] = set()
        self.calls: list[str] = []

    def __call__(self, job: object) -> object:
        entity_id = cast(str, getattr(job, "entity_id"))
        with self._lock:
            if entity_id in self._active_entities:
                self.duplicate_in_flight.append(entity_id)
            self._active_entities.add(entity_id)
            self._active += 1
            self.max_active = max(self.max_active, self._active)
            self.calls.append(entity_id)

        time.sleep(0.03)

        with self._lock:
            self._active -= 1
            self._active_entities.remove(entity_id)
        return self._outcome


def _job_field(job: object, name: str) -> object:
    return getattr(job, name)


def test_a_finite_day_invokes_exactly_one_job_per_entity() -> None:
    daily = _daily_module()
    entities = tuple(
        _entity(daily, entity_id)
        for entity_id in ("entity-charlie", "entity-alpha", "entity-bravo")
    )
    executor = _RecordingExecutor(_completed(daily))

    result = daily.run_daily(
        _request(daily, entities),
        execute=executor,
        new_run_id=_RunIdFactory(),
    )

    invoked = [cast(str, _job_field(job, "entity_id")) for job in executor.jobs]
    assert len(invoked) == len(entities)
    assert set(invoked) == {"entity-alpha", "entity-bravo", "entity-charlie"}
    assert len(invoked) == len(set(invoked))
    assert {_job_field(job, "sim_date") for job in executor.jobs} == {_DAY}
    assert len(result.entity_results) == len(entities)
    assert {item.entity_id for item in result.entity_results} == set(invoked)
    result_run_ids = [item.run_id for item in result.entity_results]
    assert len(result_run_ids) == len(set(result_run_ids))


def test_completed_result_projects_immutable_verified_manifest_evidence_for_audit() -> None:
    daily = _daily_module()
    manifest = _verified_manifest(daily)
    outcome = daily.EntityDayOutcome(
        status="completed",
        coverage=("registry",),
        remaining_work=(),
        open_questions=(),
        recovery_manifest=manifest,
    )

    result = daily.run_daily(
        _request(daily, (_entity(daily, "entity-alpha"),)),
        execute=_RecordingExecutor(outcome),
        new_run_id=_RunIdFactory(),
    )

    assert result.status == "completed"
    entity_result = result.entity_results[0]
    assert entity_result.status == "completed"
    assert entity_result.checkpoint_completed is True
    projected = entity_result.recovery_manifest
    assert projected == manifest
    assert projected.checkpoint_id == "30000000-0000-4000-8000-000000000001"
    assert projected.manifest_digest == _MANIFEST_DIGEST
    with pytest.raises((AttributeError, TypeError)):
        setattr(projected, "manifest_digest", "c" * 64)


@pytest.mark.parametrize(
    ("checkpoint_id", "manifest_digest"),
    [
        ("", _MANIFEST_DIGEST),
        ("   ", _MANIFEST_DIGEST),
        ("30000000-0000-4000-8000-000000000001", ""),
        ("30000000-0000-4000-8000-000000000001", "not-a-sha256"),
    ],
)
def test_verified_manifest_reference_rejects_missing_or_invalid_identity(
    checkpoint_id: str,
    manifest_digest: str,
) -> None:
    daily = _daily_module()

    with pytest.raises(daily.DailyRunValidationError):
        daily.VerifiedRecoveryManifest(
            checkpoint_id=checkpoint_id,
            manifest_digest=manifest_digest,
        )


def test_deterministic_mode_has_seeded_input_order_independent_replay_order() -> None:
    daily = _daily_module()

    def observed_order(entity_ids: Sequence[str]) -> tuple[str, ...]:
        executor = _RecordingExecutor(_completed(daily))
        request = _request(
            daily,
            tuple(_entity(daily, entity_id) for entity_id in entity_ids),
            mode="deterministic",
            seed=4_242,
            max_concurrency=4,
        )
        result = daily.run_daily(
            request,
            execute=executor,
            new_run_id=_RunIdFactory(),
        )
        invocation_order = tuple(cast(str, _job_field(job, "entity_id")) for job in executor.jobs)
        assert tuple(result.scheduled_entity_ids) == invocation_order
        return invocation_order

    first = observed_order(("entity-delta", "entity-alpha", "entity-charlie", "entity-bravo"))
    second = observed_order(("entity-bravo", "entity-charlie", "entity-alpha", "entity-delta"))

    assert first == second
    assert len(first) == 4


def test_deterministic_mode_is_single_threaded_even_with_a_larger_bound() -> None:
    daily = _daily_module()
    probe = _ConcurrencyProbe(_completed(daily))
    request = _request(
        daily,
        tuple(_entity(daily, f"entity-{index}") for index in range(4)),
        mode="deterministic",
        max_concurrency=4,
    )

    daily.run_daily(request, execute=probe, new_run_id=_RunIdFactory())

    assert probe.max_active == 1
    assert probe.duplicate_in_flight == []


def test_concurrent_mode_uses_but_never_exceeds_its_semaphore_bound() -> None:
    daily = _daily_module()
    probe = _ConcurrencyProbe(_completed(daily))
    request = _request(
        daily,
        tuple(_entity(daily, f"entity-{index}") for index in range(6)),
        mode="concurrent",
        max_concurrency=2,
    )

    result = daily.run_daily(request, execute=probe, new_run_id=_RunIdFactory())

    assert probe.max_active == 2
    assert probe.duplicate_in_flight == []
    assert len(probe.calls) == 6
    assert len(result.entity_results) == 6


@pytest.mark.parametrize(
    ("entities", "overrides"),
    [
        (("entity-a", "entity-a"), {}),
        (("",), {}),
        (("entity-a",), {"mode": "unbounded"}),
        (("entity-a",), {"max_concurrency": 0}),
        (("entity-a",), {"max_concurrency": None}),
        (("entity-a",), {"max_entity_jobs": 0}),
        (("entity-a",), {"max_entity_jobs": None}),
        (("entity-a",), {"max_next_day_tasks": 0}),
        (("entity-a",), {"max_next_day_tasks": None}),
    ],
)
def test_invalid_duplicate_or_unbounded_input_fails_before_any_port_call(
    entities: tuple[str, ...],
    overrides: Mapping[str, object],
) -> None:
    daily = _daily_module()
    executor = _RecordingExecutor(_completed(daily))
    run_ids = _RunIdFactory()

    with pytest.raises(daily.DailyRunValidationError):
        request = _request(
            daily,
            tuple(_entity(daily, entity_id) for entity_id in entities),
            **overrides,
        )
        daily.run_daily(request, execute=executor, new_run_id=run_ids)

    assert executor.jobs == []
    assert run_ids.calls == 0


def test_entity_count_above_the_declared_finite_bound_fails_before_execution() -> None:
    daily = _daily_module()
    executor = _RecordingExecutor(_completed(daily))
    run_ids = _RunIdFactory()
    entities = tuple(_entity(daily, f"entity-{index}") for index in range(3))

    with pytest.raises(daily.DailyRunValidationError):
        request = _request(daily, entities, max_entity_jobs=2)
        daily.run_daily(request, execute=executor, new_run_id=run_ids)

    assert executor.jobs == []
    assert run_ids.calls == 0


def test_retry_gets_an_exact_defensive_checkpoint_and_a_unique_predecessor_link() -> None:
    daily = _daily_module()
    document_ids = ["doc-version-1", "doc-version-2"]
    candidate_ids = ["candidate-1"]
    ambiguity_ids = ["decision-1"]
    source_checks = {"ofac": "unchanged", "companies-house": "changed"}
    retained_remaining_budget = _budget(
        daily,
        max_tokens_in=250,
        max_tokens_out=100,
        max_cost_usd="0.10",
        max_tool_calls=1,
        max_wall_seconds=5,
        max_fetches_per_source=1,
    )
    fresh_request_budget = _budget(
        daily,
        max_tokens_in=8_000,
        max_tokens_out=4_000,
        max_cost_usd="2.00",
        max_tool_calls=40,
        max_wall_seconds=300,
        max_fetches_per_source=20,
    )
    checkpoint = daily.RetainedCheckpoint(
        run_id="10000000-0000-4000-8000-000000000001",
        entity_id="entity-alpha",
        sim_date=_DAY,
        research_mode="synthetic",
        document_version_ids=document_ids,
        candidate_claim_ids=candidate_ids,
        ambiguity_decision_ids=ambiguity_ids,
        remaining_budget=retained_remaining_budget,
        source_check_results=source_checks,
    )
    observed: dict[str, object] = {}

    def inspect_and_attempt_mutation(job: object) -> object:
        supplied = _job_field(job, "retry_checkpoint")
        observed["run_id"] = _job_field(job, "run_id")
        observed["predecessor_run_id"] = _job_field(job, "predecessor_run_id")
        observed["effective_budget"] = _job_field(job, "budget")
        observed["document_version_ids"] = tuple(
            cast(Sequence[str], _job_field(supplied, "document_version_ids"))
        )
        observed["candidate_claim_ids"] = tuple(
            cast(Sequence[str], _job_field(supplied, "candidate_claim_ids"))
        )
        observed["ambiguity_decision_ids"] = tuple(
            cast(Sequence[str], _job_field(supplied, "ambiguity_decision_ids"))
        )
        observed["source_check_results"] = dict(
            cast(Mapping[str, str], _job_field(supplied, "source_check_results"))
        )
        supplied_checks = _job_field(supplied, "source_check_results")
        if isinstance(supplied_checks, MutableMapping):
            supplied_checks["ofac"] = "tampered"
        return _completed(daily)

    entity = _entity(
        daily,
        "entity-alpha",
        retry_checkpoint=checkpoint,
        budget=fresh_request_budget,
    )
    result = daily.run_daily(
        _request(daily, (entity,)),
        execute=inspect_and_attempt_mutation,
        new_run_id=_RunIdFactory(),
    )

    assert observed == {
        "run_id": "20000000-0000-4000-8000-000000000001",
        "predecessor_run_id": "10000000-0000-4000-8000-000000000001",
        "effective_budget": retained_remaining_budget,
        "document_version_ids": ("doc-version-1", "doc-version-2"),
        "candidate_claim_ids": ("candidate-1",),
        "ambiguity_decision_ids": ("decision-1",),
        "source_check_results": {
            "ofac": "unchanged",
            "companies-house": "changed",
        },
    }
    assert result.entity_results[0].run_id != checkpoint.run_id
    assert result.entity_results[0].predecessor_run_id == checkpoint.run_id
    assert observed["effective_budget"] != fresh_request_budget
    assert source_checks == {"ofac": "unchanged", "companies-house": "changed"}
    assert dict(checkpoint.source_check_results) == source_checks


def test_completed_status_without_verified_manifest_evidence_stays_incomplete() -> None:
    daily = _daily_module()
    status_only = daily.EntityDayOutcome(
        status="completed",
        coverage=("registry",),
        remaining_work=(),
        open_questions=(),
    )

    result = daily.run_daily(
        _request(daily, (_entity(daily, "entity-alpha"),)),
        execute=_RecordingExecutor(status_only),
        new_run_id=_RunIdFactory(),
    )

    assert result.status == "incomplete"
    entity_result = result.entity_results[0]
    assert entity_result.status == "incomplete"
    assert entity_result.reason == "recovery_manifest_required"
    assert entity_result.checkpoint_completed is False
    assert entity_result.recovery_manifest is None
    assert tuple(entity_result.actionable_options) == ("verify_and_publish_recovery_manifest",)
    assert tuple(result.next_day_tasks) == ()


def test_completed_status_with_pending_work_fails_closed_without_discarding_it() -> None:
    daily = _daily_module()
    remaining_work = ("check-beneficial-ownership",)
    open_questions = ("Has the control relationship ended?",)
    contradictory = daily.EntityDayOutcome(
        status="completed",
        coverage=("registry",),
        remaining_work=remaining_work,
        open_questions=open_questions,
        recovery_manifest=_verified_manifest(daily),
    )

    result = daily.run_daily(
        _request(
            daily,
            (_entity(daily, "entity-alpha"),),
            max_next_day_tasks=1,
        ),
        execute=_RecordingExecutor(contradictory),
        new_run_id=_RunIdFactory(),
    )

    assert result.status == "incomplete"
    entity_result = result.entity_results[0]
    assert entity_result.status == "incomplete"
    assert entity_result.reason == "completed_outcome_has_pending_work"
    assert entity_result.checkpoint_completed is False
    assert tuple(entity_result.actionable_options) == ("schedule_next_day",)
    assert len(result.next_day_tasks) == 1
    follow_up = result.next_day_tasks[0]
    assert follow_up.route == "planner"
    assert tuple(follow_up.remaining_work) == remaining_work
    assert tuple(follow_up.open_questions) == open_questions


def test_empty_budget_exhaustion_cannot_create_a_hollow_planner_task() -> None:
    daily = _daily_module()
    hollow_partial = daily.EntityDayOutcome(
        status="budget_exhausted",
        coverage=("registry",),
        remaining_work=(),
        open_questions=(),
    )

    result = daily.run_daily(
        _request(daily, (_entity(daily, "entity-alpha"),)),
        execute=_RecordingExecutor(hollow_partial),
        new_run_id=_RunIdFactory(),
    )

    assert result.status == "incomplete"
    entity_result = result.entity_results[0]
    assert entity_result.status == "incomplete"
    assert entity_result.reason == "budget_exhaustion_without_actionable_work"
    assert entity_result.checkpoint_completed is False
    assert tuple(entity_result.actionable_options) == ("record_remaining_work_or_open_question",)
    assert tuple(result.next_day_tasks) == ()


def test_budget_exhaustion_is_actionable_partial_coverage_for_tomorrows_planner() -> None:
    daily = _daily_module()
    remaining_work = ("check-beneficial-ownership", "check-current-directors")
    open_questions = ("Which filing supersedes the prior ownership statement?",)
    exhausted = daily.EntityDayOutcome(
        status="budget_exhausted",
        coverage=("registered-address",),
        remaining_work=remaining_work,
        open_questions=open_questions,
    )
    request = _request(
        daily,
        (_entity(daily, "entity-alpha"),),
        max_next_day_tasks=1,
    )

    result = daily.run_daily(
        request,
        execute=_RecordingExecutor(exhausted),
        new_run_id=_RunIdFactory(),
    )

    assert result.status == "partial_coverage"
    assert len(result.entity_results) == 1
    entity_result = result.entity_results[0]
    assert entity_result.status == "partial"
    assert entity_result.reason == "budget_exhausted"
    assert tuple(entity_result.coverage) == ("registered-address",)
    assert tuple(entity_result.open_questions) == open_questions
    assert tuple(entity_result.actionable_options) == ("schedule_next_day",)
    assert entity_result.checkpoint_completed is False
    assert not hasattr(entity_result, "human_review")

    assert len(result.next_day_tasks) == 1
    follow_up = result.next_day_tasks[0]
    assert follow_up.entity_id == "entity-alpha"
    assert follow_up.scheduled_for == _DAY + timedelta(days=1)
    assert follow_up.route == "planner"
    assert tuple(follow_up.remaining_work) == remaining_work
    assert tuple(follow_up.open_questions) == open_questions
    assert follow_up.budget == _budget(daily)
    assert not hasattr(follow_up, "human_review")
    assert not hasattr(result, "human_review_queue")


def test_scheduler_does_not_mutate_caller_owned_collections() -> None:
    daily = _daily_module()
    remaining_work = ["registry", "sanctions-list"]
    open_questions = ["Has the control relationship ended?"]
    entities = [
        _entity(
            daily,
            "entity-alpha",
            remaining_work=remaining_work,
            open_questions=open_questions,
        ),
        _entity(daily, "entity-bravo"),
    ]
    before_entities = deepcopy(entities)
    before_remaining_work = list(remaining_work)
    before_open_questions = list(open_questions)
    request = _request(daily, entities)

    daily.run_daily(
        request,
        execute=_RecordingExecutor(_completed(daily)),
        new_run_id=_RunIdFactory(),
    )

    assert entities == before_entities
    assert remaining_work == before_remaining_work
    assert open_questions == before_open_questions
