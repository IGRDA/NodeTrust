"""BEH-048 acceptance for independent world/belief workspace reads."""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from typing import Any, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid5

import psycopg

JsonObject = dict[str, Any]

storage = importlib.import_module("nodetrust_storage")
history_fixture = cast(
    "_HistoryFixture",
    importlib.import_module("packages.storage.tests.integration.test_delta_history"),
)

INITIAL_VALID_FROM = datetime.fromisoformat("2026-07-01T00:00:00+00:00")
CORRECTED_VALID_FROM = datetime.fromisoformat("2026-06-15T00:00:00+00:00")
BEFORE_CORRECTION = datetime.fromisoformat("2026-07-10T00:00:00+00:00")
AFTER_CORRECTION = datetime.fromisoformat("2026-07-21T00:00:00+00:00")
BEFORE_WORLD_VALIDITY = datetime.fromisoformat("2026-06-10T00:00:00+00:00")
SHARED_WORLD_TIME = datetime.fromisoformat("2026-07-02T00:00:00+00:00")

INITIAL_SUBJECT_LABEL = "Temporal Holdings initially reported"
CORRECTED_SUBJECT_LABEL = "Temporal Holdings corrected filing"
INITIAL_OBJECT_LABEL = "Temporal Counterparty initially reported"
CORRECTED_OBJECT_LABEL = "Temporal Counterparty corrected filing"


