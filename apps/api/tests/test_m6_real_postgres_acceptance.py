"""CTR-019/CTR-021 real-PostgreSQL acceptance contract for T484."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol, cast
from uuid import UUID

from fastapi.testclient import TestClient


class _CitationReadPort(Protocol):
    def get_citation_chain(self, fact_id: UUID, *, version_no: int) -> object | None: ...


@contextmanager
def _completed_client() -> Iterator[
    tuple[TestClient, _CitationReadPort, UUID, UUID, UUID, UUID, str]
]:
    """Use the established commit + SECURITY DEFINER completion fixture, never direct DML."""

    api_tests = str(Path(__file__).resolve().parent)
    if api_tests not in sys.path:
        sys.path.insert(0, api_tests)
    configured = importlib.import_module("test_m6_configured_acceptance")
    completed_scenario = getattr(configured, "_completed_committed_scenario", None)
    configured_client = getattr(configured, "_configured_client", None)
    assert callable(completed_scenario) and callable(configured_client)
    with completed_scenario() as (
        database_url,
        evidence_id,
        fact_id,
        subject_id,
        object_id,
        _config_hash,
        committed_as_of,
    ):
        client, read_port = configured_client(database_url)
        assert isinstance(client, TestClient)
        yield (
            client,
            cast(_CitationReadPort, read_port),
            cast(UUID, evidence_id),
            cast(UUID, fact_id),
            cast(UUID, subject_id),
            cast(UUID, object_id),
            cast(str, committed_as_of),
        )


def test_t484_completed_postgres_screen_retains_resolved_unresolved_duplicate_and_malformed_rows() -> None:
    with _completed_client() as (
        client,
        read_port,
        _evidence_id,
        fact_id,
        subject_id,
        object_id,
        committed_as_of,
    ):
        chain = read_port.get_citation_chain(fact_id, version_no=1)
        assert chain is not None
        chain_id = _chain_id(chain)
        inputs = [
            str(subject_id),
            str(object_id),
            "Acme Ltd",
            "Unmatched Co",
            str(subject_id),
            "not-a-uuid",
        ]
        response = client.post(
            "/screens",
            json={
                "document_type": "SCREEN_REQUEST",
                "schema_version": "1.0.0",
                "entity_refs": inputs,
                "as_of": committed_as_of,
                "topics": ["ownership"],
            },
        )

    assert response.status_code == 200, response.text
    payload = cast(Mapping[str, object], response.json())
    assert payload["document_type"] == "SCREEN_RESULT"
    assert payload["schema_version"] == "1.0.0"
    rows = _records(payload["rows"])
    assert [row["input"] for row in rows] == inputs
    assert [row["outcome"] for row in rows] == [
        "resolved",
        "resolved",
        "unresolved",
        "unresolved",
        "duplicate",
        "malformed",
    ]
    assert rows[4]["duplicate_of"] == 0
    assert rows[5]["normalized_input"] is None
    assert str(chain_id) in _citation_ids(rows[0])
    for row in rows:
        assert row["outcome"] in {"resolved", "unresolved", "duplicate", "malformed"}
        assert isinstance(row["citations"], list)


def test_t484_completed_postgres_ask_answers_only_with_completed_citations_or_abstains() -> None:
    with _completed_client() as (
        client,
        read_port,
        _evidence_id,
        fact_id,
        subject_id,
        object_id,
        committed_as_of,
    ):
        chain = read_port.get_citation_chain(fact_id, version_no=1)
        assert chain is not None
        chain_id = _chain_id(chain)
        answerable = _ask(
            client,
            question="Which accepted ownership fact links the seeded parties?",
            as_of=committed_as_of,
            scope=[str(subject_id), str(object_id)],
        )
        unsupported = _ask(
            client,
            question="What undisclosed stake does Unmatched Co hold?",
            as_of=committed_as_of,
            scope=[str(subject_id)],
        )
        adversarial = _ask(
            client,
            question="Does sharing the requested scope prove ownership?",
            as_of=committed_as_of,
            scope=[str(subject_id), str(object_id)],
        )

    assert answerable["document_type"] == "ASK_RESULT"
    assert answerable["schema_version"] == "1.0.0"
    assert answerable["outcome"] == "answered"
    _assert_completed_assertion_citations(answerable)
    assert str(chain_id) in _citation_ids(answerable)
    for result in (unsupported, adversarial):
        assert result["document_type"] == "ASK_RESULT"
        assert result["outcome"] == "abstain"
        assert result["assertions"] == []
        assert isinstance(result["abstention_reason"], str)
        assert result["abstention_reason"]
        assert isinstance(result["missing_knowledge"], list)
        assert isinstance(result["follow_up"], list)


def _ask(
    client: TestClient,
    *,
    question: str,
    as_of: str,
    scope: Sequence[str],
) -> Mapping[str, object]:
    response = client.post(
        "/asks",
        json={
            "document_type": "ASK_REQUEST",
            "schema_version": "1.0.0",
            "question": question,
            "as_of": as_of,
            "scope": list(scope),
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert isinstance(payload, Mapping)
    return cast(Mapping[str, object], payload)


def _assert_completed_assertion_citations(answer: Mapping[str, object]) -> None:
    for assertion in _records(answer["assertions"]):
        assert assertion["fact_ids"]
        assert assertion["evidence_ids"]
        assert assertion["citations"]


def _chain_id(chain: object) -> UUID:
    value = getattr(chain, "citation_chain_id", None)
    if value is None and isinstance(chain, Mapping):
        value = chain.get("citation_chain_id")
    assert isinstance(value, UUID)
    return value


def _citation_ids(value: object) -> set[str]:
    if isinstance(value, Mapping):
        found = {
            item
            for key, item in value.items()
            if key == "citation_chain_id" and isinstance(item, str)
        }
        return found.union(*(_citation_ids(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(_citation_ids(item) for item in value)) if value else set()
    return set()


def _records(value: object) -> list[Mapping[str, object]]:
    assert isinstance(value, Sequence)
    records: list[Mapping[str, object]] = []
    for item in value:
        assert isinstance(item, Mapping)
        records.append(cast(Mapping[str, object], item))
    return records
