"""T029 / BEH-047: immutable, content-addressed temporal corpus snapshots."""

from __future__ import annotations

import hashlib
import importlib
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, cast
from uuid import NAMESPACE_URL, uuid4, uuid5

import psycopg
import pytest
from psycopg import Connection, sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

storage = importlib.import_module("nodetrust_storage")

SOURCE_ID = str(uuid5(NAMESPACE_URL, "T029 source"))
DOCUMENT_ID = str(uuid5(NAMESPACE_URL, "T029 document"))
FIRST_VERSION_ID = str(uuid5(NAMESPACE_URL, "T029 document version one"))
SECOND_VERSION_ID = str(uuid5(NAMESPACE_URL, "T029 document version two"))
FIRST_BYTES = b'{"company":"Acme","owner":"Beta"}'
SECOND_BYTES = b'{"company":"Acme","owner":"Gamma"}'
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


@contextmanager
def _isolated_database() -> Iterator[str]:
    base_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if base_url is None:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for PostgreSQL integration tests")
    admin_url = make_conninfo(base_url, dbname="postgres")
    database_name = f"nodetrust_t029_{uuid4().hex}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))
    database_url = make_conninfo(base_url, dbname=database_name)
    try:
        with psycopg.connect(database_url, autocommit=True) as bootstrap:
            cast(Any, storage).apply_migrations(bootstrap)
        yield database_url
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database_name))
            )


def _call(
    connection: Connection[Any], function_name: str, payload: Mapping[str, object]
) -> Mapping[str, object]:
    row = connection.execute(
        sql.SQL("SELECT {}(%s::jsonb)").format(sql.Identifier("public", function_name)),
        (Jsonb(payload),),
    ).fetchone()
    assert row is not None and isinstance(row[0], Mapping)
    assert all(isinstance(key, str) for key in row[0])
    return cast(Mapping[str, object], row[0])


def _document(version_id: str, content: bytes, fetched_at: str) -> dict[str, object]:
    digest = _sha256(content)
    return {
        "document_version_id": version_id,
        "document_id": DOCUMENT_ID,
        "source_id": SOURCE_ID,
        "url": "https://register.test/entities/acme",
        "sha256": digest,
        "blob_path": f"corpus/{digest}",
        "fetched_at": fetched_at,
        "retrieval_method": "controlled-register-fixture",
        "record": {"content_length": len(content)},
    }


def _seed_documents(database_url: str) -> None:
    source = {
        "source_id": SOURCE_ID,
        "source_key": "t029-controlled-register",
        "source_version": 1,
        "kind": "registry",
        "eligibility": {"producer_use": "evidence"},
        "legal": {
            "licence": {"identifier": "test-fixture"},
            "terms": {"url": "https://register.test/terms"},
        },
    }
    batch = {
        "sources": [source],
        "documents": [
            _document(FIRST_VERSION_ID, FIRST_BYTES, "2026-09-10T09:00:00Z"),
            _document(SECOND_VERSION_ID, SECOND_BYTES, "2026-09-11T09:00:00Z"),
        ],
        "entities": [],
        "evidence": [],
        "aliases": [],
        "facts": [],
    }
    with psycopg.connect(database_url) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        result = _call(connection, "commit_corpus_batch", batch)
        assert result["status"] == "committed"


def _snapshot(
    *,
    predecessor_snapshot_id: str | None,
    captured_at: str,
    manifest_digest: str,
    document_version_ids: Sequence[str],
) -> dict[str, object]:
    return {
        "predecessor_snapshot_id": predecessor_snapshot_id,
        "captured_at": captured_at,
        "published_cutoff": captured_at,
        "as_of": captured_at,
        "manifest_digest": manifest_digest,
        "config_hash": "c" * 64,
        "document_version_ids": list(document_version_ids),
        "source_outcomes": [
            {
                "source_id": SOURCE_ID,
                "status": "completed",
                "request_count": len(document_version_ids),
                "byte_count": sum(
                    {
                        FIRST_VERSION_ID: len(FIRST_BYTES),
                        SECOND_VERSION_ID: len(SECOND_BYTES),
                    }[version_id]
                    for version_id in document_version_ids
                ),
            }
        ],
    }


