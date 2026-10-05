"""Deterministic planning of bounded, due watch-target checks."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

_MAX_PLAN_LIMIT = 10_000


@dataclass(frozen=True, slots=True)
class _DueTarget:
    priority_rank: int
    due_at: datetime
    watch_target_id: str
    predicate_scope: tuple[str, ...]
    subject_id: str
    subject_kind: str
    serialized_due_at: str


def plan_due_checks(
    targets: Sequence[Mapping[str, object]],
    *,
    as_of: datetime,
    limit: int,
) -> Sequence[Mapping[str, object]]:
    """Turn due targets into specific questions, highest priority first."""

    bounded_limit = _limit(limit)
    planning_instant = _aware_utc(as_of, field="as_of")
    due_targets: list[_DueTarget] = []
    for target in targets:
        candidate = _due_target(target)
        if candidate is not None and candidate.due_at <= planning_instant:
            due_targets.append(candidate)

    due_targets.sort(
        key=lambda candidate: (
            -candidate.priority_rank,
            candidate.due_at,
            candidate.watch_target_id,
        )
    )
    return tuple(_planned_check(candidate) for candidate in due_targets[:bounded_limit])


def _limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("limit must be an integer")
    if value < 1 or value > _MAX_PLAN_LIMIT:
        raise ValueError(f"limit must be between 1 and {_MAX_PLAN_LIMIT}")
    return value


def _due_target(target: Mapping[str, object]) -> _DueTarget | None:
    if not isinstance(target, Mapping):
        raise TypeError("each watch target must be a mapping")
    serialized_due_at = target.get("next_check_at")
    if serialized_due_at is None:
        return None
    if not isinstance(serialized_due_at, str):
        raise TypeError("next_check_at must be an RFC 3339 string or None")
    due_at = _parse_timestamp(serialized_due_at, field="next_check_at")

    watch_target_id = target.get("watch_target_id")
    if not isinstance(watch_target_id, str) or not watch_target_id:
        raise ValueError("watch_target_id must be a nonempty string")

    predicate_scope_value = target.get("predicate_scope")
    if not isinstance(predicate_scope_value, (list, tuple)):
        raise TypeError("predicate_scope must be a sequence")
    if not predicate_scope_value or not all(
        isinstance(predicate, str) and predicate for predicate in predicate_scope_value
    ):
        raise ValueError("predicate_scope must contain nonempty predicate names")
    predicate_scope = tuple(predicate_scope_value)

    priority = target.get("priority")
    if not isinstance(priority, Mapping):
        raise TypeError("priority must be a mapping")
    rank = priority.get("rank")
    if isinstance(rank, bool) or not isinstance(rank, int) or rank < 0:
        raise ValueError("priority.rank must be a nonnegative integer")

    target_identity = target.get("target")
    if not isinstance(target_identity, Mapping):
        raise TypeError("target must be a mapping")
    kind = target_identity.get("kind")
    if not isinstance(kind, str) or not kind:
        raise ValueError("target.kind must be a nonempty string")
    identity_field = "portfolio_id" if kind == "portfolio" else "party_id"
    subject_id = target_identity.get(identity_field)
    if not isinstance(subject_id, str) or not subject_id:
        raise ValueError(f"target.{identity_field} must be a nonempty string")

    return _DueTarget(
        priority_rank=rank,
        due_at=due_at,
        watch_target_id=watch_target_id,
        predicate_scope=predicate_scope,
        subject_id=subject_id,
        subject_kind=kind,
        serialized_due_at=serialized_due_at,
    )


def _planned_check(target: _DueTarget) -> Mapping[str, object]:
    predicates = ", ".join(target.predicate_scope)
    question = (
        f"Verify {predicates} for {target.subject_kind} {target.subject_id}; "
        f"the scheduled check was due at {target.serialized_due_at}."
    )
    return {
        "watch_target_id": target.watch_target_id,
        "predicate_scope": list(target.predicate_scope),
        "question": question,
        "next_check_at": target.serialized_due_at,
    }


def _parse_timestamp(value: str, *, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{field} must be an RFC 3339 timestamp") from error
    return _aware_utc(parsed, field=field)


def _aware_utc(value: datetime, *, field: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value.astimezone(UTC)
