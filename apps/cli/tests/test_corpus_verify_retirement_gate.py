"""Gate 11: nothing was retired without positive evidence, and no belief period dead-ends.

The two failures this catches are the ones that would make the delta metric a lie: a fact
retired because a fetch failed, and a belief period closed with nothing opened after it — a
fact that silently stops existing without ever being retired.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast
from uuid import NAMESPACE_URL, uuid4, uuid5

import psycopg
import pytest
from nodetrust_cli.corpus_verify import retirement_integrity_gate
from nodetrust_sources.registry import CANONICAL_SOURCES
from nodetrust_storage import apply_migrations
from psycopg import Connection, sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

GLEIF_SOURCE = "f1459b3a-e997-58b1-8803-18d1abc3272e"
DOCUMENT_ID = str(uuid5(NAMESPACE_URL, "gate11:document"))
SUBJECT_ID = str(uuid5(NAMESPACE_URL, "gate11:subject"))
OBJECT_ID = str(uuid5(NAMESPACE_URL, "gate11:object"))
FACT_ID = str(uuid5(NAMESPACE_URL, "gate11:fact"))
RETAINED = b'{"data":{"id":"L1","direct-parent":"L2"}}'
REPLACING = b'{"data":{"id":"L1"}}'


def _uid(kind: str, key: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"nodetrust:{kind}:{key}"))


def _version(payload: bytes) -> str:
    return _uid("document-version", hashlib.sha256(payload).hexdigest())


@contextmanager
def _database() -> Iterator[str]:
    base_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if base_url is None:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for PostgreSQL integration tests")
    admin_url = make_conninfo(base_url, dbname="postgres")
    name = f"nodetrust_gate11_{uuid4().hex}"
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


def _document(payload: bytes, fetched_at: str) -> dict[str, object]:
    digest = hashlib.sha256(payload).hexdigest()
    return {
        "document_version_id": _version(payload), "document_id": DOCUMENT_ID,
        "source_id": GLEIF_SOURCE, "url": "https://api.gleif.org/api/v1/lei-records/L1",
        "sha256": digest, "blob_path": f"corpus/{digest}", "fetched_at": fetched_at,
        "retrieval_method": "gleif-rest-json", "record": {},
    }


def _span(payload: bytes, key: str) -> dict[str, object]:
    return {
        "evidence_id": _uid("evidence", key), "document_version_id": _version(payload),
        "source_id": GLEIF_SOURCE, "start": 0, "end": len(payload),
        "quoted_text": payload.decode(), "script": "Latn", "language": None,
        "independence_group": "gleif:L1", "method": "gleif-json-pointer-v1",
    }


def _call(connection: Connection[Any], door: str, payload: dict[str, object]) -> None:
    connection.execute(
        sql.SQL("SELECT {}(%s::jsonb)").format(sql.Identifier("public", door)), (Jsonb(payload),)
    ).fetchone()


def _retire(url: str) -> None:
    with psycopg.connect(url) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        _call(connection, "commit_corpus_batch", {
            "sources": [dict(record) for record in CANONICAL_SOURCES],
            "documents": [_document(RETAINED, "2026-09-10T09:00:00Z")],
            "entities": [
                {"entity_id": SUBJECT_ID, "type": "Company", "created_from": "2026-09-10T09:00:00Z"},
                {"entity_id": OBJECT_ID, "type": "Company", "created_from": "2026-09-10T09:00:00Z"},
            ],
            "evidence": [_span(RETAINED, "retained")],
            "aliases": [],
            "facts": [{
                "fact_id": FACT_ID, "subject_id": SUBJECT_ID, "predicate": "DIRECT_PARENT_OF",
                "object_id": OBJECT_ID, "evidence_id": _uid("evidence", "retained"),
                "valid_from": None, "percentage": None,
                "percentage_unknown_reason": "GLEIF publishes no percentage.", "qualifiers": {},
                "recorded_from": "2026-09-10T09:00:00Z", "policy_version": "gleif-structured-v1",
                "extractor_version": "gleif-json-pointer-v1", "claim_key": FACT_ID,
                "artifact_digest": FACT_ID,
            }],
        })
        _call(connection, "commit_corpus_batch", {
            "sources": [], "documents": [_document(REPLACING, "2026-09-11T09:00:00Z")],
            "entities": [], "evidence": [_span(REPLACING, "replacing")], "aliases": [], "facts": [],
        })
        _call(connection, "commit_corpus_delta", {
            "recorded_from": "2026-09-11T09:00:00Z", "supersede": [],
            "retire": [{
                "fact_id": FACT_ID, "evidence_id": _uid("evidence", "replacing"),
                "kind": "register_record_replacement", "cause": "effective",
                "coverage": "complete register record", "note": "no longer published",
            }],
            "absence": [{
                "observation_id": str(uuid5(NAMESPACE_URL, "gate11:observation")),
                "prior_fact_id": FACT_ID, "entity_id": SUBJECT_ID,
                "predicate": "DIRECT_PARENT_OF", "observed_at": "2026-09-11T09:00:00Z",
                "source_id": GLEIF_SOURCE, "document_version_id": _version(REPLACING),
                "coverage": "complete register record", "note": "looked and did not find",
            }],
        })
        connection.commit()


@pytest.mark.integration
def test_a_properly_evidenced_retirement_passes_the_gate() -> None:
    with _database() as url:
        _retire(url)
        with psycopg.connect(url) as reader:
            gate = retirement_integrity_gate(reader)
        assert gate.number == 11
        assert gate.passed, gate.detail


@pytest.mark.integration
def test_a_retirement_evidenced_by_the_document_it_replaced_fails_the_gate() -> None:
    """The commit door refuses this, so the gate is asserted against a hand-forged row."""

    with _database() as url:
        _retire(url)
        with psycopg.connect(url, autocommit=True) as forger:
            forger.execute(
                "UPDATE public.fact_versions SET retirement_evidence_id = %s "
                "WHERE fact_id = %s AND status = 'retired'",
                (_uid("evidence", "retained"), FACT_ID),
            )
        with psycopg.connect(url) as reader:
            gate = retirement_integrity_gate(reader)
        assert not gate.passed
        assert "positive evidence" in gate.detail


@pytest.mark.integration
def test_a_closed_belief_period_without_a_successor_fails_the_gate() -> None:
    with _database() as url:
        _retire(url)
        with psycopg.connect(url, autocommit=True) as forger:
            forger.execute(
                "DELETE FROM public.fact_evidence WHERE fact_id = %s AND version_no = 2", (FACT_ID,)
            )
            forger.execute(
                "DELETE FROM public.fact_versions WHERE fact_id = %s AND version_no = 2", (FACT_ID,)
            )
        with psycopg.connect(url) as reader:
            gate = retirement_integrity_gate(reader)
        assert not gate.passed
        assert "successor" in gate.detail


@pytest.mark.integration
def test_an_untouched_corpus_passes_the_gate_vacuously() -> None:
    with _database() as url:
        with psycopg.connect(url) as reader:
            gate = retirement_integrity_gate(cast(Any, reader))
        assert gate.passed
