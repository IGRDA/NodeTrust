"""Pure bitemporal selection for supported DELTA candidates."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from uuid import UUID


class DeltaOperation(str, Enum):
    """Knowledge operations, including maintenance that never becomes a delta."""

    CREATE = "create"
    MAINTAIN = "maintain"
    RETIRE = "retire"
    SUPERSEDE = "supersede"


class DeltaCause(str, Enum):
    """Why a supported knowledge change was produced."""

    NEW_EVIDENCE = "new_evidence"
    RE_EVALUATION = "re_evaluation"
    POLICY_CHANGE = "policy_change"
    CORRECTION = "correction"


def _require_plain_date(value: date, *, field_name: str) -> None:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise TypeError(f"{field_name} must be a date")


def _require_aware_datetime(value: datetime, *, field_name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field_name} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")


@dataclass(frozen=True, slots=True)
class DeltaCandidate:
    """An already-supported operation with independent world and belief times."""

    fact_id: UUID
    operation: DeltaOperation
    world_effective_at: date | None
    recorded_at: datetime
    date_unknown_reason: str | None = None
    cause: DeltaCause = DeltaCause.NEW_EVIDENCE

    def __post_init__(self) -> None:
        if not isinstance(self.fact_id, UUID):
            raise TypeError("fact_id must be a UUID")
        if not isinstance(self.operation, DeltaOperation):
            raise TypeError("operation must be a DeltaOperation")
        if not isinstance(self.cause, DeltaCause):
            raise TypeError("cause must be a DeltaCause")
        _require_aware_datetime(self.recorded_at, field_name="recorded_at")

        if self.world_effective_at is None:
            if not isinstance(self.date_unknown_reason, str) or not self.date_unknown_reason.strip():
                raise ValueError("unknown world time requires a non-blank reason")
            return

        _require_plain_date(self.world_effective_at, field_name="world_effective_at")
        if self.date_unknown_reason is not None:
            raise ValueError("a known world time cannot carry an unknown reason")


@dataclass(frozen=True, slots=True)
class DeltaWindow:
    """Independent half-open world and belief intervals."""

    world_start: date
    world_end: date
    belief_start: datetime
    belief_end: datetime

    def __post_init__(self) -> None:
        _require_plain_date(self.world_start, field_name="world_start")
        _require_plain_date(self.world_end, field_name="world_end")
        _require_aware_datetime(self.belief_start, field_name="belief_start")
        _require_aware_datetime(self.belief_end, field_name="belief_end")
        if self.world_start >= self.world_end:
            raise ValueError("world interval must be non-empty and increasing")
        if self.belief_start >= self.belief_end:
            raise ValueError("belief interval must be non-empty and increasing")


@dataclass(frozen=True, slots=True)
class DeltaSelection:
    """Selected changes plus explicit candidates whose world time is unknown."""

    changes: tuple[DeltaCandidate, ...]
    unknown_world_time: tuple[DeltaCandidate, ...]

    @property
    def no_supported_change(self) -> bool:
        """Whether neither a timed change nor a relevant temporal unknown exists."""

        return not self.changes and not self.unknown_world_time


def select_delta(
    candidates: Sequence[DeltaCandidate],
    window: DeltaWindow,
) -> DeltaSelection:
    """Select non-maintenance candidates in both half-open temporal windows."""

    if not isinstance(window, DeltaWindow):
        raise TypeError("window must be a DeltaWindow")

    changes: list[DeltaCandidate] = []
    unknown_world_time: list[DeltaCandidate] = []
    for candidate in candidates:
        if not isinstance(candidate, DeltaCandidate):
            raise TypeError("candidates must contain only DeltaCandidate values")
        if candidate.operation is DeltaOperation.MAINTAIN:
            continue
        if not (window.belief_start <= candidate.recorded_at < window.belief_end):
            continue
        if candidate.world_effective_at is None:
            unknown_world_time.append(candidate)
            continue
        if window.world_start <= candidate.world_effective_at < window.world_end:
            changes.append(candidate)

    return DeltaSelection(
        changes=tuple(changes),
        unknown_world_time=tuple(unknown_world_time),
    )
