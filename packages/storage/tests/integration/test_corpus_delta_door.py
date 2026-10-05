"""`commit_corpus_delta`: superseding and retiring the curated corpus, bitemporally.

GLO-034's three operations carry three evidence bars, and the two that a seeding door cannot
express are the ones this covers. The load-bearing case is the last one: a fact may only be
retired by a *newly retained version of the very document that carried it*, so a fetch that
failed — which retains nothing — cannot reach the retirement path at all.
"""

from __future__ import annotations

import hashlib
import importlib
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any, cast
from uuid import NAMESPACE_URL, uuid4, uuid5

import psycopg
import pytest
from nodetrust_sources.registry import CANONICAL_SOURCES
from psycopg import Connection, sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

storage = importlib.import_module("nodetrust_storage")

GLEIF_SOURCE = "f1459b3a-e997-58b1-8803-18d1abc3272e"
DOCUMENT_ID = str(uuid5(NAMESPACE_URL, "corpus-delta-door:document"))
SUBJECT_ID = str(uuid5(NAMESPACE_URL, "corpus-delta-door:subject"))
OBJECT_ID = str(uuid5(NAMESPACE_URL, "corpus-delta-door:object"))
FACT_ID = str(uuid5(NAMESPACE_URL, "corpus-delta-door:fact"))
PREDICATE = "DIRECT_PARENT_OF"

SEEDED_AT = "2026-09-10T09:00:00Z"
REFRESHED_AT = "2026-09-11T09:00:00Z"

RETAINED_BYTES = b'{"data":{"id":"L1","direct-parent":"L2"}}'
REPLACING_BYTES = b'{"data":{"id":"L1"}}'


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _version_id(payload: bytes) -> str:
    return str(uuid5(NAMESPACE_URL, f"nodetrust:document-version:{_digest(payload)}"))


def _evidence_id(key: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"nodetrust:evidence:{key}"))


@contextmanager
def _isolated_database() -> Iterator[str]:
    base_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if base_url is None:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for PostgreSQL integration tests")
    admin_url = make_conninfo(base_url, dbname="postgres")
    database_name = f"nodetrust_delta_{uuid4().hex}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))
    isolated_url = make_conninfo(base_url, dbname=database_name)
    try:
        with psycopg.connect(isolated_url, autocommit=True) as bootstrap:
            cast(Any, storage).apply_migrations(bootstrap)
        yield isolated_url
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database_name))
            )


def _document(payload: bytes, fetched_at: str) -> dict[str, object]:
    return {
        "document_version_id": _version_id(payload),
        "document_id": DOCUMENT_ID,
        "source_id": GLEIF_SOURCE,
        "url": "https://api.gleif.org/api/v1/lei-records/L1",
        "sha256": _digest(payload),
        "blob_path": f"corpus/{_digest(payload)}",
        "fetched_at": fetched_at,
        "retrieval_method": "gleif-rest-json",
        "record": {"url": "https://api.gleif.org/api/v1/lei-records/L1"},
    }


def _span(payload: bytes, key: str, text: str) -> dict[str, object]:
    return {
        "evidence_id": _evidence_id(key),
        "document_version_id": _version_id(payload),
        "source_id": GLEIF_SOURCE,
        "start": 0,
        "end": len(payload),
        "quoted_text": text,
        "script": "Latn",
        "language": None,
        "independence_group": "gleif:L1",
        "method": "gleif-json-pointer-v1",
    }


def _seed_batch() -> dict[str, object]:
    return {
        "sources": [dict(record) for record in CANONICAL_SOURCES],
        "documents": [_document(RETAINED_BYTES, SEEDED_AT)],
        "entities": [
            {"entity_id": SUBJECT_ID, "type": "Company", "identity_state": "resolved",
             "created_from": SEEDED_AT},
            {"entity_id": OBJECT_ID, "type": "Company", "identity_state": "placeholder",
             "created_from": SEEDED_AT},
        ],
        "evidence": [_span(RETAINED_BYTES, "retained", RETAINED_BYTES.decode())],
        "aliases": [],
        "facts": [
            {
                "fact_id": FACT_ID,
                "subject_id": SUBJECT_ID,
                "predicate": PREDICATE,
                "object_id": OBJECT_ID,
                "evidence_id": _evidence_id("retained"),
                "valid_from": None,
                "percentage": None,
                "percentage_unknown_reason": "GLEIF publishes no ownership percentage.",
                "qualifiers": {},
                "recorded_from": SEEDED_AT,
                "policy_version": "gleif-structured-v1",
                "extractor_version": "gleif-json-pointer-v1",
                "claim_key": FACT_ID,
                "artifact_digest": FACT_ID,
            }
        ],
    }


