"""Before-and-after bitemporal context selection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from psycopg import Connection

from .history import FactHistoryRecord, get_fact_history

DbConnection = Connection[Any]


@dataclass(frozen=True, slots=True)
class DeltaContextRecord:
    """The two independently selected beliefs surrounding a recorded-time delta."""

    fact_id: UUID
    valid_at: date
    before_recorded_at: datetime
    after_recorded_at: datetime
    before: FactHistoryRecord | None
    after: FactHistoryRecord | None


def get_delta_context(
    connection: DbConnection,
    fact_id: UUID,
    *,
    valid_at: date,
    before: datetime,
    after: datetime,
) -> DeltaContextRecord:
    """Return before-and-after beliefs without conflating their world-time filter."""

    _require_aware(before, name="before")
    _require_aware(after, name="after")
    if before >= after:
        raise ValueError("delta context requires before to precede after")
    history = get_fact_history(connection, fact_id)
    return DeltaContextRecord(
        fact_id=fact_id,
        valid_at=valid_at,
        before_recorded_at=before,
        after_recorded_at=after,
        before=_select_fact_at(history, valid_at=valid_at, recorded_at=before),
        after=_select_fact_at(history, valid_at=valid_at, recorded_at=after),
    )


def _require_aware(value: datetime, *, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must include a UTC offset")


def _select_fact_at(
    history: tuple[FactHistoryRecord, ...],
    *,
    valid_at: date,
    recorded_at: datetime,
) -> FactHistoryRecord | None:
    for record in reversed(history):
        world_matches = record.valid_from is not None and record.valid_from <= valid_at
        if record.valid_to is not None:
            world_matches = world_matches and valid_at < record.valid_to
        belief_matches = record.recorded_from <= recorded_at
        if record.recorded_to is not None:
            belief_matches = belief_matches and recorded_at < record.recorded_to
        if world_matches and belief_matches:
            return record
    return None


__all__ = ["DeltaContextRecord", "get_delta_context"]
