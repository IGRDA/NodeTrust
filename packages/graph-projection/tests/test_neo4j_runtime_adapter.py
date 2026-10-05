"""INV-070 acceptance tests for the concrete Neo4j projection boundary."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib import import_module
from typing import Protocol, cast

import pytest

ENTITY_A_NODE_ID = "entity:50000000-0000-4000-8000-000000000001"
ENTITY_B_NODE_ID = "entity:50000000-0000-4000-8000-000000000002"
FACT_NODE_ID = "fact:50000000-0000-4000-8000-000000000003"
GRAPH_ONLY_NODE_ID = "fact:50000000-0000-4000-8000-000000000099"
PROJECTION_NAME = "m1-runtime"
DATABASE = "neo4j"
INJECTION_MARKER = "Acme `}) DETACH DELETE graph_only //"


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


type _QueryRecord = Mapping[str, object]
type _QueryResult = tuple[Sequence[_QueryRecord], object | None, Sequence[str]]


class _Neo4jDriver(Protocol):
    def execute_query(
        self,
        query_: str,
        *,
        parameters_: Mapping[str, object] | None = None,
        database_: str | None = None,
    ) -> _QueryResult: ...


class _ProjectionSink(Protocol):
    def apply(self, event: _OutboxEvent) -> None: ...

    def reset(self) -> None: ...

    def semantic_digest(self) -> str: ...


class _CheckpointStore(Protocol):
    def load(self) -> int: ...

    def save(self, event_id: int) -> None: ...

    def reset(self) -> None: ...


class _ProjectionSinkFactory(Protocol):
    def __call__(
        self,
        *,
        driver: _Neo4jDriver,
        database: str,
        projection_name: str,
    ) -> _ProjectionSink: ...


class _CheckpointStoreFactory(Protocol):
    def __call__(
        self,
        *,
        driver: _Neo4jDriver,
        database: str,
        projection_name: str,
    ) -> _CheckpointStore: ...


class _OutboxReader(Protocol):
    def read_after(self, event_id: int) -> Sequence[_OutboxEvent]: ...


class _Projector(Protocol):
    def apply_available(self) -> int: ...

    def rebuild_from_event_zero(self) -> int: ...


class _ProjectorFactory(Protocol):
    def __call__(
        self,
        *,
        outbox: _OutboxReader,
        sink: _ProjectionSink,
        checkpoint: _CheckpointStore,
    ) -> _Projector: ...


class _SemanticDigest(Protocol):
    def __call__(self, events: Sequence[_OutboxEvent]) -> str: ...


@dataclass(frozen=True, slots=True)
class _Api:
    event: _OutboxEventFactory
    projector: _ProjectorFactory
    sink: _ProjectionSinkFactory
    checkpoint: _CheckpointStoreFactory
    semantic_event_digest: _SemanticDigest
    projection_error: type[Exception]


def _public_api() -> _Api:
    public = import_module("nodetrust_graph_projection")
    required = ("Neo4jProjectionSink", "Neo4jCheckpointStore")
    missing = [name for name in required if not callable(getattr(public, name, None))]
    assert not missing, (
        "T258 must expose concrete Neo4j projection adapters; missing: " + ", ".join(missing)
    )
    return _Api(
        event=cast(_OutboxEventFactory, getattr(public, "OutboxEvent")),
        projector=cast(_ProjectorFactory, getattr(public, "OutboxProjector")),
        sink=cast(_ProjectionSinkFactory, getattr(public, "Neo4jProjectionSink")),
        checkpoint=cast(_CheckpointStoreFactory, getattr(public, "Neo4jCheckpointStore")),
        semantic_event_digest=cast(
            _SemanticDigest,
            getattr(public, "semantic_event_digest"),
        ),
        projection_error=cast(type[Exception], getattr(public, "ProjectionError")),
    )


@dataclass(frozen=True, slots=True)
class _QueryCall:
    query: str
    parameters: Mapping[str, object]
    database: str


@dataclass(slots=True)
class _Neo4jDriverDouble:
    """Stateful driver seam with Neo4j's execute_query result shape."""

    calls: list[_QueryCall] = field(default_factory=list)
    projected_events: dict[int, tuple[str, str, str]] = field(default_factory=dict)
    checkpoints: dict[str, int] = field(default_factory=dict)
    graph_only_authoritative_ids: set[str] = field(default_factory=set)
    projection_reset_count: int = 0
    checkpoint_reset_count: int = 0

    def execute_query(
        self,
        query_: str,
        *,
        parameters_: Mapping[str, object] | None = None,
        database_: str | None = None,
    ) -> _QueryResult:
        parameters = dict(parameters_ or {})
        database = database_ or ""
        assert database == DATABASE
        self.calls.append(_QueryCall(query_, parameters, database))
        normalized = " ".join(query_.upper().split())

        apply_fields = {
            "projection_name",
            "event_id",
            "event_type",
            "payload_json",
            "event_digest",
        }
        if apply_fields <= parameters.keys():
            assert "MERGE" in normalized, "event application must be idempotent in Neo4j"
            event_id = parameters["event_id"]
            event_type = parameters["event_type"]
            payload_json = parameters["payload_json"]
            event_digest = parameters["event_digest"]
            assert isinstance(event_id, int)
            assert isinstance(event_type, str)
            assert isinstance(payload_json, str)
            assert isinstance(event_digest, str)
            incoming = (event_type, payload_json, event_digest)
            previous = self.projected_events.get(event_id)
            conflict = previous is not None and previous != incoming
            if previous is None:
                self.projected_events[event_id] = incoming
            return _query_result(
                {
                    "event_id": event_id,
                    "event_digest": event_digest,
                    "conflict": conflict,
                }
            )

        projection_name = parameters.get("projection_name")
        checkpoint_position = parameters.get("checkpoint_position")
        if projection_name is not None and checkpoint_position is not None:
            assert isinstance(projection_name, str)
            assert isinstance(checkpoint_position, int)
            assert "MERGE" in normalized, "checkpoint persistence must be an upsert"
            checkpoint_previous = self.checkpoints.get(projection_name, 0)
            regressed = checkpoint_position < checkpoint_previous
            if not regressed:
                self.checkpoints[projection_name] = checkpoint_position
            return _query_result(
                {
                    "previous_position": checkpoint_previous,
                    "checkpoint_position": self.checkpoints.get(projection_name, 0),
                    "regressed": regressed,
                }
            )

        if projection_name is not None and "GRAPH_ONLY_COUNT" in normalized:
            return _query_result(
                {"graph_only_count": len(self.graph_only_authoritative_ids)}
            )

        if (
            projection_name is not None
            and "EVENT_ID" in normalized
            and "EVENT_TYPE" in normalized
            and "PAYLOAD_JSON" in normalized
            and "RETURN" in normalized
        ):
            records: list[_QueryRecord] = [
                {
                    "event_id": event_id,
                    "event_type": event_type,
                    "payload_json": payload_json,
                }
                for event_id, (event_type, payload_json, _digest) in reversed(
                    self.projected_events.items()
                )
            ]
            return records, None, ("event_id", "event_type", "payload_json")

        if projection_name is not None and "DETACH DELETE" in normalized:
            self.projected_events.clear()
            self.graph_only_authoritative_ids.clear()
            self.projection_reset_count += 1
            return _query_result({"deleted": True})

        if projection_name is not None and "DELETE" in normalized:
            assert isinstance(projection_name, str)
            self.checkpoints.pop(projection_name, None)
            self.checkpoint_reset_count += 1
            return _query_result({"deleted": True})

        if projection_name is not None and "CHECKPOINT_POSITION" in normalized:
            assert isinstance(projection_name, str)
            return _query_result(
                {"checkpoint_position": self.checkpoints.get(projection_name, 0)}
            )

        raise AssertionError(f"unexpected Cypher contract: {normalized}")


