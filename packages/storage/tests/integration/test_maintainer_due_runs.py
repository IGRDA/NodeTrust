"""T063: `nodetrust_storage.list_due_runs` — the real Postgres read the maintainer brain's
`DueRunPort` needs to find which completed runs are due for diagnosis.

The production-faithful way to reach `status = 'completed'` is `public.complete_recovery_checkpoint`
(CTR-024/CTR-026), but that path is currently broken for reasons entirely unrelated to this read:
`test_completed_run_citation_projection.py`'s own fixture fails contract validation against the
current `RecoveryCheckpoint`/`RunEnvelope` schema (14 of its 15 tests fail on a clean checkout,
confirmed before this file was written) — a pre-existing, spec-002-owned schema drift
(`006-RH-003/004`), not something this task can or should fix. `list_due_runs` only ever reads
`research_runs.status`/`completed_at`, so this file reaches that column state directly with a
`UPDATE` after a real `commit_claimset` commit, to exercise the new SELECT's filter/order/limit
against a real row shape without depending on the broken completion fixture.
"""

from __future__ import annotations

import importlib
from typing import Protocol, cast
from uuid import UUID

import psycopg

read_fixture = importlib.import_module("packages.storage.tests.integration.test_m1_read_models")
storage = importlib.import_module("nodetrust_storage")


class _RunStatusLike(Protocol):
    run_id: UUID
    state: str


def _mark_completed(database_url: str, run_id: UUID) -> None:
    """Stand in for the (currently broken, unrelated) `complete_recovery_checkpoint` transition.

    Mirrors exactly the two columns that real transition sets and `list_due_runs`/`get_run_status`
    read: `status` (the plain top-level column `list_due_runs` filters on) and the nested
    `state->>'state'` field the `api_run_status`/`planner_run_status` views project as `run_state`.
    """

    with psycopg.connect(database_url) as connection:
        connection.execute(
            "UPDATE public.research_runs "
            "SET status = 'completed', "
            "    completed_at = now(), "
            "    state = jsonb_set(state, '{state}', '\"completed\"') "
            "WHERE run_id = %s",
            (run_id,),
        )
        connection.commit()


def test_list_due_runs_surfaces_a_real_completed_run_to_the_api_role() -> None:
    with read_fixture._knowledge_scenario() as (database_url, _scenario):
        _mark_completed(database_url, read_fixture.RUN_ID)
        with read_fixture._role_connection(database_url, "nodetrust_api") as api:
            due = storage.list_due_runs(api, limit=10)

    assert due, "a completed run must be visible to list_due_runs"
    records = cast(tuple[_RunStatusLike, ...], due)
    assert any(record.run_id == read_fixture.RUN_ID for record in records)
    assert all(record.state == "completed" for record in records)


def test_list_due_runs_excludes_a_run_that_has_not_yet_completed() -> None:
    with read_fixture._knowledge_scenario() as (database_url, _scenario):
        with read_fixture._role_connection(database_url, "nodetrust_api") as api:
            due = storage.list_due_runs(api, limit=10)

    assert due == ()


def test_list_due_runs_rejects_a_non_positive_limit() -> None:
    with read_fixture._knowledge_scenario() as (database_url, _scenario):
        with read_fixture._role_connection(database_url, "nodetrust_api") as api:
            try:
                storage.list_due_runs(api, limit=0)
            except ValueError:
                pass
            else:
                raise AssertionError("list_due_runs must reject a non-positive limit")


def test_list_due_runs_is_visible_through_the_planner_role_too() -> None:
    with read_fixture._knowledge_scenario() as (database_url, _scenario):
        _mark_completed(database_url, read_fixture.RUN_ID)
        with read_fixture._planner_connection(database_url) as planner:
            due = storage.list_due_runs(planner, limit=10)

    records = cast(tuple[_RunStatusLike, ...], due)
    assert any(record.run_id == read_fixture.RUN_ID for record in records)
