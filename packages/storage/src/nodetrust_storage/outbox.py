"""Ordered PostgreSQL outbox reads and SECURITY DEFINER acknowledgements."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from psycopg import Connection

from .read_models import _immutable_mapping

DbConnection = Connection[Any]


@dataclass(frozen=True, slots=True)
class OutboxRecord:
    """One immutable authoritative projection event."""

    position: int
    aggregate_type: str
    aggregate_id: UUID
    event_type: str
    payload: Mapping[str, object]
    recorded_at: datetime
    projected_at: datetime | None


@dataclass(frozen=True, slots=True)
class ProjectionAcknowledgement:
    """The stable projection timestamp for one acknowledged event."""

    position: int
    projected_at: datetime


def list_outbox_events(
    connection: DbConnection,
    *,
    after_position: int,
    limit: int,
    include_projected: bool,
) -> tuple[OutboxRecord, ...]:
    """Read a bounded, deterministic page after an exclusive outbox position."""

    if after_position < 0:
        raise ValueError("after_position cannot be negative")
    if limit < 1 or limit > 10_000:
        raise ValueError("limit must be between 1 and 10000")
    rows = connection.execute(
        """
        SELECT event_id, aggregate_type, aggregate_id, event_type, payload,
               occurred_at, projected_at
        FROM public.outbox_events
        WHERE event_id > %s
          AND (%s OR projected_at IS NULL)
        ORDER BY event_id ASC
        LIMIT %s
        """,
        (after_position, include_projected, limit),
    ).fetchall()
    return tuple(
        OutboxRecord(
            position=cast(int, row[0]),
            aggregate_type=cast(str, row[1]),
            aggregate_id=cast(UUID, row[2]),
            event_type=cast(str, row[3]),
            payload=_immutable_mapping(row[4], label="outbox payload"),
            recorded_at=cast(datetime, row[5]),
            projected_at=cast(datetime | None, row[6]),
        )
        for row in rows
    )


def mark_projected(
    connection: DbConnection,
    position: int,
) -> ProjectionAcknowledgement:
    """Acknowledge an event only through the idempotent SECURITY DEFINER function."""

    if position < 1:
        raise ValueError("position must be at least one")
    connection.execute("SELECT public.mark_projected(%s::bigint)", (position,))
    row = connection.execute(
        """
        SELECT event_id, projected_at
        FROM public.outbox_events
        WHERE event_id = %s
        """,
        (position,),
    ).fetchone()
    if row is None or not isinstance(row[1], datetime):
        raise RuntimeError("projected event acknowledgement is unavailable")
    return ProjectionAcknowledgement(position=cast(int, row[0]), projected_at=row[1])


__all__ = [
    "OutboxRecord",
    "ProjectionAcknowledgement",
    "list_outbox_events",
    "mark_projected",
]
