"""T480 configured authoritative acceptance contract for the M6 query surface."""

from __future__ import annotations

import importlib
import json
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import sql

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_API_ROLE = "nodetrust_api"


class _NoRunSubmissionPort:
    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"acceptance query attempted run submission: {name}")


class _CitationReadPort:
    def get_citation_chain(self, fact_id: UUID, *, version_no: int) -> object | None: ...


@contextmanager
def _completed_committed_scenario() -> Iterator[
    tuple[str, UUID, UUID, UUID, UUID, str, str]
]:
    """Use the established public commit + SECURITY DEFINER completion fixture."""

    integration_tests = _REPOSITORY_ROOT / "packages" / "storage" / "tests" / "integration"
    if str(_REPOSITORY_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPOSITORY_ROOT))
    if str(integration_tests) not in sys.path:
        sys.path.insert(0, str(integration_tests))
    fixture = importlib.import_module("test_completed_run_citation_projection")
    checkpointing_scenario = getattr(fixture, "_checkpointing_scenario", None)
    complete = getattr(fixture, "_complete", None)
    read_fixture = getattr(fixture, "read_fixture", None)
    assert callable(checkpointing_scenario) and callable(complete)
    assert read_fixture is not None
    with checkpointing_scenario() as scenario:
        complete(scenario.database_url, scenario.checkpoint)
        checkpoint = cast(Mapping[str, object], scenario.checkpoint)
        world_clock = checkpoint.get("world_clock")
        assert isinstance(world_clock, Mapping)
        committed_config_hash = checkpoint.get("config_hash")
        committed_as_of = world_clock.get("as_of")
        assert isinstance(committed_config_hash, str) and len(committed_config_hash) == 64
        assert isinstance(committed_as_of, str)
        identifiers = (
            getattr(read_fixture, "ACCEPTED_EVIDENCE_ID", None),
            getattr(read_fixture, "FACT_ID", None),
            getattr(read_fixture, "SUBJECT_ID", None),
            getattr(read_fixture, "OBJECT_ID", None),
        )
        assert all(isinstance(identifier, UUID) for identifier in identifiers)
        yield (
            scenario.database_url,
            cast(UUID, identifiers[0]),
            cast(UUID, identifiers[1]),
            cast(UUID, identifiers[2]),
            cast(UUID, identifiers[3]),
            committed_config_hash,
            committed_as_of,
        )


def _api_connector(dsn: str, **kwargs: object) -> psycopg.Connection[Any]:
    connection = psycopg.connect(dsn, **cast(Any, kwargs))
    connection.execute(sql.SQL("SET SESSION AUTHORIZATION {}").format(sql.Identifier(_API_ROLE)))
    return connection


def _configured_client(database_url: str) -> tuple[TestClient, _CitationReadPort]:
    create_api_read_port = getattr(
        importlib.import_module("nodetrust_storage"), "create_api_read_port", None
    )
    assert callable(create_api_read_port), "acceptance read boundary must be public"
    storage_read_port = create_api_read_port(database_url, connector=_api_connector)
    runtime = importlib.import_module("nodetrust_api.runtime")
    ports_type = getattr(runtime, "PostgresAcceptedKnowledgePorts", None)
    assert isinstance(ports_type, type)
    ports = ports_type(
        storage_read_port=storage_read_port,
        run_submission_port=_NoRunSubmissionPort(),
    )
    main = importlib.import_module("nodetrust_api.main")
    create_app = getattr(main, "create_app", None)
    assert callable(create_app)
    return TestClient(cast(FastAPI, create_app(ports))), cast(_CitationReadPort, storage_read_port)


def _chain_id(chain: object) -> UUID:
    value = getattr(chain, "citation_chain_id", None)
    if value is None and isinstance(chain, Mapping):
        value = chain.get("citation_chain_id")
    assert isinstance(value, UUID), "accepted fact must yield one completed CitationChain"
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


def test_configured_loopback_acceptance_uses_only_committed_postgres_knowledge() -> None:
    with _completed_committed_scenario() as (
        database_url,
        evidence_id,
        fact_id,
        subject_id,
        object_id,
        committed_config_hash,
        committed_as_of,
    ):
        assert committed_config_hash
        assert committed_as_of.endswith("Z")
        client, storage_read_port = _configured_client(database_url)
        chain = storage_read_port.get_citation_chain(fact_id, version_no=1)
        assert chain is not None, "accepted facts must expose a completed retained CitationChain"
        chain_id = _chain_id(chain)

        path = client.post(
            "/paths",
            json={
                "document_type": "PATH_REQUEST",
                "schema_version": "1.0.0",
                "source_entity_ref": str(subject_id),
                "target_entity_ref": str(object_id),
                "as_of": committed_as_of,
                "temporal_view": "belief",
            },
        )
        screen = client.post(
            "/screens",
            json={
                "document_type": "SCREEN_REQUEST",
                "schema_version": "1.0.0",
                "entity_refs": [str(subject_id)],
                "as_of": committed_as_of,
                "topics": ["ownership"],
            },
        )
        ask = client.post(
            "/asks",
            json={
                "document_type": "ASK_REQUEST",
                "schema_version": "1.0.0",
                "question": "Which accepted ownership fact links the seeded parties?",
                "as_of": committed_as_of,
                "scope": [str(subject_id), str(object_id)],
            },
        )
        audit = client.get(f"/citation-chains/{chain_id}/audit-export")

    for response in (path, screen, ask, audit):
        assert response.status_code == 200, response.text
    for response in (path, screen, ask):
        assert str(chain_id) in _citation_ids(response.json())
    assert audit.json()["citation_chain_id"] == str(chain_id)
    assert audit.json()["fact"]["fact_id"] == str(fact_id)
    assert str(evidence_id) in json.dumps(audit.json(), sort_keys=True)
