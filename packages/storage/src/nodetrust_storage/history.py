"""Immutable reads over retained fact and absence-observation history."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, cast
from uuid import UUID

from psycopg import Connection

DbConnection = Connection[Any]


@dataclass(frozen=True, slots=True)
class FactHistoryRecord:
    """One immutable version of an accepted, superseded, or retired fact."""

    fact_id: UUID
    version_no: int
    subject_id: UUID
    predicate: str
    object_id: UUID
    valid_from: date | None
    valid_to: date | None
    recorded_from: datetime
    recorded_to: datetime | None
    status: str
    change_op: str
    evidence_ids: tuple[UUID, ...]
    policy_version: str
    extractor_version: str
    taxonomy_version: str
    retirement_evidence_id: UUID | None


@dataclass(frozen=True, slots=True)
class AbsenceObservationRecord:
    """Auditable absence context that is intentionally not a fact version."""

    observation_id: UUID
    prior_fact_id: UUID
    entity_id: UUID
    predicate: str
    observed_at: datetime
    source_id: UUID
    document_version_id: UUID
    coverage: str
    note: str
    follow_up_task_id: UUID | None


_FACT_HISTORY_SELECT: Final = """
    SELECT
        fact.fact_id,
        fact.version_no,
        fact.subject_id,
        fact.predicate,
        fact.object_id,
        fact.valid_from,
        fact.valid_to,
        fact.recorded_from,
        fact.recorded_to,
        fact.status,
        fact.change_op,
        fact.evidence_ids,
        fact.policy_version,
        fact.extractor_version,
        fact.taxonomy_version,
        fact.retirement_evidence_id
    FROM public.api_fact_versions AS fact
"""


def _fact_record(row: tuple[Any, ...]) -> FactHistoryRecord:
    change_op = row[10]
    if not isinstance(change_op, str) or change_op not in {
        "create",
        "maintain",
        "retire",
        "supersede",
    }:
        raise RuntimeError("retained fact version has no recognized change operation")
    return FactHistoryRecord(
        fact_id=cast(UUID, row[0]),
        version_no=cast(int, row[1]),
        subject_id=cast(UUID, row[2]),
        predicate=cast(str, row[3]),
        object_id=cast(UUID, row[4]),
        valid_from=cast(date | None, row[5]),
        valid_to=cast(date | None, row[6]),
        recorded_from=cast(datetime, row[7]),
        recorded_to=cast(datetime | None, row[8]),
        status=cast(str, row[9]),
        change_op=change_op,
        evidence_ids=tuple(cast(list[UUID], row[11])),
        policy_version=cast(str, row[12]),
        extractor_version=cast(str, row[13]),
        taxonomy_version=cast(str, row[14]),
        retirement_evidence_id=cast(UUID | None, row[15]),
    )


def get_fact_history(
    connection: DbConnection,
    fact_id: UUID,
) -> tuple[FactHistoryRecord, ...]:
    """Return every retained version of a fact in stable version order."""

    rows = connection.execute(
        _FACT_HISTORY_SELECT + " WHERE fact.fact_id = %s ORDER BY fact.version_no ASC",
        (fact_id,),
    ).fetchall()
    return tuple(_fact_record(row) for row in rows)


def get_fact_at(
    connection: DbConnection,
    fact_id: UUID,
    *,
    valid_at: date,
    recorded_at: datetime,
) -> FactHistoryRecord | None:
    """Select a fact using world time and belief time as independent clocks."""

    _require_aware(recorded_at, name="recorded_at")
    row = connection.execute(
        _FACT_HISTORY_SELECT
        + """
          WHERE fact.fact_id = %s
            AND fact.valid_from IS NOT NULL
            AND fact.valid_from <= %s
            AND (fact.valid_to IS NULL OR %s < fact.valid_to)
            AND fact.recorded_from <= %s
            AND (fact.recorded_to IS NULL OR %s < fact.recorded_to)
          ORDER BY fact.version_no DESC
          LIMIT 1
        """,
        (fact_id, valid_at, valid_at, recorded_at, recorded_at),
    ).fetchone()
    return None if row is None else _fact_record(row)


def _require_aware(value: datetime, *, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must include a UTC offset")


def list_absence_observations(
    connection: DbConnection,
    fact_id: UUID,
) -> tuple[AbsenceObservationRecord, ...]:
    """Return absence observations separately from authoritative fact history."""

    rows = connection.execute(
        """
        SELECT observation_id, prior_fact_id, entity_id, predicate, observed_at,
               source_id, document_version_id, coverage, note, follow_up_task_id
        FROM public.api_absence_observations
        WHERE prior_fact_id = %s
        ORDER BY observed_at ASC, observation_id ASC
        """,
        (fact_id,),
    ).fetchall()
    return tuple(
        AbsenceObservationRecord(
            observation_id=cast(UUID, row[0]),
            prior_fact_id=cast(UUID, row[1]),
            entity_id=cast(UUID, row[2]),
            predicate=cast(str, row[3]),
            observed_at=cast(datetime, row[4]),
            source_id=cast(UUID, row[5]),
            document_version_id=cast(UUID, row[6]),
            coverage=cast(str, row[7]),
            note=cast(str, row[8]),
            follow_up_task_id=cast(UUID | None, row[9]),
        )
        for row in rows
    )


__all__ = [
    "AbsenceObservationRecord",
    "FactHistoryRecord",
    "get_fact_at",
    "get_fact_history",
    "list_absence_observations",
]