def _query_result(record: _QueryRecord) -> _QueryResult:
    return [record], None, tuple(record)


@dataclass(slots=True)
class _Outbox:
    events: Sequence[_OutboxEvent]
    read_after_calls: list[int] = field(default_factory=list)

    def read_after(self, event_id: int) -> Sequence[_OutboxEvent]:
        self.read_after_calls.append(event_id)
        return tuple(event for event in self.events if event.event_id > event_id)


def _events(api: _Api) -> tuple[_OutboxEvent, ...]:
    return (
        api.event(
            event_id=1,
            event_type="entity.upsert",
            payload={
                "node_id": ENTITY_A_NODE_ID,
                "kind": "organization",
                "label": INJECTION_MARKER,
            },
        ),
        api.event(
            event_id=2,
            event_type="entity.upsert",
            payload={
                "node_id": ENTITY_B_NODE_ID,
                "kind": "organization",
                "label": "Beta SA",
            },
        ),
        api.event(
            event_id=3,
            event_type="relationship.upsert",
            payload={
                "node_id": FACT_NODE_ID,
                "source": ENTITY_A_NODE_ID,
                "predicate": "OWNS",
                "target": ENTITY_B_NODE_ID,
                "value": 51,
                "fact_id": FACT_NODE_ID.removeprefix("fact:"),
                "version_no": 1,
                "evidence_ids": ["50000000-0000-4000-8000-000000000004"],
            },
        ),
    )


def _sink(api: _Api, driver: _Neo4jDriver) -> _ProjectionSink:
    return api.sink(
        driver=driver,
        database=DATABASE,
        projection_name=PROJECTION_NAME,
    )