def _replacing_batch() -> dict[str, object]:
    """What `corpus refresh` retains: a second version of the same document."""

    return {
        "sources": [],
        "documents": [_document(REPLACING_BYTES, REFRESHED_AT)],
        "entities": [],
        "evidence": [_span(REPLACING_BYTES, "replacing", REPLACING_BYTES.decode())],
        "aliases": [],
        "facts": [],
    }


def _retire_batch(*, evidence_key: str, payload: bytes) -> dict[str, object]:
    return {
        "recorded_from": REFRESHED_AT,
        "supersede": [],
        "retire": [
            {
                "fact_id": FACT_ID,
                "evidence_id": _evidence_id(evidence_key),
                "kind": "register_record_replacement",
                "cause": "effective",
                "coverage": "A GLEIF LEI record is the register's complete current statement.",
                "note": "the re-fetched record no longer publishes the parent relationship",
            }
        ],
        "absence": [
            {
                "observation_id": str(uuid5(NAMESPACE_URL, f"observation:{evidence_key}")),
                "prior_fact_id": FACT_ID,
                "entity_id": SUBJECT_ID,
                "predicate": PREDICATE,
                "observed_at": REFRESHED_AT,
                "source_id": GLEIF_SOURCE,
                "document_version_id": _version_id(payload),
                "coverage": "A GLEIF LEI record is the register's complete current statement.",
                "note": "looked and did not find",
            }
        ],
    }


def _supersede_batch(delta_key: str) -> dict[str, object]:
    return {
        "recorded_from": REFRESHED_AT,
        "supersede": [
            {
                "fact_id": FACT_ID,
                "delta_key": delta_key,
                "evidence_id": _evidence_id("replacing"),
                "cause": "effective",
                "valid_from": None,
                "percentage": "51",
                "qualifiers": {"share_class": "ordinary"},
                "policy_version": "gleif-structured-v1",
                "extractor_version": "gleif-json-pointer-v2",
            }
        ],
        "retire": [],
        "absence": [],
    }


@contextmanager
def _committer(database_url: str) -> Iterator[Connection[Any]]:
    with psycopg.connect(database_url) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        yield connection
        connection.commit()


def _call(connection: Connection[Any], door: str, payload: Mapping[str, object]) -> Mapping[str, Any]:
    row = connection.execute(
        sql.SQL("SELECT {}(%s::jsonb)").format(sql.Identifier("public", door)), (Jsonb(payload),)
    ).fetchone()
    assert row is not None
    return cast(Mapping[str, Any], row[0])


def _versions(connection: Connection[Any]) -> list[tuple[Any, ...]]:
    return [
        tuple(row)
        for row in connection.execute(
            """
            SELECT version_no, status, recorded_from, recorded_to, retirement_evidence_id,
                   extractor_version, percentage, qualifiers, record ->> 'change_op'
              FROM public.fact_versions WHERE fact_id = %s ORDER BY version_no
            """,
            (FACT_ID,),
        ).fetchall()
    ]


@contextmanager
def _seeded() -> Iterator[str]:
    with _isolated_database() as database_url:
        with _committer(database_url) as connection:
            _call(connection, "commit_corpus_batch", _seed_batch())
        yield database_url


