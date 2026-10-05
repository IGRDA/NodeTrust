"""Thin callers for the PostgreSQL-enforced authoritative write boundary."""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

JsonObject = dict[str, Any]
DbConnection = Connection[tuple[Any, ...]]


def _single_json_row(
    connection: DbConnection,
    statement: str,
    parameters: tuple[object, ...],
) -> JsonObject:
    row = connection.execute(statement, parameters).fetchone()
    if row is None or not isinstance(row[0], dict):
        raise RuntimeError("authoritative commit function returned no JSON result")
    return cast(JsonObject, row[0])


def commit_claimset(connection: DbConnection, commit_batch: JsonObject) -> JsonObject:
    """Commit one closed DB-002 batch through its SECURITY DEFINER function."""

    return _single_json_row(
        connection,
        "SELECT public.commit_claimset(%s::jsonb)",
        (Jsonb(commit_batch),),
    )


def commit_aliases(connection: DbConnection, aliases: list[JsonObject]) -> JsonObject:
    """Commit CTR-002 aliases through their SECURITY DEFINER boundary."""

    return _single_json_row(
        connection,
        "SELECT public.commit_aliases(%s::jsonb)",
        (Jsonb(aliases),),
    )


def commit_gleif_seed(connection: DbConnection, records: list[JsonObject]) -> JsonObject:
    """Persist deterministic GLEIF records through the database write boundary."""

    return _single_json_row(
        connection,
        "SELECT public.commit_gleif_seed(%s::jsonb)",
        (Jsonb(records),),
    )


def retire_fact(
    connection: DbConnection,
    fact_id: str | UUID,
    evidence: JsonObject,
) -> JsonObject:
    """Retire an accepted fact only through positive retained evidence."""

    return _single_json_row(
        connection,
        "SELECT public.retire_fact(%s::uuid, %s::jsonb)",
        (str(fact_id), Jsonb(evidence)),
    )


def resolve_entity(
    connection: DbConnection,
    left_id: str | UUID,
    right_id: str | UUID,
    decision: JsonObject,
) -> JsonObject:
    """Persist one reversible merge/distinct/abstain resolution decision."""

    return _single_json_row(
        connection,
        "SELECT public.resolve_entity(%s::uuid, %s::uuid, %s::jsonb)",
        (str(left_id), str(right_id), Jsonb(decision)),
    )


def record_follow_up(
    connection: DbConnection,
    decision: JsonObject,
    task: JsonObject,
) -> JsonObject:
    """Atomically persist a follow-up decision, task, and outbox event."""

    return _single_json_row(
        connection,
        "SELECT public.record_follow_up(%s::jsonb, %s::jsonb)",
        (Jsonb(decision), Jsonb(task)),
    )


def record_m1_artifact_assembly_input(
    connection: DbConnection,
    artifact_input: JsonObject,
) -> JsonObject:
    """Persist one immutable scorer-input closure through its commit function."""

    return _single_json_row(
        connection,
        "SELECT public.record_m1_artifact_assembly_input(%s::jsonb)",
        (Jsonb(artifact_input),),
    )


__all__ = [
    "commit_claimset",
    "commit_aliases",
    "commit_gleif_seed",
    "record_follow_up",
    "record_m1_artifact_assembly_input",
    "resolve_entity",
    "retire_fact",
]
