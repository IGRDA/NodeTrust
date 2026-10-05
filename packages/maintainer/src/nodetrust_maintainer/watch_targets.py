"""Schema-closed watch-target state transitions."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from math import isfinite
from typing import Literal

CheckOutcome = Literal["evidence", "empty", "failure"]

_WATCH_TARGET_FIELDS = frozenset(
    {
        "watch_target_id",
        "target",
        "predicate_scope",
        "source_policy",
        "cadence_days",
        "next_check_at",
        "priority",
        "yield_score",
        "consecutive_empty",
        "consecutive_failures",
        "verification",
        "status",
        "valid_from",
        "valid_from_unknown_reason",
        "valid_to",
        "recorded_from",
        "recorded_to",
    }
)
_MAX_THRESHOLD = 10_000
_MAX_QUARANTINE_DAYS = 30
_YIELD_DECAY = 0.5
_EVIDENCE_YIELD_INCREMENT = 1.0


def apply_watch_check(
    target: Mapping[str, object],
    *,
    outcome: CheckOutcome,
    checked_at: datetime,
    empty_demotion_threshold: int = 3,
    failure_quarantine_threshold: int = 3,
) -> Mapping[str, object]:
    """Return the next operational state after one scheduled check.

    The input is copied and the output retains exactly the CTR-014 top-level
    fields.  No outcome can add a fact, absence observation, or entity claim.
    """

    current = _closed_record(target)
    instant = _aware_utc(checked_at, field="checked_at")
    empty_threshold = _threshold(
        empty_demotion_threshold,
        field="empty_demotion_threshold",
    )
    failure_threshold = _threshold(
        failure_quarantine_threshold,
        field="failure_quarantine_threshold",
    )
    if outcome not in ("evidence", "empty", "failure"):
        raise ValueError(f"unsupported watch-check outcome {outcome!r}")

    cadence_days = _bounded_int(
        current["cadence_days"],
        field="cadence_days",
        minimum=1,
        maximum=90,
    )
    yield_score = _score(current["yield_score"])
    empty_streak = _bounded_int(
        current["consecutive_empty"],
        field="consecutive_empty",
        minimum=0,
    )
    failure_streak = _bounded_int(
        current["consecutive_failures"],
        field="consecutive_failures",
        minimum=0,
    )
    normal_next_check = instant + timedelta(days=cadence_days)

    if outcome == "evidence":
        current["yield_score"] = yield_score + _EVIDENCE_YIELD_INCREMENT
        current["consecutive_empty"] = 0
        current["consecutive_failures"] = 0
        current["verification"] = {
            "state": "verified",
            "last_verified_at": _timestamp(instant),
        }
        current["status"] = {"state": "active"}
        current["next_check_at"] = _timestamp(normal_next_check)
        return current

    if outcome == "empty":
        next_empty_streak = empty_streak + 1
        current["yield_score"] = yield_score * _YIELD_DECAY
        current["consecutive_empty"] = next_empty_streak
        current["consecutive_failures"] = 0
        if next_empty_streak >= empty_threshold:
            current["status"] = _demoted_status(current["status"], instant)
        else:
            current["status"] = {"state": "active"}
        current["next_check_at"] = _timestamp(normal_next_check)
        return current

    next_failure_streak = failure_streak + 1
    current["consecutive_empty"] = 0
    current["consecutive_failures"] = next_failure_streak
    if next_failure_streak >= failure_threshold:
        backoff_until = instant + timedelta(
            days=_quarantine_backoff_days(next_failure_streak)
        )
        current["status"] = _quarantined_status(
            current["status"],
            instant=instant,
            backoff_until=backoff_until,
        )
        current["next_check_at"] = _timestamp(backoff_until)
    else:
        current["status"] = _nonquarantined_status(current["status"])
        current["next_check_at"] = _timestamp(normal_next_check)
    return current


def _closed_record(target: Mapping[str, object]) -> dict[str, object]:
    if not isinstance(target, Mapping):
        raise TypeError("target must be a mapping")
    fields = set(target)
    if fields != _WATCH_TARGET_FIELDS:
        missing = sorted(_WATCH_TARGET_FIELDS - fields)
        extra = sorted(fields - _WATCH_TARGET_FIELDS)
        raise ValueError(
            f"watch target must be a closed CTR-014 record; missing={missing}, extra={extra}"
        )
    return dict(target)


def _threshold(value: int, *, field: str) -> int:
    return _bounded_int(
        value,
        field=field,
        minimum=1,
        maximum=_MAX_THRESHOLD,
    )


def _bounded_int(
    value: object,
    *,
    field: str,
    minimum: int,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an integer")
    if value < minimum or (maximum is not None and value > maximum):
        if maximum is None:
            raise ValueError(f"{field} must be at least {minimum}")
        raise ValueError(f"{field} must be between {minimum} and {maximum}")
    return value


def _score(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("yield_score must be numeric")
    score = float(value)
    if not isfinite(score) or score < 0:
        raise ValueError("yield_score must be a finite nonnegative number")
    return score


def _aware_utc(value: datetime, *, field: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value.astimezone(UTC)


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _state(status: object) -> str:
    if not isinstance(status, Mapping):
        raise TypeError("status must be a mapping")
    state = status.get("state")
    if not isinstance(state, str):
        raise ValueError("status.state must be a string")
    return state


def _demoted_status(status: object, instant: datetime) -> dict[str, object]:
    if _state(status) == "demoted" and isinstance(status, Mapping):
        demoted_at = status.get("demoted_at")
        if isinstance(demoted_at, str):
            return {
                "state": "demoted",
                "reason": "scheduled checks produced no useful evidence",
                "demoted_at": demoted_at,
            }
    return {
        "state": "demoted",
        "reason": "scheduled checks produced no useful evidence",
        "demoted_at": _timestamp(instant),
    }


def _quarantined_status(
    status: object,
    *,
    instant: datetime,
    backoff_until: datetime,
) -> dict[str, object]:
    quarantined_at = _timestamp(instant)
    if _state(status) == "quarantined" and isinstance(status, Mapping):
        existing = status.get("quarantined_at")
        if isinstance(existing, str):
            quarantined_at = existing
    return {
        "state": "quarantined",
        "reason": "scheduled source checks failed",
        "quarantined_at": quarantined_at,
        "backoff_until": _timestamp(backoff_until),
    }


def _nonquarantined_status(status: object) -> dict[str, object]:
    if _state(status) == "demoted" and isinstance(status, Mapping):
        demoted_at = status.get("demoted_at")
        if isinstance(demoted_at, str):
            return {
                "state": "demoted",
                "reason": "scheduled checks produced no useful evidence",
                "demoted_at": demoted_at,
            }
    return {"state": "active"}


def _quarantine_backoff_days(consecutive_failures: int) -> int:
    exponent = min(consecutive_failures - 1, 5)
    backoff_days = 1 << exponent
    return min(backoff_days, _MAX_QUARANTINE_DAYS)
