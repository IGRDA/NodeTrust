"""T291 acceptance tests for the public Neo4j runtime composition boundary."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib import import_module
from types import ModuleType
from typing import NoReturn, Protocol, cast

import pytest

URI = "neo4j+s://derived-graph.internal:7687"
USERNAME = "nodetrust_projector"
PASSWORD = "credential-must-never-appear-in-errors-or-repr"
DATABASE = "neo4j"
PROJECTION_NAME = "primary `}) DETACH DELETE graph_only //"
PAYLOAD_MARKER = "Acme `}) DETACH DELETE authoritative //"


class _OutboxEvent(Protocol):
    event_id: int
    event_type: str
    payload: Mapping[str, object]


class _OutboxEventFactory(Protocol):
    def __call__(
        self,
        *,
        event_id: int,
        event_type: str,
        payload: Mapping[str, object],
    ) -> _OutboxEvent: ...


class _PostgresOutbox(Protocol):
    def read_after(self, event_id: int) -> Sequence[_OutboxEvent]: ...


type _QueryRecord = Mapping[str, object]
type _QueryResult = tuple[Sequence[_QueryRecord], object | None, Sequence[str]]


class _Driver(Protocol):
    def verify_connectivity(self) -> None: ...

    def execute_query(
        self,
        query_: str,
        *,
        parameters_: Mapping[str, object] | None = None,
        database_: str | None = None,
    ) -> _QueryResult: ...

    def close(self) -> None: ...


class _DriverFactory(Protocol):
    def __call__(
        self,
        uri: str,
        *,
        auth: tuple[str, str],
    ) -> _Driver: ...


class _ProjectionRuntime(Protocol):
    def apply_available(self) -> int: ...

    def rebuild_from_event_zero(self) -> int: ...


class _RuntimeFactory(Protocol):
    def __call__(
        self,
        *,
        uri: str,
        username: str,
        password: str,
        database: str,
        projection_name: str,
        outbox: _PostgresOutbox,
        driver_factory: _DriverFactory | None = None,
    ) -> _ProjectionRuntime: ...


@dataclass(frozen=True, slots=True)
class _Api:
    event: _OutboxEventFactory
    runtime_factory: _RuntimeFactory
    projection_error: type[Exception]


def _public_api() -> _Api:
    public = import_module("nodetrust_graph_projection")
    runtime_factory = getattr(public, "create_neo4j_runtime", None)
    assert callable(runtime_factory), (
        "T291 requires the public lazy endpoint factory "
        "nodetrust_graph_projection.create_neo4j_runtime"
    )
    return _Api(
        event=cast(_OutboxEventFactory, getattr(public, "OutboxEvent")),
        runtime_factory=cast(_RuntimeFactory, runtime_factory),
        projection_error=cast(type[Exception], getattr(public, "ProjectionError")),
    )


@dataclass(frozen=True, slots=True)
class _QueryCall:
    query: str
    parameters: Mapping[str, object]
    database: str


@dataclass(slots=True)
class _DriverDouble:
    connectivity_error: Exception | None = None
    lifecycle: list[str] = field(default_factory=list)
    calls: list[_QueryCall] = field(default_factory=list)
    projected_events: dict[int, tuple[str, str, str]] = field(default_factory=dict)
    graph_only_nodes: set[str] = field(default_factory=set)
    checkpoint: int = 0
    projection_reset_count: int = 0
    checkpoint_reset_count: int = 0
    closed: bool = False

    def verify_connectivity(self) -> None:
        self.lifecycle.append("verify_connectivity")
        if self.connectivity_error is not None:
            raise self.connectivity_error

    def execute_query(
        self,
        query_: str,
        *,
        parameters_: Mapping[str, object] | None = None,
        database_: str | None = None,
    ) -> _QueryResult:
        assert self.lifecycle and self.lifecycle[0] == "verify_connectivity"
        assert not self.closed
        parameters = dict(parameters_ or {})
        database = database_ or ""
        self.lifecycle.append("execute_query")
        self.calls.append(_QueryCall(query_, parameters, database))
        normalized = " ".join(query_.upper().split())

        if {"event_id", "event_type", "payload_json", "event_digest"} <= parameters.keys():
            event_id = parameters["event_id"]
            event_type = parameters["event_type"]
            payload_json = parameters["payload_json"]
            event_digest = parameters["event_digest"]
            assert isinstance(event_id, int)
            assert isinstance(event_type, str)
            assert isinstance(payload_json, str)
            assert isinstance(event_digest, str)
            incoming = (event_type, payload_json, event_digest)
            previous_event = self.projected_events.get(event_id)
            conflict = previous_event is not None and previous_event != incoming
            if previous_event is None:
                self.projected_events[event_id] = incoming
            return _result(
                {
                    "event_id": event_id,
                    "event_digest": event_digest,
                    "conflict": conflict,
                }
            )

        checkpoint_position = parameters.get("checkpoint_position")
        if checkpoint_position is not None:
            assert isinstance(checkpoint_position, int)
            previous_checkpoint = self.checkpoint
            regressed = checkpoint_position < previous_checkpoint
            if not regressed:
                self.checkpoint = checkpoint_position
            return _result(
                {
                    "previous_position": previous_checkpoint,
                    "checkpoint_position": self.checkpoint,
                    "regressed": regressed,
                }
            )

        if "DETACH DELETE" in normalized:
            self.projected_events.clear()
            self.graph_only_nodes.clear()
            self.projection_reset_count += 1
            return _result({"deleted": True})

        if "DELETE" in normalized:
            self.checkpoint = 0
            self.checkpoint_reset_count += 1
            return _result({"deleted": True})

        if "CHECKPOINT_POSITION" in normalized:
            return _result({"checkpoint_position": self.checkpoint})

        raise AssertionError(f"unexpected Neo4j query: {normalized}")

    def close(self) -> None:
        self.lifecycle.append("close")
        self.closed = True


@dataclass(slots=True)
class _Connector:
    driver: _Driver
    calls: list[tuple[str, tuple[str, str]]] = field(default_factory=list)

    def __call__(
        self,
        uri: str,
        *,
        auth: tuple[str, str],
    ) -> _Driver:
        self.calls.append((uri, auth))
        return self.driver


@dataclass(slots=True)
class _GraphDatabaseDouble:
    driver_instance: _Driver
    calls: list[tuple[str, tuple[str, str]]] = field(default_factory=list)

    def driver(self, uri: str, *, auth: tuple[str, str]) -> _Driver:
        self.calls.append((uri, auth))
        return self.driver_instance


@dataclass(slots=True)
class _AuthoritativeOutbox:
    events: Sequence[_OutboxEvent]
    read_after_calls: list[int] = field(default_factory=list)
    mutation_calls: list[str] = field(default_factory=list)

    def read_after(self, event_id: int) -> Sequence[_OutboxEvent]:
        self.read_after_calls.append(event_id)
        return tuple(event for event in self.events if event.event_id > event_id)

    def acknowledge(self, _event_id: int) -> NoReturn:
        self.mutation_calls.append("acknowledge")
        raise AssertionError("the PostgreSQL outbox is authoritative and read-only here")

    def delete(self, _event_id: int) -> NoReturn:
        self.mutation_calls.append("delete")
        raise AssertionError("projection cannot delete authoritative outbox events")

    def write_fact(self, _value: object) -> NoReturn:
        self.mutation_calls.append("write_fact")
        raise AssertionError("Neo4j projection cannot write authoritative facts")


def _result(record: _QueryRecord) -> _QueryResult:
    return [record], None, tuple(record)


def _events(api: _Api) -> tuple[_OutboxEvent, ...]:
    return (
        api.event(
            event_id=1,
            event_type="entity.upsert",
            payload={
                "node_id": "entity:70000000-0000-4000-8000-000000000001",
                "kind": "organization",
                "label": PAYLOAD_MARKER,
            },
        ),
        api.event(
            event_id=2,
            event_type="entity.upsert",
            payload={
                "node_id": "entity:70000000-0000-4000-8000-000000000002",
                "kind": "organization",
                "label": "Beta SA",
            },
        ),
    )


def _runtime(
    api: _Api,
    *,
    driver: _DriverDouble,
    outbox: _AuthoritativeOutbox,
) -> tuple[_ProjectionRuntime, _Connector]:
    connector = _Connector(driver)
    runtime = api.runtime_factory(
        uri=URI,
        username=USERNAME,
        password=PASSWORD,
        database=DATABASE,
        projection_name=PROJECTION_NAME,
        outbox=outbox,
        driver_factory=connector,
    )
    return runtime, connector


def test_public_package_import_does_not_eagerly_resolve_neo4j_driver() -> None:
    command = (
        "import sys; import nodetrust_graph_projection; "
        "raise SystemExit(1 if 'neo4j' in sys.modules else 0)"
    )

    completed = subprocess.run(
        [sys.executable, "-c", command],
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr


def test_factory_owns_default_driver_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _public_api()
    driver = _DriverDouble()
    graph_database = _GraphDatabaseDouble(driver)
    neo4j_module = ModuleType("neo4j")
    setattr(neo4j_module, "GraphDatabase", graph_database)
    monkeypatch.setitem(sys.modules, "neo4j", neo4j_module)
    outbox = _AuthoritativeOutbox(_events(api))

    runtime = api.runtime_factory(
        uri=URI,
        username=USERNAME,
        password=PASSWORD,
        database=DATABASE,
        projection_name=PROJECTION_NAME,
        outbox=outbox,
    )

    assert graph_database.calls == [(URI, (USERNAME, PASSWORD))]
    assert driver.lifecycle == ["verify_connectivity"]
    assert runtime.apply_available() == 2


def test_factory_supports_injected_driver_and_verifies_connectivity_first() -> None:
    api = _public_api()
    driver = _DriverDouble()
    outbox = _AuthoritativeOutbox(_events(api))
    runtime, connector = _runtime(api, driver=driver, outbox=outbox)

    assert connector.calls == [(URI, (USERNAME, PASSWORD))]
    assert driver.lifecycle == ["verify_connectivity"]
    assert PASSWORD not in repr(runtime)

    assert runtime.apply_available() == 2
    assert driver.lifecycle[0] == "verify_connectivity"
    assert "execute_query" in driver.lifecycle[1:]


def test_factory_projects_only_parameterized_postgres_outbox_events() -> None:
    api = _public_api()
    driver = _DriverDouble()
    outbox = _AuthoritativeOutbox(_events(api))
    runtime, _ = _runtime(api, driver=driver, outbox=outbox)

    assert runtime.apply_available() == 2

    event_calls = [call for call in driver.calls if "event_id" in call.parameters]
    assert len(event_calls) == 2
    assert tuple(driver.projected_events) == (1, 2)
    assert outbox.read_after_calls == [0]
    assert outbox.mutation_calls == []
    for call in driver.calls:
        assert call.database == DATABASE
        assert PROJECTION_NAME not in call.query
        assert PAYLOAD_MARKER not in call.query
        assert USERNAME not in call.query
        assert PASSWORD not in call.query
    for call in event_calls:
        assert call.parameters["projection_name"] == PROJECTION_NAME
        payload = json.loads(cast(str, call.parameters["payload_json"]))
        assert payload["node_id"] in {
            "entity:70000000-0000-4000-8000-000000000001",
            "entity:70000000-0000-4000-8000-000000000002",
        }


def test_factory_exposes_event_zero_rebuild_from_postgres_authority() -> None:
    api = _public_api()
    driver = _DriverDouble()
    outbox = _AuthoritativeOutbox(_events(api))
    runtime, _ = _runtime(api, driver=driver, outbox=outbox)
    assert runtime.apply_available() == 2
    incremental = dict(driver.projected_events)
    driver.graph_only_nodes.add("neo4j-only-state")

    assert runtime.rebuild_from_event_zero() == 2

    assert driver.projected_events == incremental
    assert driver.graph_only_nodes == set()
    assert driver.projection_reset_count == 1
    assert driver.checkpoint_reset_count == 1
    assert driver.checkpoint == 2
    assert outbox.read_after_calls == [0, 0]
    assert outbox.mutation_calls == []


def test_connectivity_failure_is_closed_sanitized_and_releases_driver() -> None:
    api = _public_api()
    leaked = f"cannot connect to {URI} as {USERNAME} with {PASSWORD}"
    driver = _DriverDouble(connectivity_error=RuntimeError(leaked))
    outbox = _AuthoritativeOutbox(_events(api))
    connector = _Connector(driver)

    with pytest.raises(api.projection_error) as caught:
        api.runtime_factory(
            uri=URI,
            username=USERNAME,
            password=PASSWORD,
            database=DATABASE,
            projection_name=PROJECTION_NAME,
            outbox=outbox,
            driver_factory=connector,
        )

    failure = str(caught.value)
    assert failure == "neo4j-connectivity-failed"
    assert URI not in failure
    assert USERNAME not in failure
    assert PASSWORD not in failure
    assert driver.closed
    assert driver.calls == []
    assert outbox.read_after_calls == []
