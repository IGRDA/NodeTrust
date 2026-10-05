"""Ordered, idempotent projection from an authoritative outbox into a derived sink."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, cast

JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject = dict[str, JsonValue]


class ProjectionError(Exception):
    """Typed fail-closed rejection of an incoherent outbox sequence."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class OutboxEventLike(Protocol):
    @property
    def event_id(self) -> int: ...

    @property
    def event_type(self) -> str: ...

    @property
    def payload(self) -> Mapping[str, object]: ...


class OutboxReader(Protocol):
    """Read-only authoritative outbox port."""

    def read_after(self, event_id: int) -> Sequence[OutboxEventLike]: ...


class ProjectionSink(Protocol):
    """Derived graph mutation port."""

    def apply(self, event: OutboxEventLike) -> None: ...

    def reset(self) -> None: ...


class CheckpointStore(Protocol):
    """Durable projection progress port."""

    def load(self) -> int: ...

    def save(self, event_id: int) -> None: ...

    def reset(self) -> None: ...


@dataclass(frozen=True, slots=True)
class OutboxEvent:
    """Detached minimal event value accepted by the projector."""

    event_id: int
    event_type: str
    _payload_json: str

    def __init__(
        self,
        *,
        event_id: int,
        event_type: str,
        payload: Mapping[str, object],
    ) -> None:
        if isinstance(event_id, bool) or not isinstance(event_id, int) or event_id <= 0:
            raise ProjectionError("event-id-invalid")
        if not isinstance(event_type, str) or not event_type.strip():
            raise ProjectionError("event-type-invalid")
        detached = _json_object(payload, code="event-payload-invalid")
        object.__setattr__(self, "event_id", event_id)
        object.__setattr__(self, "event_type", event_type)
        object.__setattr__(
            self,
            "_payload_json",
            json.dumps(
                detached,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ),
        )

    @property
    def payload(self) -> Mapping[str, object]:
        """Return a detached view so callers cannot mutate an event after validation."""
        decoded: object = json.loads(self._payload_json)
        if not isinstance(decoded, dict):  # Construction guarantees this invariant.
            raise AssertionError("validated event payload ceased to be an object")
        return cast(dict[str, object], decoded)


class OutboxProjector:
    """Apply each committed event once, in position order, then persist progress."""

    def __init__(
        self,
        *,
        outbox: OutboxReader,
        sink: ProjectionSink,
        checkpoint: CheckpointStore,
    ) -> None:
        if not callable(getattr(outbox, "read_after", None)):
            raise TypeError("outbox must implement the read-only outbox port")
        if not callable(getattr(sink, "apply", None)) or not callable(
            getattr(sink, "reset", None)
        ):
            raise TypeError("sink must implement apply and reset")
        if any(
            not callable(getattr(checkpoint, operation, None))
            for operation in ("load", "save", "reset")
        ):
            raise TypeError("checkpoint must implement load, save, and reset")
        self._outbox = outbox
        self._sink = sink
        self._checkpoint = checkpoint

    def apply_available(self) -> int:
        """Apply a coherent suffix and return the last durable checkpoint position."""
        current = _checkpoint_position(self._checkpoint.load())
        delivered = self._outbox.read_after(current)
        events = _ordered_unique_events(delivered, after=current)
        expected = current + 1
        for event in events:
            if event.event_id != expected:
                raise ProjectionError("outbox-position-gap")
            self._sink.apply(event)
            self._checkpoint.save(event.event_id)
            current = event.event_id
            expected += 1
        return current

    def rebuild_from_event_zero(self) -> int:
        """Discard the derived view and replay the authoritative outbox from position zero."""
        self._checkpoint.reset()
        self._sink.reset()
        return self.apply_available()


def semantic_event_digest(events: Sequence[OutboxEventLike]) -> str:
    """Return a stable SHA-256 digest for the ordered, duplicate-free event projection."""
    ordered = _ordered_unique_events(events, after=0)
    projection: list[JsonObject] = [
        {
            "event_id": event.event_id,
            "event_type": event.event_type,
            "payload": _json_object(event.payload, code="event-payload-invalid"),
        }
        for event in ordered
    ]
    encoded = json.dumps(
        projection,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _ordered_unique_events(
    values: Sequence[OutboxEventLike],
    *,
    after: int,
) -> list[OutboxEventLike]:
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes, bytearray)):
        raise ProjectionError("outbox-result-invalid")
    by_position: dict[int, tuple[str, OutboxEventLike]] = {}
    for value in values:
        event_id = getattr(value, "event_id", None)
        if isinstance(event_id, bool) or not isinstance(event_id, int) or event_id <= 0:
            raise ProjectionError("event-id-invalid")
        if event_id <= after:
            continue
        event_type = getattr(value, "event_type", None)
        if not isinstance(event_type, str) or not event_type.strip():
            raise ProjectionError("event-type-invalid")
        payload = getattr(value, "payload", None)
        payload_record = _json_object(payload, code="event-payload-invalid")
        signature = json.dumps(
            {"event_type": event_type, "payload": payload_record},
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        previous = by_position.get(event_id)
        if previous is not None and previous[0] != signature:
            raise ProjectionError("conflicting-duplicate-event")
        by_position[event_id] = (signature, value)
    return [by_position[position][1] for position in sorted(by_position)]


def _checkpoint_position(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ProjectionError("checkpoint-position-invalid")
    return value


def _json_object(value: object, *, code: str) -> JsonObject:
    if not isinstance(value, Mapping):
        raise ProjectionError(code)
    return {str(key): _json_value(item, code=code) for key, item in value.items()}


def _json_value(value: object, *, code: str) -> JsonValue:
    if isinstance(value, float) and not math.isfinite(value):
        raise ProjectionError(code)
    if value is None or isinstance(value, (bool, int, float, str)):
        return cast(JsonValue, value)
    if isinstance(value, Mapping):
        return _json_object(value, code=code)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_json_value(item, code=code) for item in value]
    raise ProjectionError(code)