def _commit_snapshot(database_url: str, payload: Mapping[str, object]) -> Mapping[str, object]:
    with psycopg.connect(database_url) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        return _call(connection, "commit_corpus_snapshot", payload)


def _expect_snapshot_rejected(database_url: str, payload: Mapping[str, object]) -> None:
    with psycopg.connect(database_url) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        with pytest.raises(psycopg.Error):
            _call(connection, "commit_corpus_snapshot", payload)
        connection.rollback()


@pytest.mark.integration
def test_snapshot_identity_is_immutable_and_forms_one_closed_predecessor_chain() -> None:
    with _isolated_database() as database_url:
        _seed_documents(database_url)
        genesis_payload = _snapshot(
            predecessor_snapshot_id=None,
            captured_at="2026-09-10T12:00:00Z",
            manifest_digest="a" * 64,
            document_version_ids=(FIRST_VERSION_ID, SECOND_VERSION_ID),
        )
        genesis = _commit_snapshot(database_url, genesis_payload)
        repeated_payload = dict(genesis_payload)
        repeated_payload["document_version_ids"] = [SECOND_VERSION_ID, FIRST_VERSION_ID]
        repeated = _commit_snapshot(database_url, repeated_payload)

        genesis_id = genesis["snapshot_id"]
        assert genesis["status"] == repeated["status"] == "closed"
        assert isinstance(genesis_id, str) and _DIGEST.fullmatch(genesis_id)
        assert repeated["snapshot_id"] == genesis_id
        assert repeated["semantic_digest"] == genesis["semantic_digest"]

        successor_payload = _snapshot(
            predecessor_snapshot_id=genesis_id,
            captured_at="2026-09-11T12:00:00Z",
            manifest_digest="b" * 64,
            document_version_ids=(SECOND_VERSION_ID,),
        )
        successor = _commit_snapshot(database_url, successor_payload)
        successor_id = successor["snapshot_id"]
        assert isinstance(successor_id, str) and _DIGEST.fullmatch(successor_id)
        assert successor_id != genesis_id

        with psycopg.connect(database_url) as connection:
            rows = connection.execute(
                """
                SELECT snapshot_id, predecessor_snapshot_id, state
                  FROM public.corpus_snapshots
                 ORDER BY captured_at
                """
            ).fetchall()
        assert rows == [(genesis_id, None, "closed"), (successor_id, genesis_id, "closed")]

        later_genesis = _snapshot(
            predecessor_snapshot_id=None,
            captured_at="2026-09-12T12:00:00Z",
            manifest_digest="d" * 64,
            document_version_ids=(SECOND_VERSION_ID,),
        )
        _expect_snapshot_rejected(database_url, later_genesis)
        orphan = _snapshot(
            predecessor_snapshot_id="f" * 64,
            captured_at="2026-09-12T12:00:00Z",
            manifest_digest="e" * 64,
            document_version_ids=(SECOND_VERSION_ID,),
        )
        _expect_snapshot_rejected(database_url, orphan)

        with psycopg.connect(database_url) as connection:
            with pytest.raises(psycopg.Error):
                connection.execute(
                    "UPDATE public.corpus_snapshots SET manifest_digest = %s WHERE snapshot_id = %s",
                    ("9" * 64, successor_id),
                )
            connection.rollback()
            with pytest.raises(psycopg.Error):
                connection.execute(
                    "DELETE FROM public.corpus_snapshots WHERE snapshot_id = %s", (successor_id,)
                )
            connection.rollback()
            remaining = connection.execute("SELECT count(*) FROM public.corpus_snapshots").fetchone()
        assert remaining == (2,)