@pytest.mark.integration
def test_a_replaced_register_record_retires_the_fact_bitemporally() -> None:
    with _seeded() as database_url:
        with _committer(database_url) as connection:
            _call(connection, "commit_corpus_batch", _replacing_batch())
            result = _call(
                connection, "commit_corpus_delta",
                _retire_batch(evidence_key="replacing", payload=REPLACING_BYTES),
            )
            assert result["retired"] == 1
            assert result["absence_observations"] == 1

        with psycopg.connect(database_url) as reader:
            versions = _versions(reader)
            assert len(versions) == 2
            prior, successor = versions
            # The prior belief is closed exactly where the new one opens: no gap, no overlap.
            assert prior[3] is not None
            assert prior[3] == successor[2]
            assert successor[1] == "retired"
            assert successor[3] is None
            # The retirement cites the replacing document version, not the one it replaced.
            assert str(successor[4]) == _evidence_id("replacing")
            assert successor[8] == "retire"
            observations = reader.execute(
                "SELECT count(*) FROM public.absence_observations WHERE prior_fact_id = %s",
                (FACT_ID,),
            ).fetchone()
            assert observations is not None and observations[0] == 1


@pytest.mark.integration
def test_retiring_twice_changes_nothing() -> None:
    with _seeded() as database_url:
        with _committer(database_url) as connection:
            _call(connection, "commit_corpus_batch", _replacing_batch())
            _call(connection, "commit_corpus_delta",
                  _retire_batch(evidence_key="replacing", payload=REPLACING_BYTES))
        with _committer(database_url) as connection:
            repeat = _call(connection, "commit_corpus_delta",
                           _retire_batch(evidence_key="replacing", payload=REPLACING_BYTES))
            assert repeat["retired"] == 0
            assert repeat["skipped"] == 1
            assert repeat["absence_observations"] == 0
        with psycopg.connect(database_url) as reader:
            assert len(_versions(reader)) == 2


@pytest.mark.integration
def test_a_failed_refetch_cannot_retire_anything() -> None:
    """No new document version exists, so the only citable span is the one we already had."""

    with _seeded() as database_url:
        with pytest.raises(psycopg.errors.CheckViolation) as failure:
            with _committer(database_url) as connection:
                _call(connection, "commit_corpus_delta",
                      _retire_batch(evidence_key="retained", payload=RETAINED_BYTES))
        assert "positive evidence" in str(failure.value)
        with psycopg.connect(database_url) as reader:
            versions = _versions(reader)
            assert len(versions) == 1
            assert versions[0][1] == "accepted"
            assert versions[0][3] is None


@pytest.mark.integration
def test_an_attribute_change_supersedes_rather_than_mutating() -> None:
    with _seeded() as database_url:
        with _committer(database_url) as connection:
            _call(connection, "commit_corpus_batch", _replacing_batch())
            result = _call(connection, "commit_corpus_delta", _supersede_batch("delta-key-1"))
            assert result["superseded"] == 1
        with psycopg.connect(database_url) as reader:
            versions = _versions(reader)
            assert len(versions) == 2
            prior, successor = versions
            assert prior[1] == "superseded"
            assert prior[3] == successor[2]
            assert prior[5] == "gleif-json-pointer-v1"
            assert successor[1] == "accepted"
            assert successor[3] is None
            # DOM-003: the extractor version travels with the version, so a reader can tell
            # "the source changed" from "our interpretation changed".
            assert successor[5] == "gleif-json-pointer-v2"
            assert successor[6] == 51
            assert successor[7] == {"share_class": "ordinary"}
            assert successor[8] == "supersede"


@pytest.mark.integration
def test_superseding_twice_with_the_same_delta_key_changes_nothing() -> None:
    with _seeded() as database_url:
        with _committer(database_url) as connection:
            _call(connection, "commit_corpus_batch", _replacing_batch())
            _call(connection, "commit_corpus_delta", _supersede_batch("delta-key-1"))
        with _committer(database_url) as connection:
            repeat = _call(connection, "commit_corpus_delta", _supersede_batch("delta-key-1"))
            assert repeat["superseded"] == 0
            assert repeat["skipped"] == 1
        with psycopg.connect(database_url) as reader:
            versions = _versions(reader)
            assert len(versions) == 2
            assert versions[0][3] == versions[1][2]


@pytest.mark.integration
def test_a_delta_batch_must_declare_when_it_was_recorded() -> None:
    with _seeded() as database_url:
        with pytest.raises(psycopg.errors.CheckViolation):
            with _committer(database_url) as connection:
                _call(connection, "commit_corpus_delta", {"supersede": [], "retire": []})
