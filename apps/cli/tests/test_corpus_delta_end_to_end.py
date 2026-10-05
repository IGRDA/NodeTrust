"""Seed, refresh, delta, commit, verify — the whole vertical against a real database.

GLEIF does not change on demand, so the change here is synthetic: a retained LEI record whose
direct parent has been swapped. Everything else is real — the same manifest traversal, the same
extractor, the same commit doors, the same bitemporal triggers and exclusion constraint.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import psycopg
import pytest
from nodetrust_cli.corpus import build_corpus_batch, company_ref
from nodetrust_cli.corpus_delta import _VersionStore, delta_corpus, refresh_corpus
from nodetrust_cli.corpus_verify import retirement_integrity_gate
from nodetrust_storage import apply_migrations
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPOSITORY_ROOT / "packages/sources/fixtures/corpus/gleif/delta"
LEI = "HWUPKR0MPOU8FGXBT394"
RETAINED_NAME = f"gleif.{LEI}.json"
OLD_PARENT = "5493006MHB84DD0ZWV18"
NEW_PARENT = "INR2EJN1ERAN0W5ZP974"


def _offset(days: int) -> str:
    """A test clock relative to real wall time.

    `_Batch.fact()` stamps `recorded_from` with the real `_now()` at seed time, not a domain
    clock these fixtures control. A fixed calendar date here eventually falls into the past
    relative to that real timestamp and trips the `recorded_period` (`recorded_to >=
    recorded_from`) check — this happened once already when the suite's original 2026-09-10/11
    dates were overtaken by real time. Deriving the dates from `now()` keeps the fixture evergreen.
    """

    return (datetime.now(UTC) + timedelta(days=days)).isoformat().replace("+00:00", "Z")


SEEDED_AT = _offset(-6)
REFRESHED_AT = _offset(1)

MANIFEST: Mapping[str, Any] = {
    "corpus_version": "delta-e2e",
    "defaults": {"child_depth": 1, "child_budget": 0, "relations": []},
    "group": [{"id": "apple", "lei": LEI, "name": "Apple Inc.", "child_budget": 0}],
}


def _bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _fetcher(payload: bytes) -> Any:
    def fetch(name: str, url: str, accept: str) -> bytes:
        if name == RETAINED_NAME:
            return payload
        raise OSError(f"{name} is out of scope for this fixture")

    return fetch


@contextmanager
def _database() -> Iterator[str]:
    base_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if base_url is None:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for PostgreSQL integration tests")
    admin_url = make_conninfo(base_url, dbname="postgres")
    name = f"nodetrust_e2e_{uuid4().hex}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_conninfo(base_url, dbname=name)
    try:
        with psycopg.connect(url, autocommit=True) as bootstrap:
            apply_migrations(bootstrap)
        yield url
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def _seed(url: str, payload: bytes) -> None:
    batch, _ = build_corpus_batch(MANIFEST, fetch=_fetcher(payload))
    with psycopg.connect(url) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        connection.execute(
            "SELECT public.commit_corpus_batch(%s::jsonb)", (Jsonb(batch.payload()),)
        ).fetchone()
        connection.commit()


def _fact_versions(url: str, subject: str, obj: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(url) as reader:
        return [
            tuple(row)
            for row in reader.execute(
                """
                SELECT version_no, status, recorded_from, recorded_to,
                       record ->> 'change_op', record #>> '{evidence,cause}'
                  FROM public.fact_versions
                 WHERE subject_id = %s AND object_id = %s AND predicate = 'DIRECT_PARENT_OF'
                 ORDER BY version_no
                """,
                (subject, obj),
            ).fetchall()
        ]


@pytest.mark.integration
def test_a_swapped_parent_retires_the_old_edge_and_creates_the_new_one(tmp_path: Path) -> None:
    retained = _bytes("apple-parent-retained.json")
    refreshed = _bytes("apple-parent-refreshed.json")
    store = _VersionStore(tmp_path / "versions")
    journals = tmp_path / "refresh"

    with _database() as url:
        os.environ["NODETRUST_CORPUS_DATABASE_URL"] = url
        try:
            _seed(url, retained)
            subject = company_ref(LEI)
            assert len(_fact_versions(url, subject, company_ref(OLD_PARENT))) == 1

            refresh = refresh_corpus(
                manifest=MANIFEST,
                fetch=_fetcher(refreshed),
                commit=True,
                journal_root=journals,
                retained_bytes={RETAINED_NAME: retained},
                store=store,
                now=REFRESHED_AT,
            )
            assert refresh["changed"] == [RETAINED_NAME]
            # Refresh retains the second point in time and writes not one fact.
            assert cast(Mapping[str, Any], refresh["retained_documents"])["new_facts"] == 0

            report = delta_corpus(
                since=SEEDED_AT,
                manifest=MANIFEST,
                retained_bytes={RETAINED_NAME: retained},
                journal_root=journals,
                store=store,
                now=REFRESHED_AT,
                commit=True,
            )
            counts = cast(Mapping[str, int], report["counts"])
            assert counts["created"] == 1
            assert counts["retired"] == 1
            assert counts["interpretation_changed"] == 0
            committed = cast(Mapping[str, Any], report["committed"])
            assert committed["delta"]["retired"] == 1
            assert committed["created"]["new_facts"] == 1

            # The retired edge: version 1 closed, version 2 opened as `retired`.
            old_edge = _fact_versions(url, subject, company_ref(OLD_PARENT))
            assert len(old_edge) == 2
            assert old_edge[0][3] == old_edge[1][2], "the belief periods must abut exactly"
            assert old_edge[1][1] == "retired"
            assert old_edge[1][3] is None
            assert old_edge[1][4] == "retire"
            assert old_edge[1][5] == "effective"

            # The created edge: a new fact, at version 1.
            new_edge = _fact_versions(url, subject, company_ref(NEW_PARENT))
            assert len(new_edge) == 1
            assert new_edge[0][1] == "accepted"

            with psycopg.connect(url) as reader:
                gate = retirement_integrity_gate(reader)
            assert gate.passed, gate.detail

            # Idempotence: the same journal, the same bytes, nothing further to do.
            repeat = delta_corpus(
                since=SEEDED_AT,
                manifest=MANIFEST,
                retained_bytes={RETAINED_NAME: retained},
                journal_root=journals,
                store=store,
                now=_offset(2),
                commit=True,
            )
            repeated = cast(Mapping[str, Any], repeat["committed"])
            assert repeated["delta"]["retired"] == 0
            assert repeated["created"]["new_facts"] == 0
            assert len(_fact_versions(url, subject, company_ref(OLD_PARENT))) == 2
            assert len(_fact_versions(url, subject, company_ref(NEW_PARENT))) == 1
        finally:
            os.environ.pop("NODETRUST_CORPUS_DATABASE_URL", None)


@pytest.mark.integration
def test_a_failed_refetch_leaves_every_belief_standing(tmp_path: Path) -> None:
    retained = _bytes("apple-parent-retained.json")
    store = _VersionStore(tmp_path / "versions")
    journals = tmp_path / "refresh"

    def failing(name: str, url: str, accept: str) -> bytes:
        raise OSError(f"{url} could not be reached")

    with _database() as url:
        os.environ["NODETRUST_CORPUS_DATABASE_URL"] = url
        try:
            _seed(url, retained)
            subject = company_ref(LEI)
            refresh = refresh_corpus(
                manifest=MANIFEST,
                fetch=failing,
                commit=True,
                journal_root=journals,
                retained_bytes={RETAINED_NAME: retained},
                store=store,
                now=REFRESHED_AT,
            )
            assert RETAINED_NAME in cast(list[str], refresh["unavailable"])
            assert refresh["changed"] == []
            report = delta_corpus(
                since=SEEDED_AT,
                manifest=MANIFEST,
                retained_bytes={RETAINED_NAME: retained},
                journal_root=journals,
                store=store,
                now=REFRESHED_AT,
                commit=True,
            )
            assert report["committed"] is None
            assert cast(Mapping[str, int], report["counts"])["retired"] == 0
            versions = _fact_versions(url, subject, company_ref(OLD_PARENT))
            assert len(versions) == 1
            assert versions[0][1] == "accepted"
            assert versions[0][3] is None
        finally:
            os.environ.pop("NODETRUST_CORPUS_DATABASE_URL", None)