def _checkpoint(api: _Api, driver: _Neo4jDriver) -> _CheckpointStore:
    return api.checkpoint(
        driver=driver,
        database=DATABASE,
        projection_name=PROJECTION_NAME,
    )


def test_apply_is_parameterized_and_idempotent_for_the_same_outbox_event() -> None:
    api = _public_api()
    driver = _Neo4jDriverDouble()
    sink = _sink(api, driver)
    event = _events(api)[0]

    sink.apply(event)
    sink.apply(event)

    assert tuple(driver.projected_events) == (1,)
    assert len(driver.calls) == 2
    for call in driver.calls:
        assert "MERGE" in call.query.upper()
        assert PROJECTION_NAME not in call.query
        assert ENTITY_A_NODE_ID not in call.query
        assert INJECTION_MARKER not in call.query
        assert call.parameters["projection_name"] == PROJECTION_NAME
        assert call.parameters["event_id"] == 1
        assert call.parameters["event_type"] == "entity.upsert"
        payload = json.loads(cast(str, call.parameters["payload_json"]))
        assert payload["node_id"] == ENTITY_A_NODE_ID
        assert payload["label"] == INJECTION_MARKER


def test_checkpoint_is_persistent_idempotent_and_monotonic() -> None:
    api = _public_api()
    driver = _Neo4jDriverDouble()
    checkpoint = _checkpoint(api, driver)

    assert checkpoint.load() == 0
    checkpoint.save(2)
    restarted = _checkpoint(api, driver)
    assert restarted.load() == 2
    restarted.save(2)
    assert restarted.load() == 2
    with pytest.raises(api.projection_error, match="checkpoint-regression"):
        restarted.save(1)
    assert restarted.load() == 2

    restarted.reset()
    assert _checkpoint(api, driver).load() == 0
    assert driver.checkpoint_reset_count == 1
    checkpoint_calls = [
        call for call in driver.calls if "checkpoint_position" in call.parameters
    ]
    assert checkpoint_calls
    assert all(PROJECTION_NAME not in call.query for call in checkpoint_calls)
    assert all(
        call.parameters["projection_name"] == PROJECTION_NAME for call in checkpoint_calls
    )


def test_event_zero_rebuild_matches_incremental_semantic_digest() -> None:
    api = _public_api()
    events = _events(api)

    incremental_driver = _Neo4jDriverDouble()
    incremental_sink = _sink(api, incremental_driver)
    incremental_checkpoint = _checkpoint(api, incremental_driver)
    incremental_outbox = _Outbox((events[2], events[0], events[1]))
    incremental = api.projector(
        outbox=incremental_outbox,
        sink=incremental_sink,
        checkpoint=incremental_checkpoint,
    )
    assert incremental.apply_available() == 3
    incremental_digest = incremental_sink.semantic_digest()

    rebuilt_driver = _Neo4jDriverDouble(
        graph_only_authoritative_ids={GRAPH_ONLY_NODE_ID},
    )
    rebuilt_sink = _sink(api, rebuilt_driver)
    rebuilt_checkpoint = _checkpoint(api, rebuilt_driver)
    rebuilt_checkpoint.save(3)
    rebuilt_outbox = _Outbox((events[1], events[2], events[0]))
    rebuilt = api.projector(
        outbox=rebuilt_outbox,
        sink=rebuilt_sink,
        checkpoint=rebuilt_checkpoint,
    )

    assert rebuilt.rebuild_from_event_zero() == 3
    rebuilt_digest = rebuilt_sink.semantic_digest()
    authoritative_digest = api.semantic_event_digest(events)

    assert incremental_digest == rebuilt_digest == authoritative_digest
    assert incremental_outbox.read_after_calls == [0]
    assert rebuilt_outbox.read_after_calls == [0]
    assert rebuilt_driver.projection_reset_count == 1
    assert rebuilt_driver.checkpoint_reset_count == 1
    assert rebuilt_checkpoint.load() == 3
    assert GRAPH_ONLY_NODE_ID not in rebuilt_driver.graph_only_authoritative_ids


def test_graph_only_authoritative_state_is_rejected_fail_closed() -> None:
    api = _public_api()
    driver = _Neo4jDriverDouble(
        graph_only_authoritative_ids={GRAPH_ONLY_NODE_ID},
    )
    sink = _sink(api, driver)

    with pytest.raises(api.projection_error, match="graph-only-authority-forbidden"):
        sink.semantic_digest()

    forbidden = api.event(
        event_id=99,
        event_type="graph.authoritative-write",
        payload={
            "node_id": GRAPH_ONLY_NODE_ID,
            "status": "accepted",
            "authority": "neo4j",
        },
    )
    with pytest.raises(api.projection_error, match="graph-only-authority-forbidden"):
        sink.apply(forbidden)

    assert 99 not in driver.projected_events
