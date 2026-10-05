"""In-memory operational registry for watch targets and retained portfolio rows."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from datetime import UTC, datetime


class WatchTargetRegistry:
    """Retain target/portfolio scheduling state without deciding facts or identities."""

    def __init__(self) -> None:
        self._targets: dict[str, dict[str, object]] = {}
        self._portfolios: dict[str, tuple[Mapping[str, object], ...]] = {}

    def register(self, target: Mapping[str, object]) -> Mapping[str, object]:
        """Store a closed operational target, retaining its explicit schedule."""

        copied = deepcopy(dict(target))
        watch_target_id = _nonblank(copied.get("watch_target_id"), field="watch_target_id")
        _target_kind(copied)
        _positive_int(copied.get("cadence_days"), field="cadence_days")
        _priority_rank(copied)
        _timestamp(copied.get("next_check_at"), field="next_check_at")
        self._targets[watch_target_id] = copied
        return deepcopy(copied)

    def list(self) -> tuple[Mapping[str, object], ...]:
        """List targets in registration order; a target is never silently dropped."""

        return tuple(deepcopy(target) for target in self._targets.values())

    def update(
        self,
        watch_target_id: str,
        *,
        cadence_days: int | None = None,
        priority_rank: int | None = None,
    ) -> Mapping[str, object]:
        """Adjust cadence or rank while preserving target identity and next check."""

        target = self._targets.get(watch_target_id)
        if target is None:
            raise KeyError(watch_target_id)
        if cadence_days is not None:
            target["cadence_days"] = _positive_int(cadence_days, field="cadence_days")
        if priority_rank is not None:
            priority = target.get("priority")
            if not isinstance(priority, Mapping):
                raise ValueError("priority must be an object")
            updated_priority = dict(priority)
            updated_priority["rank"] = _nonnegative_int(priority_rank, field="priority_rank")
            target["priority"] = updated_priority
        return deepcopy(target)

    def register_portfolio(
        self, portfolio_id: str, rows: Sequence[Mapping[str, object]]
    ) -> Mapping[str, object]:
        """Store every submitted portfolio row, including ambiguous and unresolved rows."""

        normalized_id = _nonblank(portfolio_id, field="portfolio_id")
        stored_rows = tuple(deepcopy(dict(row)) for row in rows)
        if len({str(row.get("row_id")) for row in stored_rows}) != len(stored_rows):
            raise ValueError("portfolio row_id values must be unique")
        self._portfolios[normalized_id] = stored_rows
        return {"portfolio_id": normalized_id, "rows": deepcopy(stored_rows)}

    def portfolio_coverage(self, portfolio_id: str) -> Mapping[str, object]:
        """Report covered versus difficult rows without changing or omitting any row."""

        rows = self._portfolios.get(portfolio_id)
        if rows is None:
            raise KeyError(portfolio_id)
        covered: list[str] = []
        unresolved: list[str] = []
        for row in rows:
            row_id = _nonblank(row.get("row_id"), field="row_id")
            if row.get("coverage") == "covered":
                covered.append(row_id)
            else:
                unresolved.append(row_id)
        return {
            "portfolio_id": portfolio_id,
            "total_rows": len(rows),
            "covered_row_ids": tuple(covered),
            "unresolved_row_ids": tuple(unresolved),
        }

    def plan_follow_ups(
        self, *, as_of: datetime, capacity: int
    ) -> tuple[Mapping[str, object], ...]:
        """Return bounded, due research context ordered by rank and stable target ID."""

        if capacity < 0:
            raise ValueError("capacity must not be negative")
        instant = _aware(as_of, field="as_of")
        due = [
            target
            for target in self._targets.values()
            if _timestamp(target.get("next_check_at"), field="next_check_at") <= instant
        ]
        due.sort(key=lambda target: (_priority_rank(target), str(target["watch_target_id"])))
        return tuple(_follow_up(target, instant) for target in due[:capacity])


def _follow_up(target: Mapping[str, object], instant: datetime) -> Mapping[str, object]:
    identity = _target_kind(target)
    subject_field = "portfolio_id" if identity["kind"] == "portfolio" else "party_id"
    return {
        "watch_target_id": _nonblank(target.get("watch_target_id"), field="watch_target_id"),
        "subject_id": _nonblank(identity.get(subject_field), field=f"target.{subject_field}"),
        "predicate_scope": tuple(_predicate_scope(target.get("predicate_scope"))),
        "scheduled_at": instant.isoformat().replace("+00:00", "Z"),
    }


def _target_kind(target: Mapping[str, object]) -> Mapping[str, object]:
    identity = target.get("target")
    if not isinstance(identity, Mapping) or identity.get("kind") not in {"company", "person", "portfolio"}:
        raise ValueError("target must identify a company, person, or portfolio")
    return identity


def _predicate_scope(value: object) -> tuple[str, ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise ValueError("predicate_scope must be a sequence")
    scope = tuple(item for item in value if isinstance(item, str) and item)
    if not scope or len(scope) != len(value):
        raise ValueError("predicate_scope must contain nonblank predicates")
    return scope


def _priority_rank(target: Mapping[str, object]) -> int:
    priority = target.get("priority")
    if not isinstance(priority, Mapping):
        raise ValueError("priority must be an object")
    return _nonnegative_int(priority.get("rank"), field="priority.rank")


def _positive_int(value: object, *, field: str) -> int:
    result = _nonnegative_int(value, field=field)
    if result == 0:
        raise ValueError(f"{field} must be positive")
    return result


def _nonnegative_int(value: object, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _nonblank(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be nonblank")
    return value


def _timestamp(value: object, *, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an RFC 3339 timestamp")
    try:
        return _aware(datetime.fromisoformat(value.replace("Z", "+00:00")), field=field)
    except ValueError as error:
        raise ValueError(f"{field} must be an RFC 3339 timestamp") from error


def _aware(value: datetime, *, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value.astimezone(UTC)
