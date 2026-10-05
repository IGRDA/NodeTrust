"""Finite, bounded scheduling for one entity-day workflow per entity.

The scheduler deliberately knows nothing about role implementations.  It creates immutable
entity-day jobs, applies the concurrency policy, and turns typed executor outcomes into the
small set of orchestration results understood by the next day's Planner.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from types import MappingProxyType
from typing import Literal, TypeAlias

SchedulerMode: TypeAlias = Literal["concurrent", "deterministic"]
OutcomeStatus: TypeAlias = Literal["completed", "budget_exhausted", "incomplete", "failed"]
EntityResultStatus: TypeAlias = Literal["completed", "partial", "incomplete"]
DailyResultStatus: TypeAlias = Literal["completed", "partial_coverage", "incomplete"]


class DailyRunValidationError(ValueError):
    """Raised when a daily run cannot be executed as a finite, deterministic batch."""


@dataclass(frozen=True, slots=True)
class VerifiedRecoveryManifest:
    """Evidence that a completed run's recovery manifest was verified and published."""

    checkpoint_id: str
    manifest_digest: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "checkpoint_id",
            _non_empty(self.checkpoint_id, name="checkpoint_id"),
        )
        manifest_digest = _non_empty(self.manifest_digest, name="manifest_digest")
        if len(manifest_digest) != 64 or any(
            character not in "0123456789abcdef" for character in manifest_digest
        ):
            raise DailyRunValidationError("manifest_digest must be a lowercase SHA-256 digest")