class _TemporalReadPort(Protocol):
    def search_entities(
        self,
        query: str,
        *,
        limit: int,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> Sequence[Mapping[str, object]]: ...

    def get_neighborhood(
        self,
        entity_id: UUID,
        *,
        depth: int,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> Mapping[str, object] | None: ...

    def get_entity_properties(
        self,
        entity_id: UUID,
        *,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> Mapping[str, object] | None: ...

    def close(self) -> None: ...


class _StorageSurface(Protocol):
    def apply_migrations(self, connection: psycopg.Connection[Any]) -> object: ...

    def commit_claimset(
        self,
        connection: psycopg.Connection[Any],
        commit_batch: JsonObject,
    ) -> JsonObject: ...

    def commit_aliases(
        self,
        connection: psycopg.Connection[Any],
        aliases: list[JsonObject],
    ) -> JsonObject: ...

    def create_api_read_port(
        self,
        dsn: str,
        *,
        connector: Callable[[str], object],
    ) -> _TemporalReadPort: ...


class _HistoryFixture(Protocol):
    FACT_ID: UUID
    SUBJECT_ID: UUID
    OBJECT_ID: UUID

    def _accepted_batch(
        self,
        *,
        run_id: UUID,
        claim_id: UUID,
        decision_id: UUID,
        evidence_id: UUID,
        document_version_id: UUID,
        document_id: UUID,
        fact_version: int,
        fact_valid_from: object,
        recorded_from: datetime,
        recorded_to: datetime | None,
        status: str,
        change_op: str,
        policy_version: str,
        extractor_version: str,
        text: str,
    ) -> JsonObject: ...

    def _isolated_database(
        self,
        surface: object,
    ) -> AbstractContextManager[str]: ...


def _surface() -> _StorageSurface:
    return cast(_StorageSurface, storage)


def _alias(
    *,
    label: str,
    entity_id: UUID,
    evidence_id: UUID,
    valid_from: datetime,
) -> JsonObject:
    return {
        "alias_id": str(uuid5(NAMESPACE_URL, f"T037 alias {label}")),
        "entity_id": str(entity_id),
        "text": label,
        "script": "Latn",
        "language": "en",
        "translit_key": None,
        "translit_ruleset_version": None,
        "alias_type": "legal_name",
        "valid_from": valid_from.date().isoformat(),
        "valid_to": None,
        "evidence_id": str(evidence_id),
    }


def _batch(label: str, *, version: int, valid_from: datetime, recorded_from: datetime) -> JsonObject:
    return history_fixture._accepted_batch(
        run_id=uuid5(NAMESPACE_URL, f"T037 run {label}"),
        claim_id=uuid5(NAMESPACE_URL, f"T037 claim {label}"),
        decision_id=uuid5(NAMESPACE_URL, f"T037 decision {label}"),
        evidence_id=uuid5(NAMESPACE_URL, f"T037 evidence {label}"),
        document_version_id=uuid5(NAMESPACE_URL, f"T037 document version {label}"),
        document_id=uuid5(NAMESPACE_URL, f"T037 document {label}"),
        fact_version=version,
        fact_valid_from=valid_from.date(),
        recorded_from=recorded_from,
        recorded_to=None,
        status="accepted",
        change_op="create" if version == 1 else "supersede",
        policy_version=f"policy-{version}",
        extractor_version=f"extractor-{version}",
        text=f"The official filing supports the {label} relationship.",
    )


@contextmanager
def _temporal_scenario() -> Iterator[tuple[str, _StorageSurface]]:
    surface = _surface()
    initial_evidence = uuid5(NAMESPACE_URL, "T037 evidence initial")
    corrected_evidence = uuid5(NAMESPACE_URL, "T037 evidence corrected")
    initial = _batch(
        "initial",
        version=1,
        valid_from=INITIAL_VALID_FROM,
        recorded_from=datetime.fromisoformat("2026-07-05T09:00:00+00:00"),
    )
    corrected = _batch(
        "corrected",
        version=2,
        valid_from=CORRECTED_VALID_FROM,
        recorded_from=datetime.fromisoformat("2026-07-20T14:30:00+00:00"),
    )
    initial_aliases = [
        _alias(
            label=INITIAL_SUBJECT_LABEL,
            entity_id=history_fixture.SUBJECT_ID,
            evidence_id=initial_evidence,
            valid_from=INITIAL_VALID_FROM,
        ),
        _alias(
            label=INITIAL_OBJECT_LABEL,
            entity_id=history_fixture.OBJECT_ID,
            evidence_id=initial_evidence,
            valid_from=INITIAL_VALID_FROM,
        ),
    ]
    corrected_aliases = [
        _alias(
            label=CORRECTED_SUBJECT_LABEL,
            entity_id=history_fixture.SUBJECT_ID,
            evidence_id=corrected_evidence,
            valid_from=CORRECTED_VALID_FROM,
        ),
        _alias(
            label=CORRECTED_OBJECT_LABEL,
            entity_id=history_fixture.OBJECT_ID,
            evidence_id=corrected_evidence,
            valid_from=CORRECTED_VALID_FROM,
        ),
    ]

    with history_fixture._isolated_database(cast(object, surface)) as database_url:
        with psycopg.connect(database_url) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            surface.commit_claimset(connection, initial)
            surface.commit_aliases(connection, initial_aliases)
            connection.commit()
            surface.commit_claimset(connection, corrected)
            surface.commit_aliases(connection, corrected_aliases)
            connection.commit()
        yield database_url, surface


def _connect_as_api(dsn: str) -> object:
    connection = psycopg.connect(dsn)
    connection.execute("SET SESSION AUTHORIZATION nodetrust_api")
    return connection


@contextmanager
def _read_port(surface: _StorageSurface, database_url: str) -> Iterator[_TemporalReadPort]:
    port = surface.create_api_read_port(database_url, connector=_connect_as_api)
    try:
        yield port
    finally:
        port.close()


def _labels(matches: Sequence[Mapping[str, object]]) -> tuple[object, ...]:
    return tuple(match["label"] for match in matches)


def _property_values(properties: Mapping[str, object]) -> tuple[object, ...]:
    rows = cast(Sequence[Mapping[str, object]], properties["properties"])
    return tuple(row["value"] for row in rows)


def _edge_versions(projection: Mapping[str, object]) -> tuple[object, ...]:
    edges = cast(Sequence[Mapping[str, object]], projection["edges"])
    return tuple(edge["version_no"] for edge in edges)


def _connection_versions(properties: Mapping[str, object]) -> tuple[object, ...]:
    rows = cast(Sequence[Mapping[str, object]], properties["connections"])
    return tuple(row["version_no"] for row in rows)


def _history_versions(properties: Mapping[str, object]) -> tuple[object, ...]:
    rows = cast(Sequence[Mapping[str, object]], properties["history"])
    return tuple(row["version_no"] for row in rows)


def test_workspace_reads_keep_world_and_belief_selectors_independent() -> None:
    with _temporal_scenario() as (database_url, surface):
        with _read_port(surface, database_url) as port:
            before_world = port.search_entities(
                "Temporal Holdings",
                limit=10,
                world_as_of=BEFORE_WORLD_VALIDITY,
                belief_as_of=AFTER_CORRECTION,
            )
            before_world_properties = port.get_entity_properties(
                history_fixture.SUBJECT_ID,
                world_as_of=BEFORE_WORLD_VALIDITY,
                belief_as_of=AFTER_CORRECTION,
            )
            before_world_graph = port.get_neighborhood(
                history_fixture.SUBJECT_ID,
                depth=1,
                world_as_of=BEFORE_WORLD_VALIDITY,
                belief_as_of=AFTER_CORRECTION,
            )

            corrected_search = port.search_entities(
                "Temporal Holdings",
                limit=10,
                world_as_of=SHARED_WORLD_TIME,
                belief_as_of=AFTER_CORRECTION,
            )
            corrected_properties = port.get_entity_properties(
                history_fixture.SUBJECT_ID,
                world_as_of=SHARED_WORLD_TIME,
                belief_as_of=AFTER_CORRECTION,
            )
            corrected_graph = port.get_neighborhood(
                history_fixture.SUBJECT_ID,
                depth=1,
                world_as_of=SHARED_WORLD_TIME,
                belief_as_of=AFTER_CORRECTION,
            )

            initial_search = port.search_entities(
                "Temporal Holdings",
                limit=10,
                world_as_of=SHARED_WORLD_TIME,
                belief_as_of=BEFORE_CORRECTION,
            )
            initial_properties = port.get_entity_properties(
                history_fixture.SUBJECT_ID,
                world_as_of=SHARED_WORLD_TIME,
                belief_as_of=BEFORE_CORRECTION,
            )
            initial_graph = port.get_neighborhood(
                history_fixture.SUBJECT_ID,
                depth=1,
                world_as_of=SHARED_WORLD_TIME,
                belief_as_of=BEFORE_CORRECTION,
            )

    # Moving world time alone exposes no not-yet-effective alias, property, or edge.
    assert tuple(before_world) == ()
    assert before_world_properties is None
    assert before_world_graph is None

    # At one fixed world time, moving belief time switches the complete projection and
    # never leaks the later correction into the earlier belief.
    assert _labels(initial_search) == (INITIAL_SUBJECT_LABEL,)
    assert initial_properties is not None
    assert _property_values(initial_properties) == (INITIAL_SUBJECT_LABEL,)
    assert _connection_versions(initial_properties) == (1,)
    assert _history_versions(initial_properties) == (1,)
    assert initial_graph is not None
    assert _edge_versions(initial_graph) == (1,)

    assert _labels(corrected_search) == (CORRECTED_SUBJECT_LABEL,)
    assert corrected_properties is not None
    assert _property_values(corrected_properties) == (CORRECTED_SUBJECT_LABEL,)
    assert _connection_versions(corrected_properties) == (2,)
    assert _history_versions(corrected_properties) == (2, 1)
    assert corrected_graph is not None
    assert _edge_versions(corrected_graph) == (2,)

    initial_nodes = cast(Sequence[Mapping[str, object]], initial_graph["nodes"])
    corrected_nodes = cast(Sequence[Mapping[str, object]], corrected_graph["nodes"])
    assert {node["label"] for node in initial_nodes} == {
        INITIAL_SUBJECT_LABEL,
        INITIAL_OBJECT_LABEL,
    }
    assert {node["label"] for node in corrected_nodes} == {
        CORRECTED_SUBJECT_LABEL,
        CORRECTED_OBJECT_LABEL,
    }
