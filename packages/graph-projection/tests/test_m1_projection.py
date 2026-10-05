"""M1 contract tests for the ordered, rebuildable Neo4j projection boundary."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib import import_module
from typing import NoReturn, Protocol, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st


class _OutboxEvent(Protocol):
    @property
    def event_id(self) -> int: ...

    @property
    def event_type(self) -> str: ...

    @property
    def payload(self) -> Mapping[str, object]: ...


class _OutboxEventFactory(Protocol):
    def __call__(
        self,
        *,
        event_id: int,
        event_type: str,
        payload: Mapping[str, object],
    ) -> _OutboxEvent: ...


class _OutboxReader(Protocol):
    def read_after(self, event_id: int) -> Sequence[_OutboxEvent]: ...


class _ProjectionSink(Protocol):
    def apply(self, event: _OutboxEvent) -> None: ...

    def reset(self) -> None: ...


class _CheckpointStore(Protocol):
    def load(self) -> int: ...

    def save(self, event_id: int) -> None: ...

    def reset(self) -> None: ...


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


@dataclass(frozen=True, slots=True)
class _Api:
    event: _OutboxEventFactory
    projector: _ProjectorFactory


def _public_api() -> _Api:
    public = import_module("nodetrust_graph_projection")
    return _Api(
        event=cast(_OutboxEventFactory, getattr(public, "OutboxEvent")),
        projector=cast(_ProjectorFactory, getattr(public, "OutboxProjector")),
    )


@dataclass(slots=True)
class _ReadOnlyOutbox:
    events: Sequence[_OutboxEvent]
    visible_through: int = 2**63 - 1
    read_after_calls: list[int] = field(default_factory=list)
    mutation_calls: list[str] = field(default_factory=list)

    def read_after(self, event_id: int) -> Sequence[_OutboxEvent]:
        self.read_after_calls.append(event_id)
        return tuple(
            event for event in self.events if event_id < event.event_id <= self.visible_through
        )

    def acknowledge(self, _event_id: int) -> NoReturn:
        self.mutation_calls.append("acknowledge")
        raise AssertionError("the outbox is a read-only projection input")

    def delete(self, _event_id: int) -> NoReturn:
        self.mutation_calls.append("delete")
        raise AssertionError("the source-of-truth outbox must not be deleted")

    def write_fact(self, _fact: object) -> NoReturn:
        self.mutation_calls.append("write_fact")
        raise AssertionError("the derived projection cannot write authoritative facts")


class _CheckpointCrash(RuntimeError):
    """Injected failure after a graph write and before checkpoint persistence."""


@dataclass(slots=True)
class _Checkpoint:
    value: int = 0
    fail_once_on: int | None = None
    save_attempts: list[int] = field(default_factory=list)
    saved: list[int] = field(default_factory=list)
    reset_count: int = 0
    _failure_raised: bool = False

    def load(self) -> int:
        return self.value

    def save(self, event_id: int) -> None:
        self.save_attempts.append(event_id)
        if event_id == self.fail_once_on and not self._failure_raised:
            self._failure_raised = True
            raise _CheckpointCrash("injected crash before projection checkpoint")
        self.value = event_id
        self.saved.append(event_id)

    def reset(self) -> None:
        self.value = 0
        self.reset_count += 1


type _Snapshot = tuple[
    tuple[tuple[str, str], ...],
    tuple[tuple[str, str, str, int], ...],
]


@dataclass(slots=True)
class _DerivedGraph:
    nodes: dict[str, str] = field(default_factory=dict)
    edges: dict[tuple[str, str, str], int] = field(default_factory=dict)
    apply_attempts: list[int] = field(default_factory=list)
    first_application_order: list[int] = field(default_factory=list)
    reset_count: int = 0
    _event_signatures: dict[int, str] = field(default_factory=dict)

    def apply(self, event: _OutboxEvent) -> None:
        self.apply_attempts.append(event.event_id)
        signature = json.dumps(
            {"event_type": event.event_type, "payload": event.payload},
            sort_keys=True,
            separators=(",", ":"),
        )
        previous = self._event_signatures.get(event.event_id)
        if previous is not None:
            assert previous == signature
            return

        self._event_signatures[event.event_id] = signature
        self.first_application_order.append(event.event_id)
        if event.event_type == "entity.upsert":
            node_id = event.payload.get("node_id")
            label = event.payload.get("label")
            assert isinstance(node_id, str)
            assert isinstance(label, str)
            self.nodes[node_id] = label
            return
        if event.event_type == "relationship.upsert":
            source = event.payload.get("source")
            predicate = event.payload.get("predicate")
            target = event.payload.get("target")
            value = event.payload.get("value")
            assert isinstance(source, str)
            assert isinstance(predicate, str)
            assert isinstance(target, str)
            assert isinstance(value, int)
            self.edges[(source, predicate, target)] = value
            return
        raise AssertionError(f"unexpected fixture event type: {event.event_type}")

    def reset(self) -> None:
        self.nodes.clear()
        self.edges.clear()
        self.first_application_order.clear()
        self._event_signatures.clear()
        self.reset_count += 1

    def inject_non_derivable_node(self) -> None:
        self.nodes["ghost"] = "must disappear during event-zero rebuild"

    def snapshot(self) -> _Snapshot:
        edges = tuple(
            (source, predicate, target, value)
            for (source, predicate, target), value in sorted(self.edges.items())
        )
        return tuple(sorted(self.nodes.items())), edges


def _events(api: _Api) -> tuple[_OutboxEvent, ...]:
    return (
        api.event(
            event_id=1,
            event_type="entity.upsert",
            payload={"node_id": "company:a", "label": "Acme Holdings"},
        ),
        api.event(
            event_id=2,
            event_type="entity.upsert",
            payload={"node_id": "company:a", "label": "Acme Holdings plc"},
        ),
        api.event(
            event_id=3,
            event_type="entity.upsert",
            payload={"node_id": "company:b", "label": "Beta SA"},
        ),
        api.event(
            event_id=4,
            event_type="relationship.upsert",
            payload={
                "source": "company:a",
                "predicate": "beneficially_owns",
                "target": "company:b",
                "value": 51,
            },
        ),
    )


def _expected_snapshot() -> _Snapshot:
    return (
        (("company:a", "Acme Holdings plc"), ("company:b", "Beta SA")),
        (("company:a", "beneficially_owns", "company:b", 51),),
    )


def test_outbox_is_applied_in_strict_event_order_without_authoritative_writes() -> None:
    api = _public_api()
    events = _events(api)
    outbox = _ReadOnlyOutbox((events[2], events[0], events[3], events[1]))
    graph = _DerivedGraph()
    checkpoint = _Checkpoint()
    projector = api.projector(outbox=outbox, sink=graph, checkpoint=checkpoint)

    assert projector.apply_available() == 4
    assert graph.first_application_order == [1, 2, 3, 4]
    assert graph.snapshot() == _expected_snapshot()
    assert checkpoint.saved == [1, 2, 3, 4]
    assert outbox.mutation_calls == []

    assert projector.apply_available() == 4
    assert graph.apply_attempts == [1, 2, 3, 4]
    assert outbox.read_after_calls == [0, 4]


def test_duplicate_delivery_is_idempotent() -> None:
    api = _public_api()
    events = _events(api)
    outbox = _ReadOnlyOutbox((events[2], events[0], events[1], events[1], events[3], events[0]))
    graph = _DerivedGraph()
    checkpoint = _Checkpoint()
    projector = api.projector(outbox=outbox, sink=graph, checkpoint=checkpoint)

    assert projector.apply_available() == 4
    first_snapshot = graph.snapshot()
    first_attempts = tuple(graph.apply_attempts)
    assert first_snapshot == _expected_snapshot()
    assert graph.first_application_order == [1, 2, 3, 4]

    assert projector.apply_available() == 4
    assert graph.snapshot() == first_snapshot
    assert tuple(graph.apply_attempts) == first_attempts
    assert outbox.mutation_calls == []


def test_checkpoint_failure_replays_idempotently_and_resumes_after_last_success() -> None:
    api = _public_api()
    outbox = _ReadOnlyOutbox(_events(api))
    graph = _DerivedGraph()
    checkpoint = _Checkpoint(fail_once_on=2)
    projector = api.projector(outbox=outbox, sink=graph, checkpoint=checkpoint)

    with pytest.raises(_CheckpointCrash, match="before projection checkpoint"):
        projector.apply_available()

    assert checkpoint.value == 1
    assert graph.first_application_order == [1, 2]
    assert graph.apply_attempts == [1, 2]

    restarted = api.projector(outbox=outbox, sink=graph, checkpoint=checkpoint)
    assert restarted.apply_available() == 4
    assert checkpoint.value == 4
    assert checkpoint.saved == [1, 2, 3, 4]
    assert graph.apply_attempts == [1, 2, 2, 3, 4]
    assert graph.first_application_order == [1, 2, 3, 4]
    assert graph.snapshot() == _expected_snapshot()
    assert outbox.mutation_calls == []


def test_event_zero_rebuild_equals_incremental_projection() -> None:
    api = _public_api()
    events = _events(api)
    outbox = _ReadOnlyOutbox((events[3], events[1], events[0], events[2]), visible_through=2)
    graph = _DerivedGraph()
    checkpoint = _Checkpoint()
    projector = api.projector(outbox=outbox, sink=graph, checkpoint=checkpoint)

    assert projector.apply_available() == 2
    outbox.visible_through = 4
    assert projector.apply_available() == 4
    incremental = graph.snapshot()
    assert incremental == _expected_snapshot()

    graph.inject_non_derivable_node()
    assert graph.snapshot() != incremental
    assert projector.rebuild_from_event_zero() == 4

    assert checkpoint.reset_count == 1
    assert checkpoint.value == 4
    assert graph.reset_count == 1
    assert graph.first_application_order == [1, 2, 3, 4]
    assert graph.snapshot() == incremental
    assert outbox.read_after_calls == [0, 2, 0]
    assert outbox.mutation_calls == []


@settings(max_examples=40, deadline=None)
@given(
    order=st.permutations((0, 1, 2, 3)),
    duplicate_indexes=st.lists(st.integers(min_value=0, max_value=3), max_size=8),
)
def test_projection_is_deterministic_for_delivery_order_and_duplicates(
    order: list[int],
    duplicate_indexes: list[int],
) -> None:
    api = _public_api()
    canonical = _events(api)
    delivered = tuple(canonical[index] for index in (*order, *duplicate_indexes))
    outbox = _ReadOnlyOutbox(delivered)
    graph = _DerivedGraph()
    checkpoint = _Checkpoint()
    projector = api.projector(outbox=outbox, sink=graph, checkpoint=checkpoint)

    assert projector.apply_available() == 4
    assert graph.first_application_order == [1, 2, 3, 4]
    assert graph.snapshot() == _expected_snapshot()
    assert checkpoint.value == 4
    assert outbox.mutation_calls == []