def _positive_int(value: object, *, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DailyRunValidationError(f"{name} must be a positive integer")
    return value


def _non_negative_int(value: object, *, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DailyRunValidationError(f"{name} must be a non-negative integer")
    return value


def _non_empty(value: object, *, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DailyRunValidationError(f"{name} must be a non-empty string")
    return value


def _string_tuple(value: object, *, name: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise DailyRunValidationError(f"{name} must be a sequence of non-empty strings")
    items = tuple(value)
    if any(not isinstance(item, str) or not item.strip() for item in items):
        raise DailyRunValidationError(f"{name} must contain only non-empty strings")
    return items


def _mapping_snapshot(value: object, *, name: str) -> Mapping[str, str]:
    if not isinstance(value, Mapping):
        raise DailyRunValidationError(f"{name} must be a string mapping")
    copied: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(item, str):
            raise DailyRunValidationError(f"{name} must be a string mapping")
        copied[key] = item
    return MappingProxyType(copied)


@dataclass(frozen=True, slots=True)
class EntityDayBudget:
    """Hard resource bounds for one entity's finite day."""

    max_tokens_in: int
    max_tokens_out: int
    max_cost_usd: Decimal | str
    max_tool_calls: int
    max_wall_seconds: int
    max_fetches_per_source: int

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "max_tokens_in",
            _positive_int(self.max_tokens_in, name="max_tokens_in"),
        )
        object.__setattr__(
            self,
            "max_tokens_out",
            _positive_int(self.max_tokens_out, name="max_tokens_out"),
        )
        object.__setattr__(
            self,
            "max_tool_calls",
            _positive_int(self.max_tool_calls, name="max_tool_calls"),
        )
        object.__setattr__(
            self,
            "max_wall_seconds",
            _positive_int(self.max_wall_seconds, name="max_wall_seconds"),
        )
        object.__setattr__(
            self,
            "max_fetches_per_source",
            _positive_int(self.max_fetches_per_source, name="max_fetches_per_source"),
        )
        try:
            cost = Decimal(self.max_cost_usd)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise DailyRunValidationError("max_cost_usd must be a positive decimal") from exc
        if not cost.is_finite() or cost <= 0:
            raise DailyRunValidationError("max_cost_usd must be a positive decimal")
        object.__setattr__(self, "max_cost_usd", cost)


@dataclass(frozen=True, slots=True)
class RetainedCheckpoint:
    """Small, immutable retry state containing references rather than payloads."""

    run_id: str
    entity_id: str
    sim_date: date
    research_mode: str
    document_version_ids: Sequence[str]
    candidate_claim_ids: Sequence[str]
    ambiguity_decision_ids: Sequence[str]
    remaining_budget: EntityDayBudget
    source_check_results: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "run_id", _non_empty(self.run_id, name="run_id"))
        object.__setattr__(self, "entity_id", _non_empty(self.entity_id, name="entity_id"))
        if not isinstance(self.sim_date, date) or isinstance(self.sim_date, datetime):
            raise DailyRunValidationError("sim_date must be a date")
        object.__setattr__(
            self,
            "research_mode",
            _non_empty(self.research_mode, name="research_mode"),
        )
        object.__setattr__(
            self,
            "document_version_ids",
            _string_tuple(self.document_version_ids, name="document_version_ids"),
        )
        object.__setattr__(
            self,
            "candidate_claim_ids",
            _string_tuple(self.candidate_claim_ids, name="candidate_claim_ids"),
        )
        object.__setattr__(
            self,
            "ambiguity_decision_ids",
            _string_tuple(self.ambiguity_decision_ids, name="ambiguity_decision_ids"),
        )
        if not isinstance(self.remaining_budget, EntityDayBudget):
            raise DailyRunValidationError("remaining_budget must be an EntityDayBudget")
        object.__setattr__(
            self,
            "source_check_results",
            _mapping_snapshot(self.source_check_results, name="source_check_results"),
        )


@dataclass(frozen=True, slots=True)
class EntityDayRequest:
    """Caller-owned input for one entity, defensively snapshotted at construction."""

    entity_id: str
    priority: int
    budget: EntityDayBudget
    remaining_work: Sequence[str] = ()
    open_questions: Sequence[str] = ()
    retry_checkpoint: RetainedCheckpoint | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "entity_id", _non_empty(self.entity_id, name="entity_id"))
        object.__setattr__(self, "priority", _non_negative_int(self.priority, name="priority"))
        if not isinstance(self.budget, EntityDayBudget):
            raise DailyRunValidationError("budget must be an EntityDayBudget")
        object.__setattr__(
            self,
            "remaining_work",
            _string_tuple(self.remaining_work, name="remaining_work"),
        )
        object.__setattr__(
            self,
            "open_questions",
            _string_tuple(self.open_questions, name="open_questions"),
        )
        if self.retry_checkpoint is not None and not isinstance(
            self.retry_checkpoint, RetainedCheckpoint
        ):
            raise DailyRunValidationError("retry_checkpoint must be a RetainedCheckpoint")


@dataclass(frozen=True, slots=True)
class DailyRunRequest:
    """Validated finite-day batch and its explicit concurrency bounds."""

    sim_date: date
    research_mode: str
    config_hash: str
    entities: Sequence[EntityDayRequest]
    mode: SchedulerMode
    seed: int
    max_concurrency: int
    max_entity_jobs: int
    max_next_day_tasks: int

    def __post_init__(self) -> None:
        if not isinstance(self.sim_date, date) or isinstance(self.sim_date, datetime):
            raise DailyRunValidationError("sim_date must be a date")
        object.__setattr__(
            self,
            "research_mode",
            _non_empty(self.research_mode, name="research_mode"),
        )
        config_hash = _non_empty(self.config_hash, name="config_hash")
        if len(config_hash) != 64 or any(
            character not in "0123456789abcdef" for character in config_hash
        ):
            raise DailyRunValidationError("config_hash must be a lowercase SHA-256 digest")
        if isinstance(self.entities, (str, bytes)) or not isinstance(self.entities, Sequence):
            raise DailyRunValidationError("entities must be a finite sequence")
        entities = tuple(self.entities)
        if not entities or any(not isinstance(entity, EntityDayRequest) for entity in entities):
            raise DailyRunValidationError("entities must contain EntityDayRequest values")
        object.__setattr__(self, "entities", entities)
        if self.mode not in ("concurrent", "deterministic"):
            raise DailyRunValidationError("mode must be 'concurrent' or 'deterministic'")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise DailyRunValidationError("seed must be an integer")
        object.__setattr__(
            self,
            "max_concurrency",
            _positive_int(self.max_concurrency, name="max_concurrency"),
        )
        object.__setattr__(
            self,
            "max_entity_jobs",
            _positive_int(self.max_entity_jobs, name="max_entity_jobs"),
        )
        object.__setattr__(
            self,
            "max_next_day_tasks",
            _positive_int(self.max_next_day_tasks, name="max_next_day_tasks"),
        )


@dataclass(frozen=True, slots=True)
class EntityDayOutcome:
    """Typed, bounded outcome returned by an entity-day executor."""

    status: OutcomeStatus
    coverage: Sequence[str]
    remaining_work: Sequence[str]
    open_questions: Sequence[str]
    recovery_manifest: VerifiedRecoveryManifest | None = None

    def __post_init__(self) -> None:
        if self.status not in ("completed", "budget_exhausted", "incomplete", "failed"):
            raise DailyRunValidationError("unsupported entity-day outcome status")
        object.__setattr__(self, "coverage", _string_tuple(self.coverage, name="coverage"))
        object.__setattr__(
            self,
            "remaining_work",
            _string_tuple(self.remaining_work, name="remaining_work"),
        )
        object.__setattr__(
            self,
            "open_questions",
            _string_tuple(self.open_questions, name="open_questions"),
        )
        if self.recovery_manifest is not None and not isinstance(
            self.recovery_manifest, VerifiedRecoveryManifest
        ):
            raise DailyRunValidationError(
                "recovery_manifest must be verified recovery-manifest evidence"
            )


@dataclass(frozen=True, slots=True)
class EntityDayJob:
    """Immutable run envelope passed to the executor port."""

    run_id: str
    predecessor_run_id: str | None
    entity_id: str
    sim_date: date
    research_mode: str
    config_hash: str
    budget: EntityDayBudget
    remaining_work: tuple[str, ...]
    open_questions: tuple[str, ...]
    retry_checkpoint: RetainedCheckpoint | None


@dataclass(frozen=True, slots=True)
class NextDayTask:
    """Bounded actionable work routed back to tomorrow's Planner."""

    entity_id: str
    scheduled_for: date
    route: Literal["planner"]
    remaining_work: tuple[str, ...]
    open_questions: tuple[str, ...]
    budget: EntityDayBudget


@dataclass(frozen=True, slots=True)
class EntityDayResult:
    """Stable result projection for a single scheduled entity."""

    entity_id: str
    run_id: str
    predecessor_run_id: str | None
    status: EntityResultStatus
    reason: str | None
    coverage: tuple[str, ...]
    open_questions: tuple[str, ...]
    actionable_options: tuple[str, ...]
    checkpoint_completed: bool
    recovery_manifest: VerifiedRecoveryManifest | None


@dataclass(frozen=True, slots=True)
class DailyRunResult:
    """Deterministically ordered aggregate result for one finite day."""

    status: DailyResultStatus
    scheduled_entity_ids: tuple[str, ...]
    entity_results: tuple[EntityDayResult, ...]
    next_day_tasks: tuple[NextDayTask, ...]


def _validate_batch(request: DailyRunRequest) -> None:
    """Validate cross-object constraints before either injected port is called."""

    if len(request.entities) > request.max_entity_jobs:
        raise DailyRunValidationError("entity count exceeds max_entity_jobs")
    entity_ids = tuple(entity.entity_id for entity in request.entities)
    if len(entity_ids) != len(set(entity_ids)):
        raise DailyRunValidationError("each entity may appear at most once per day")

    predecessor_ids: set[str] = set()
    for entity in request.entities:
        checkpoint = entity.retry_checkpoint
        if checkpoint is None:
            continue
        if checkpoint.entity_id != entity.entity_id:
            raise DailyRunValidationError("retry checkpoint entity does not match its request")
        if checkpoint.sim_date != request.sim_date:
            raise DailyRunValidationError("retry checkpoint date does not match the run")
        if checkpoint.research_mode != request.research_mode:
            raise DailyRunValidationError("retry checkpoint research mode does not match the run")
        if checkpoint.run_id in predecessor_ids:
            raise DailyRunValidationError("retry predecessor run IDs must be unique")
        predecessor_ids.add(checkpoint.run_id)


def _schedule_key(entity: EntityDayRequest, seed: int) -> tuple[int, bytes, str]:
    digest = sha256(f"{seed}\0{entity.entity_id}".encode()).digest()
    return (-entity.priority, digest, entity.entity_id)


def _checkpoint_snapshot(checkpoint: RetainedCheckpoint | None) -> RetainedCheckpoint | None:
    if checkpoint is None:
        return None
    return RetainedCheckpoint(
        run_id=checkpoint.run_id,
        entity_id=checkpoint.entity_id,
        sim_date=checkpoint.sim_date,
        research_mode=checkpoint.research_mode,
        document_version_ids=checkpoint.document_version_ids,
        candidate_claim_ids=checkpoint.candidate_claim_ids,
        ambiguity_decision_ids=checkpoint.ambiguity_decision_ids,
        remaining_budget=checkpoint.remaining_budget,
        source_check_results=checkpoint.source_check_results,
    )


def _make_jobs(
    request: DailyRunRequest,
    scheduled: Sequence[EntityDayRequest],
    new_run_id: Callable[[], str],
) -> tuple[EntityDayJob, ...]:
    jobs: list[EntityDayJob] = []
    run_ids: set[str] = set()
    predecessor_ids = {
        entity.retry_checkpoint.run_id
        for entity in scheduled
        if entity.retry_checkpoint is not None
    }
    for entity in scheduled:
        run_id = _non_empty(new_run_id(), name="new run ID")
        if run_id in run_ids or run_id in predecessor_ids:
            raise DailyRunValidationError("new run IDs must be unique and differ from predecessors")
        run_ids.add(run_id)
        checkpoint = _checkpoint_snapshot(entity.retry_checkpoint)
        effective_budget = entity.budget if checkpoint is None else checkpoint.remaining_budget
        jobs.append(
            EntityDayJob(
                run_id=run_id,
                predecessor_run_id=None if checkpoint is None else checkpoint.run_id,
                entity_id=entity.entity_id,
                sim_date=request.sim_date,
                research_mode=request.research_mode,
                config_hash=request.config_hash,
                budget=effective_budget,
                remaining_work=tuple(entity.remaining_work),
                open_questions=tuple(entity.open_questions),
                retry_checkpoint=checkpoint,
            )
        )
    return tuple(jobs)


def _execute_jobs(
    request: DailyRunRequest,
    jobs: tuple[EntityDayJob, ...],
    execute: Callable[[EntityDayJob], EntityDayOutcome],
) -> tuple[EntityDayOutcome, ...]:
    if request.mode == "deterministic":
        outcomes = tuple(execute(job) for job in jobs)
    else:
        with ThreadPoolExecutor(max_workers=request.max_concurrency) as pool:
            outcomes = tuple(pool.map(execute, jobs))
    if any(not isinstance(outcome, EntityDayOutcome) for outcome in outcomes):
        raise DailyRunValidationError("execute must return an EntityDayOutcome for every job")
    return outcomes


def _project_results(
    request: DailyRunRequest,
    scheduled: Sequence[EntityDayRequest],
    jobs: Sequence[EntityDayJob],
    outcomes: Sequence[EntityDayOutcome],
) -> tuple[tuple[EntityDayResult, ...], tuple[NextDayTask, ...]]:
    results: list[EntityDayResult] = []
    next_day_tasks: list[NextDayTask] = []

    for entity, job, outcome in zip(scheduled, jobs, outcomes, strict=True):
        if outcome.status == "completed":
            if outcome.remaining_work or outcome.open_questions:
                can_schedule = len(next_day_tasks) < request.max_next_day_tasks
                options = ("schedule_next_day",) if can_schedule else ("retain_open_work",)
                results.append(
                    EntityDayResult(
                        entity_id=job.entity_id,
                        run_id=job.run_id,
                        predecessor_run_id=job.predecessor_run_id,
                        status="incomplete",
                        reason="completed_outcome_has_pending_work",
                        coverage=tuple(outcome.coverage),
                        open_questions=tuple(outcome.open_questions),
                        actionable_options=options,
                        checkpoint_completed=False,
                        recovery_manifest=outcome.recovery_manifest,
                    )
                )
                if can_schedule:
                    next_day_tasks.append(
                        NextDayTask(
                            entity_id=job.entity_id,
                            scheduled_for=request.sim_date + timedelta(days=1),
                            route="planner",
                            remaining_work=tuple(outcome.remaining_work),
                            open_questions=tuple(outcome.open_questions),
                            budget=job.budget,
                        )
                    )
                continue

            if outcome.recovery_manifest is None:
                results.append(
                    EntityDayResult(
                        entity_id=job.entity_id,
                        run_id=job.run_id,
                        predecessor_run_id=job.predecessor_run_id,
                        status="incomplete",
                        reason="recovery_manifest_required",
                        coverage=tuple(outcome.coverage),
                        open_questions=(),
                        actionable_options=("verify_and_publish_recovery_manifest",),
                        checkpoint_completed=False,
                        recovery_manifest=None,
                    )
                )
                continue

            results.append(
                EntityDayResult(
                    entity_id=job.entity_id,
                    run_id=job.run_id,
                    predecessor_run_id=job.predecessor_run_id,
                    status="completed",
                    reason=None,
                    coverage=tuple(outcome.coverage),
                    open_questions=tuple(outcome.open_questions),
                    actionable_options=(),
                    checkpoint_completed=True,
                    recovery_manifest=outcome.recovery_manifest,
                )
            )
            continue

        has_actionable_work = bool(outcome.remaining_work or outcome.open_questions)
        if outcome.status == "budget_exhausted" and not has_actionable_work:
            results.append(
                EntityDayResult(
                    entity_id=job.entity_id,
                    run_id=job.run_id,
                    predecessor_run_id=job.predecessor_run_id,
                    status="incomplete",
                    reason="budget_exhaustion_without_actionable_work",
                    coverage=tuple(outcome.coverage),
                    open_questions=(),
                    actionable_options=("record_remaining_work_or_open_question",),
                    checkpoint_completed=False,
                    recovery_manifest=None,
                )
            )
            continue

        can_schedule = len(next_day_tasks) < request.max_next_day_tasks
        actionable_options = ("schedule_next_day",) if can_schedule else ("retain_open_work",)
        results.append(
            EntityDayResult(
                entity_id=job.entity_id,
                run_id=job.run_id,
                predecessor_run_id=job.predecessor_run_id,
                status="partial",
                reason=outcome.status,
                coverage=tuple(outcome.coverage),
                open_questions=tuple(outcome.open_questions),
                actionable_options=actionable_options,
                checkpoint_completed=False,
                recovery_manifest=outcome.recovery_manifest,
            )
        )
        if can_schedule:
            next_day_tasks.append(
                NextDayTask(
                    entity_id=job.entity_id,
                    scheduled_for=request.sim_date + timedelta(days=1),
                    route="planner",
                    remaining_work=tuple(outcome.remaining_work),
                    open_questions=tuple(outcome.open_questions),
                    budget=job.budget,
                )
            )

    return tuple(results), tuple(next_day_tasks)


def run_daily(
    request: DailyRunRequest,
    *,
    execute: Callable[[EntityDayJob], EntityDayOutcome],
    new_run_id: Callable[[], str],
) -> DailyRunResult:
    """Run one finite day, validating all caller input before touching either port."""

    if not isinstance(request, DailyRunRequest):
        raise DailyRunValidationError("request must be a DailyRunRequest")
    if not callable(execute) or not callable(new_run_id):
        raise DailyRunValidationError("execute and new_run_id must be callable")
    _validate_batch(request)

    scheduled = tuple(sorted(request.entities, key=lambda item: _schedule_key(item, request.seed)))
    jobs = _make_jobs(request, scheduled, new_run_id)
    outcomes = _execute_jobs(request, jobs, execute)
    entity_results, next_day_tasks = _project_results(request, scheduled, jobs, outcomes)
    if all(result.status == "completed" for result in entity_results):
        status: DailyResultStatus = "completed"
    elif any(result.status == "incomplete" for result in entity_results):
        status = "incomplete"
    else:
        status = "partial_coverage"
    return DailyRunResult(
        status=status,
        scheduled_entity_ids=tuple(entity.entity_id for entity in scheduled),
        entity_results=entity_results,
        next_day_tasks=next_day_tasks,
    )


__all__ = (
    "DailyRunRequest",
    "DailyRunResult",
    "DailyRunValidationError",
    "EntityDayBudget",
    "EntityDayJob",
    "EntityDayOutcome",
    "EntityDayRequest",
    "EntityDayResult",
    "NextDayTask",
    "RetainedCheckpoint",
    "VerifiedRecoveryManifest",
    "run_daily",
)
