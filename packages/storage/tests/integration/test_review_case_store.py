"""CTR-012 ReviewCase (Slice 1): a table, a Committer-only write door, an API-role read.

DOM-002 says a vague relation's "correct output is a ReviewCase, not a vague edge". The contract
has existed since `001` with no table and no producer. This proves the write door commits a
closed CTR-012 instance, refuses one that names an entity or evidence span never retained,
serves it back through the API role, and that an open `ambiguous_identity` case makes its
candidate entity's designation status `unresolved_candidate` rather than silent `none`.
"""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

import psycopg
import pytest
from psycopg import Connection, sql
from psycopg.types.json import Jsonb

corpus_door = importlib.import_module(
    "packages.storage.tests.integration.test_corpus_delta_door"
)

RUN_ID = str(uuid5(NAMESPACE_URL, "review-case-store:run"))


def _case(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "review_case_id": str(uuid5(NAMESPACE_URL, "review-case-store:case")),
        "schema_version": "1.0.0",
        "case_type": "ambiguous_identity",
        "status": "open",
        "subject_refs": [corpus_door.OBJECT_ID],
        "candidate_refs": [corpus_door.SUBJECT_ID],
        "evidence_ids": [str(uuid5(NAMESPACE_URL, "nodetrust:evidence:retained"))],
        "reason": "Name overlap only. No shared stable identifier confirms identity.",
        "created_at": "2026-09-11T00:00:00Z",
        "run_id": RUN_ID,
        "metadata": {"label": "Acme Holdings", "authority": "OFAC", "programme": "SDN"},
    }
    value.update(overrides)
    return value


@contextmanager
def _api_connection(database_url: str) -> Iterator[Connection[Any]]:
    with psycopg.connect(database_url) as connection:
        connection.execute(
            sql.SQL("SET SESSION AUTHORIZATION {}").format(sql.Identifier("nodetrust_api"))
        )
        yield connection


@pytest.mark.integration
def test_a_well_formed_case_commits_and_is_idempotent() -> None:
    with corpus_door._isolated_database() as database_url:
        with corpus_door._committer(database_url) as connection:
            corpus_door._call(connection, "commit_corpus_batch", corpus_door._seed_batch())
            first = corpus_door._call(connection, "commit_review_cases", {"cases": [_case()]})
            second = corpus_door._call(connection, "commit_review_cases", {"cases": [_case()]})
        assert first == {"inserted": 1, "skipped": 0}
        assert second == {"inserted": 0, "skipped": 1}

        with _api_connection(database_url) as reader:
            rows = reader.execute(
                "SELECT case_type, status, metadata FROM public.api_review_cases"
            ).fetchall()
        assert rows == [
            (
                "ambiguous_identity",
                "open",
                {"label": "Acme Holdings", "authority": "OFAC", "programme": "SDN"},
            )
        ]


@pytest.mark.integration
def test_a_case_naming_an_unretained_entity_is_refused() -> None:
    with corpus_door._seeded() as database_url:
        with pytest.raises(psycopg.Error, match="never retained"):
            with corpus_door._committer(database_url) as connection:
                corpus_door._call(
                    connection,
                    "commit_review_cases",
                    {"cases": [_case(candidate_refs=[str(uuid4())])]},
                )


@pytest.mark.integration
def test_a_case_citing_unretained_evidence_is_refused() -> None:
    with corpus_door._seeded() as database_url:
        with pytest.raises(psycopg.Error, match="never retained"):
            with corpus_door._committer(database_url) as connection:
                corpus_door._call(
                    connection,
                    "commit_review_cases",
                    {"cases": [_case(evidence_ids=[str(uuid4())])]},
                )


@pytest.mark.integration
def test_a_case_missing_a_required_field_is_refused() -> None:
    incomplete = _case()
    del incomplete["reason"]
    with corpus_door._seeded() as database_url:
        with pytest.raises(psycopg.Error, match="required CTR-012 field"):
            with corpus_door._committer(database_url) as connection:
                corpus_door._call(connection, "commit_review_cases", {"cases": [incomplete]})


@pytest.mark.integration
def test_nodetrust_api_cannot_write_a_review_case() -> None:
    with corpus_door._seeded() as database_url:
        with pytest.raises(psycopg.Error, match="permission denied"):
            with _api_connection(database_url) as reader:
                reader.execute(
                    "SELECT public.commit_review_cases(%s::jsonb)",
                    (Jsonb({"cases": [_case()]}),),
                )


@pytest.mark.integration
def test_an_open_ambiguous_identity_case_makes_the_candidate_unresolved() -> None:
    with corpus_door._seeded() as database_url:
        with corpus_door._committer(database_url) as connection:
            corpus_door._call(connection, "commit_review_cases", {"cases": [_case()]})

        with _api_connection(database_url) as reader:
            status = reader.execute(
                "SELECT designation_status FROM public.api_entity_designation WHERE entity_id = %s",
                (corpus_door.SUBJECT_ID,),
            ).fetchone()
        assert status is not None
        assert status[0] == "unresolved_candidate"


@pytest.mark.integration
def test_a_resolved_case_no_longer_marks_its_candidate_unresolved() -> None:
    with corpus_door._seeded() as database_url:
        with corpus_door._committer(database_url) as connection:
            corpus_door._call(
                connection, "commit_review_cases", {"cases": [_case(status="resolved")]}
            )

        with _api_connection(database_url) as reader:
            status = reader.execute(
                "SELECT designation_status FROM public.api_entity_designation WHERE entity_id = %s",
                (corpus_door.SUBJECT_ID,),
            ).fetchone()
        assert status is not None
        assert status[0] == "none"
