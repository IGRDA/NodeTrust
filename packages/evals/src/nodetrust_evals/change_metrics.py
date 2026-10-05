"""Deterministic daily-increment metrics defined by EVAL-002."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from fractions import Fraction
from typing import Protocol

from ._errors import EvaluationContractError

_CONFIG_HASH = re.compile(r"^[0-9a-f]{64}$")
_METRIC_NAME = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
_PROPOSAL_OPERATIONS = frozenset({"create", "maintain", "retire"})
_INCREMENT_OPERATIONS = frozenset({"create", "retire"})
_TIERS = frozenset({"T0", "T1", "T2", "T3"})
_QUADRANTS = frozenset({"①", "②", "③", "④"})
_UTC = timezone.utc


class _WorldClock(Protocol):
    def now(self) -> datetime:
        """Return the current evaluation boundary."""


class TemporalLeakageError(EvaluationContractError):
    """Raised when an evaluation observes information beyond its time boundary."""


def _require_non_blank(value: object, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise EvaluationContractError(f"{field} must be a non-blank string")


def _require_aware(value: object, field: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise EvaluationContractError(f"{field} must be a timezone-aware datetime")


def _utc(value: datetime) -> datetime:
    return value.astimezone(_UTC)


@dataclass(frozen=True, slots=True)
class ChangeProposal:
    """One adjudicated change proposal available to the evaluator."""

    fact_id: str
    operation: str
    cause: str
    accepted: bool
    belief_at: datetime
    evidence_published_at: datetime
    evidence_ref: str
    artifact_ref: str

    def __post_init__(self) -> None:
        _require_non_blank(self.fact_id, "fact_id")
        if self.operation not in _PROPOSAL_OPERATIONS:
            raise EvaluationContractError("operation must be one of create, maintain, or retire")
        _require_non_blank(self.cause, "cause")
        if type(self.accepted) is not bool:
            raise EvaluationContractError("accepted must be a boolean")
        _require_aware(self.belief_at, "belief_at")
        _require_aware(self.evidence_published_at, "evidence_published_at")
        _require_non_blank(self.evidence_ref, "evidence_ref")
        _require_non_blank(self.artifact_ref, "artifact_ref")


@dataclass(frozen=True, slots=True)
class KnowableChange:
    """One oracle change and the instant at which it became public."""

    fact_id: str
    operation: str
    publicly_evidenced_at: datetime
    already_held: bool
    evidence_ref: str
    artifact_ref: str

    def __post_init__(self) -> None:
        _require_non_blank(self.fact_id, "fact_id")
        if self.operation not in _INCREMENT_OPERATIONS:
            raise EvaluationContractError("operation must be create or retire")
        _require_aware(self.publicly_evidenced_at, "publicly_evidenced_at")
        if type(self.already_held) is not bool:
            raise EvaluationContractError("already_held must be a boolean")
        _require_non_blank(self.evidence_ref, "evidence_ref")
        _require_non_blank(self.artifact_ref, "artifact_ref")


@dataclass(frozen=True, slots=True)
class MetricIdentity:
    """The complete identity required to compare an evaluation metric."""

    metric_name: str
    dataset_version: str
    tier: str
    quadrant: str

    def __post_init__(self) -> None:
        if not isinstance(self.metric_name, str) or not _METRIC_NAME.fullmatch(self.metric_name):
            raise EvaluationContractError("metric_name must be a lower-snake-case identifier")
        _require_non_blank(self.dataset_version, "dataset_version")
        if self.tier not in _TIERS:
            raise EvaluationContractError("tier must be one of T0, T1, T2, or T3")
        if self.quadrant not in _QUADRANTS:
            raise EvaluationContractError("quadrant must be one of ①, ②, ③, or ④")


@dataclass(frozen=True, slots=True)
class DailyChangeMetric:
    """Immutable precision/recall record for one simulated day."""

    day: date
    identity: MetricIdentity
    config_hash: str
    proposed_count: int
    correct_count: int
    knowable_count: int
    precision: Fraction | None
    recall: Fraction | None
    precision_unavailable_reason: str | None
    recall_unavailable_reason: str | None
    increments_by_cause: tuple[tuple[str, int], ...]
    evidence_refs: tuple[str, ...]
    artifact_refs: tuple[str, ...]


type _IncrementKey = tuple[str, str]


def _validate_metric_request(
    *,
    days: Sequence[date],
    world_clock: _WorldClock,
    as_of: datetime,
    identity: MetricIdentity,
    config_hash: str,
) -> tuple[tuple[date, ...], datetime]:
    if not isinstance(identity, MetricIdentity):
        raise EvaluationContractError("identity must be a MetricIdentity")
    if identity.metric_name != "daily_increment_precision_recall":
        raise EvaluationContractError(
            "daily change metrics require the daily_increment_precision_recall identity"
        )
    if identity.tier not in {"T1", "T3"} or identity.quadrant != "①":
        raise EvaluationContractError(
            "daily increment precision/recall requires tier T1 or T3 and quadrant ①"
        )
    if not isinstance(config_hash, str) or not _CONFIG_HASH.fullmatch(config_hash):
        raise EvaluationContractError(
            "config_hash must be exactly 64 lowercase hexadecimal characters"
        )
    _require_aware(as_of, "as_of")
    now_method = getattr(world_clock, "now", None)
    if not callable(now_method):
        raise EvaluationContractError("world_clock must provide now()")
    clock_now = now_method()
    _require_aware(clock_now, "world_clock.now()")
    if _utc(as_of) > _utc(clock_now):
        raise TemporalLeakageError("as_of cannot be later than the WorldClock boundary")

    if not days:
        raise EvaluationContractError("days must contain at least one evaluation day")
    if any(type(day) is not date for day in days):
        raise EvaluationContractError("days must contain date values")
    if len(set(days)) != len(days):
        raise EvaluationContractError("days must not contain duplicates")
    ordered_days = tuple(sorted(days))
    if ordered_days[-1] > _utc(as_of).date():
        raise TemporalLeakageError("evaluation day cannot be later than as_of")
    return ordered_days, _utc(as_of)


def _validated_proposals(
    proposals: Sequence[ChangeProposal],
    *,
    as_of: datetime,
) -> tuple[ChangeProposal, ...]:
    unique: set[ChangeProposal] = set()
    by_increment: dict[tuple[date, _IncrementKey], ChangeProposal] = {}
    for proposal in proposals:
        if not isinstance(proposal, ChangeProposal):
            raise EvaluationContractError("proposals must contain ChangeProposal values")
        belief_at = _utc(proposal.belief_at)
        published_at = _utc(proposal.evidence_published_at)
        if published_at > belief_at:
            raise TemporalLeakageError(
                f"proposal {proposal.fact_id} uses evidence published after belief_at"
            )
        if belief_at > as_of:
            raise TemporalLeakageError(f"proposal {proposal.fact_id} has belief_at after as_of")
        if proposal in unique:
            continue
        unique.add(proposal)
        if not proposal.accepted or proposal.operation not in _INCREMENT_OPERATIONS:
            continue
        key = (belief_at.date(), (proposal.fact_id, proposal.operation))
        previous = by_increment.get(key)
        if previous is not None and previous != proposal:
            raise EvaluationContractError(
                "conflicting accepted proposals share a daily fact/operation identity"
            )
        by_increment[key] = proposal
    return tuple(
        sorted(
            unique,
            key=lambda item: (
                _utc(item.belief_at),
                item.fact_id,
                item.operation,
                item.cause,
                item.evidence_ref,
                item.artifact_ref,
                item.accepted,
            ),
        )
    )


def _validated_knowable_changes(
    knowable_changes: Sequence[KnowableChange],
) -> tuple[KnowableChange, ...]:
    unique = set[KnowableChange]()
    held_by_key: dict[_IncrementKey, bool] = {}
    for change in knowable_changes:
        if not isinstance(change, KnowableChange):
            raise EvaluationContractError("knowable_changes must contain KnowableChange values")
        key = (change.fact_id, change.operation)
        previous_held = held_by_key.get(key)
        if previous_held is not None and previous_held != change.already_held:
            raise EvaluationContractError("conflicting oracle changes disagree about already_held")
        held_by_key[key] = change.already_held
        unique.add(change)
    return tuple(
        sorted(
            unique,
            key=lambda item: (
                _utc(item.publicly_evidenced_at),
                item.fact_id,
                item.operation,
                item.evidence_ref,
                item.artifact_ref,
            ),
        )
    )


def _day_cutoff(day: date, as_of: datetime) -> datetime:
    end_of_day = datetime.combine(day, time.max, tzinfo=_UTC)
    return min(end_of_day, as_of)


def compute_daily_change_metrics(
    *,
    proposals: Sequence[ChangeProposal],
    knowable_changes: Sequence[KnowableChange],
    days: Sequence[date],
    world_clock: _WorldClock,
    as_of: datetime,
    identity: MetricIdentity,
    config_hash: str,
) -> tuple[DailyChangeMetric, ...]:
    """Compute EVAL-002's operation-sensitive daily set metrics.

    Recall is measured against the knowable unresolved backlog. A correctly proposed
    increment leaves that backlog after its proposal day; a missed increment remains until
    a later accepted proposal identifies the same fact and operation.
    """

    ordered_days, normalized_as_of = _validate_metric_request(
        days=days,
        world_clock=world_clock,
        as_of=as_of,
        identity=identity,
        config_hash=config_hash,
    )
    ordered_proposals = _validated_proposals(proposals, as_of=normalized_as_of)
    ordered_oracle = _validated_knowable_changes(knowable_changes)

    proposals_by_day: dict[date, list[ChangeProposal]] = {day: [] for day in ordered_days}
    for proposal in ordered_proposals:
        proposal_day = _utc(proposal.belief_at).date()
        if (
            proposal.accepted
            and proposal.operation in _INCREMENT_OPERATIONS
            and proposal_day in proposals_by_day
        ):
            proposals_by_day[proposal_day].append(proposal)

    resolved: set[_IncrementKey] = set()
    records: list[DailyChangeMetric] = []
    for day in ordered_days:
        daily_proposals = proposals_by_day[day]
        proposed_keys = {(proposal.fact_id, proposal.operation) for proposal in daily_proposals}
        cutoff = _day_cutoff(day, normalized_as_of)
        knowable_keys = {
            (change.fact_id, change.operation)
            for change in ordered_oracle
            if not change.already_held
            and _utc(change.publicly_evidenced_at) <= cutoff
            and (change.fact_id, change.operation) not in resolved
        }
        correct_keys = proposed_keys & knowable_keys
        proposed_count = len(proposed_keys)
        correct_count = len(correct_keys)
        knowable_count = len(knowable_keys)
        causes = Counter(f"{proposal.operation}:{proposal.cause}" for proposal in daily_proposals)

        records.append(
            DailyChangeMetric(
                day=day,
                identity=identity,
                config_hash=config_hash,
                proposed_count=proposed_count,
                correct_count=correct_count,
                knowable_count=knowable_count,
                precision=(Fraction(correct_count, proposed_count) if proposed_count else None),
                recall=(Fraction(correct_count, knowable_count) if knowable_count else None),
                precision_unavailable_reason=(None if proposed_count else "no_accepted_increments"),
                recall_unavailable_reason=(None if knowable_count else "no_knowable_increments"),
                increments_by_cause=tuple(sorted(causes.items())),
                evidence_refs=tuple(
                    sorted({proposal.evidence_ref for proposal in daily_proposals})
                ),
                artifact_refs=tuple(
                    sorted({proposal.artifact_ref for proposal in daily_proposals})
                ),
            )
        )
        resolved.update(correct_keys)

    return tuple(records)
