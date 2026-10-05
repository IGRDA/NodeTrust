"""Content-addressed, immutable inputs for deterministic timeline replay."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from importlib import import_module
from types import MappingProxyType
from typing import Callable, cast
from uuid import UUID

from .scenario import ScenarioError

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]
type FrozenJsonValue = (
    None
    | bool
    | int
    | float
    | str
    | tuple[FrozenJsonValue, ...]
    | Mapping[str, FrozenJsonValue]
)

_MAX_DAYS = 10_000
_RUN_INPUT_KEYS = frozenset(
    {
        "schema_version",
        "contract_versions",
        "config",
        "config_hash",
        "world_clock",
        "source_snapshot",
        "source_snapshot_digest",
        "seed",
        "typed_input",
        "requests",
    }
)


@dataclass(frozen=True, slots=True)
class CorpusDay:
    """One immutable captured day and its distinct capture-attempt identity."""

    simulated_date: date
    capture_run_id: UUID
    run_input: Mapping[str, FrozenJsonValue]


@dataclass(frozen=True, slots=True)
class DatedReplayCorpus:
    """A chronological corpus whose identity contains only semantic inputs."""

    corpus_id: UUID
    captured_at: datetime
    corpus_digest: str
    days: tuple[CorpusDay, ...]

    @classmethod
    def capture(
        cls,
        *,
        corpus_id: UUID,
        captured_at: datetime,
        daily_run_inputs: Sequence[Mapping[str, object]],
        capture_run_ids: Mapping[date, UUID],
    ) -> DatedReplayCorpus:
        """Validate, order, copy, and content-address a bounded dated corpus."""

        if not isinstance(corpus_id, UUID):
            raise TypeError("corpus_id must be a UUID")
        if not isinstance(captured_at, datetime):
            raise TypeError("captured_at must be a datetime")
        if captured_at.tzinfo is None or captured_at.utcoffset() is None:
            raise ValueError("captured_at must be timezone-aware")
        if isinstance(daily_run_inputs, (str, bytes, bytearray)) or not isinstance(
            daily_run_inputs, Sequence
        ):
            raise TypeError("daily_run_inputs must be a bounded sequence")
        if not 1 <= len(daily_run_inputs) <= _MAX_DAYS:
            raise ValueError(f"daily_run_inputs must contain between 1 and {_MAX_DAYS} days")

        parsed: list[tuple[date, dict[str, JsonValue]]] = []
        seen_dates: set[date] = set()
        for raw_input in daily_run_inputs:
            plain = _json_object(raw_input, label="daily run input")
            simulated_date = _validate_daily_input(plain)
            if simulated_date in seen_dates:
                raise ScenarioError(
                    f"daily_run_inputs contains duplicate date {simulated_date.isoformat()}"
                )
            seen_dates.add(simulated_date)
            parsed.append((simulated_date, plain))

        expected_dates = frozenset(seen_dates)
        if frozenset(capture_run_ids) != expected_dates:
            raise ScenarioError("capture_run_ids must name every simulated date exactly once")
        if any(not isinstance(run_id, UUID) for run_id in capture_run_ids.values()):
            raise TypeError("capture_run_ids values must be UUIDs")

        parsed.sort(key=lambda item: item[0])
        semantic_projection: list[JsonValue] = [plain for _, plain in parsed]
        corpus_digest = _digest(_canonical(semantic_projection))
        days = tuple(
            CorpusDay(
                simulated_date=simulated_date,
                capture_run_id=capture_run_ids[simulated_date],
                run_input=cast(Mapping[str, FrozenJsonValue], _freeze(plain)),
            )
            for simulated_date, plain in parsed
        )
        return cls(
            corpus_id=corpus_id,
            captured_at=captured_at.astimezone(UTC),
            corpus_digest=corpus_digest,
            days=days,
        )


def thaw_json(value: FrozenJsonValue) -> JsonValue:
    """Return a detached mutable JSON value from a deeply frozen corpus value."""

    if isinstance(value, Mapping):
        return {key: thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw_json(item) for item in value]
    return value


def _validate_daily_input(run_input: Mapping[str, JsonValue]) -> date:
    if frozenset(run_input) != _RUN_INPUT_KEYS:
        raise ScenarioError("dated daily run input has missing or additional fields")
    if run_input["schema_version"] != "1.0.0":
        raise ScenarioError("daily run input schema_version must be '1.0.0'")

    world_clock = _mapping(run_input["world_clock"], label="world_clock")
    if world_clock.get("mode") != "synthetic":
        raise ScenarioError("dated replay requires a synthetic WorldClock")
    as_of = _parse_instant(world_clock.get("as_of"), label="world_clock.as_of")

    typed_input = _mapping(run_input["typed_input"], label="typed_input")
    raw_date = typed_input.get("simulated_date")
    if not isinstance(raw_date, str):
        raise ScenarioError("typed_input.simulated_date must be an ISO date")
    try:
        simulated_date = date.fromisoformat(raw_date)
    except ValueError as error:
        raise ScenarioError("typed_input.simulated_date must be an ISO date") from error
    if as_of.date() != simulated_date:
        raise ScenarioError("typed_input.simulated_date must match world_clock.as_of")

    source_snapshot = _mapping(run_input["source_snapshot"], label="source_snapshot")
    generated_at = _parse_instant(
        source_snapshot.get("generated_at"), label="source_snapshot.generated_at"
    )
    if generated_at > as_of:
        raise ScenarioError("source snapshot cannot be generated after world_clock.as_of")
    snapshot_sha256 = source_snapshot.get("sha256")
    snapshot_digest = run_input["source_snapshot_digest"]
    if (
        not isinstance(snapshot_sha256, str)
        or len(snapshot_sha256) != 64
        or not isinstance(snapshot_digest, str)
        or snapshot_digest != f"sha256:{snapshot_sha256}"
    ):
        raise ScenarioError("source snapshot digest fields must agree")
    return simulated_date


def _parse_instant(value: object, *, label: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ScenarioError(f"{label} must be an explicit UTC timestamp")
    try:
        parsed = datetime.fromisoformat(f"{value[:-1]}+00:00")
    except ValueError as error:
        raise ScenarioError(f"{label} must be a valid timestamp") from error
    return parsed.astimezone(UTC)


def _json_object(value: object, *, label: str) -> dict[str, JsonValue]:
    converted = _json_value(value, label=label)
    if not isinstance(converted, dict):
        raise TypeError(f"{label} must be an object")
    return converted


def _json_value(value: object, *, label: str) -> JsonValue:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Mapping):
        result: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{label} keys must be strings")
            result[key] = _json_value(item, label=f"{label}.{key}")
        return result
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_json_value(item, label=label) for item in value]
    raise TypeError(f"{label} must contain JSON values")


def _mapping(value: JsonValue, *, label: str) -> Mapping[str, JsonValue]:
    if not isinstance(value, dict):
        raise ScenarioError(f"{label} must be an object")
    return value


def _freeze(value: JsonValue) -> FrozenJsonValue:
    if isinstance(value, dict):
        frozen = {key: _freeze(item) for key, item in value.items()}
        return MappingProxyType(frozen)
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _canonical(value: object) -> bytes:
    public = import_module("nodetrust_orchestration")
    canonicalize = cast(Callable[[object], object], getattr(public, "canonicalize_rfc8785"))
    result = canonicalize(value)
    if not isinstance(result, bytes):
        raise ScenarioError("the RFC 8785 canonicalizer did not return bytes")
    return result


def _digest(value: bytes) -> str:
    return f"sha256:{hashlib.sha256(value).hexdigest()}"


__all__ = ["CorpusDay", "DatedReplayCorpus"]
