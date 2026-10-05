"""Refresh closes a real CTR-040 snapshot, and the richness report reads it back.

Before this, `commit_corpus_snapshot` (0037) had no production caller and
`describe_snapshot` had a working reader with nothing to read. This proves the whole
vertical against a real database: refresh retains documents, closes one snapshot over
that inventory, and the read model — the same one `nodetrust data report` serves —
reports a non-empty panel for it.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import psycopg
import pytest
from nodetrust_cli.corpus import build_corpus_batch
from nodetrust_cli.corpus_delta import _VersionStore, refresh_corpus
from nodetrust_storage import apply_migrations, create_api_read_port
from psycopg import Connection, sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb


def _api_connector(dsn: str, **kwargs: object) -> Connection[Any]:
    """Authenticate as `nodetrust_api` (BEH-047's read-only role), not the bootstrap owner."""

    connection = psycopg.connect(dsn, **cast(Any, kwargs))
    connection.execute(
        sql.SQL("SET SESSION AUTHORIZATION {} ").format(sql.Identifier("nodetrust_api"))
    )
    return connection

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPOSITORY_ROOT / "packages/sources/fixtures/corpus/gleif/delta"
LEI = "HWUPKR0MPOU8FGXBT394"
RETAINED_NAME = f"gleif.{LEI}.json"
SEEDED_AT = "2026-09-10T09:00:00Z"
REFRESHED_AT = "2026-09-11T09:00:00Z"
LATER_REFRESHED_AT = "2026-09-12T09:00:00Z"

MANIFEST: Mapping[str, Any] = {
    "corpus_version": "snapshot-e2e",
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


@pytest.mark.integration
def test_refresh_closes_a_snapshot_the_richness_report_can_read(tmp_path: Path) -> None:
    retained = _bytes("apple-parent-retained.json")
    store = _VersionStore(tmp_path / "versions")
    journals = tmp_path / "refresh"

    with _database() as url:
        os.environ["NODETRUST_CORPUS_DATABASE_URL"] = url
        try:
            _seed(url, retained)

            refresh = refresh_corpus(
                manifest=MANIFEST,
                fetch=_fetcher(retained),
                commit=True,
                journal_root=journals,
                retained_bytes={RETAINED_NAME: retained},
                store=store,
                now=REFRESHED_AT,
            )

            snapshot = cast(Mapping[str, Any] | None, refresh["snapshot"])
            assert snapshot is not None, "a refresh over a real commit must close a snapshot"
            assert snapshot["status"] == "closed"
            snapshot_id = cast(str, snapshot["snapshot_id"])
            assert len(snapshot_id) == 64
            assert all(character in "0123456789abcdef" for character in snapshot_id)

            read_port = create_api_read_port(url, connector=_api_connector)
            report = read_port.describe_snapshot(snapshot_id)
            assert report["document_type"] == "richness_report"
            assert report["snapshot_id"] == snapshot_id
            metrics = {
                metric["name"]: metric for metric in cast(list[dict[str, Any]], report["metrics"])
            }
            assert metrics["entity_count"]["value"] >= 1
            assert metrics["entity_count"]["tier"] == "T0"
            assert metrics["entity_count"]["quadrant"] == "②"
            assert metrics["evidence_span_count"]["value"] >= 1

            # A second refresh closes a second snapshot naming the first as predecessor.
            second_refresh = refresh_corpus(
                manifest=MANIFEST,
                fetch=_fetcher(retained),
                commit=True,
                journal_root=journals,
                retained_bytes={RETAINED_NAME: retained},
                store=store,
                now=LATER_REFRESHED_AT,
            )
            second_snapshot = cast(Mapping[str, Any], second_refresh["snapshot"])
            second_id = cast(str, second_snapshot["snapshot_id"])
            assert second_id != snapshot_id

            with psycopg.connect(url) as reader:
                row = reader.execute(
                    "SELECT predecessor_snapshot_id FROM public.corpus_snapshots"
                    " WHERE snapshot_id = %s",
                    (second_id,),
                ).fetchone()
            assert row is not None
            assert row[0] == snapshot_id
        finally:
            os.environ.pop("NODETRUST_CORPUS_DATABASE_URL", None)


@pytest.mark.integration
def test_an_observe_only_refresh_closes_no_snapshot(tmp_path: Path) -> None:
    """`--no-retain` retains nothing new, so there is no inventory a snapshot could name."""

    retained = _bytes("apple-parent-retained.json")
    store = _VersionStore(tmp_path / "versions")
    journals = tmp_path / "refresh"

    with _database() as url:
        os.environ["NODETRUST_CORPUS_DATABASE_URL"] = url
        try:
            _seed(url, retained)

            refresh = refresh_corpus(
                manifest=MANIFEST,
                fetch=_fetcher(retained),
                commit=False,
                journal_root=journals,
                retained_bytes={RETAINED_NAME: retained},
                store=store,
                now=REFRESHED_AT,
            )

            assert refresh["snapshot"] is None
        finally:
            os.environ.pop("NODETRUST_CORPUS_DATABASE_URL", None)
