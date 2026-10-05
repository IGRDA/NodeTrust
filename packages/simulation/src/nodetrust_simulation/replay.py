"""Exact, network-denied capture/replay for a bounded synthetic day."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from importlib import import_module
from typing import Literal, Protocol, cast
from uuid import UUID

from .scenario import ScenarioError, validate_one_day_input

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]


class RecordingStore(Protocol):
    """Immutable exact-hash recording storage."""

    def get_exact(self, request_hash: str) -> bytes | None: ...

    def put(self, request_hash: str, response: bytes) -> None: ...


class ExternalCall(Protocol):
    """A capture-only Source or model transport."""

    def __call__(self, request: Mapping[str, object]) -> bytes: ...


class _ExactRecordingLookup(Protocol):
    """The complete external capability surface of an offline replay."""

    def get_exact(self, request_hash: str) -> bytes | None: ...


@dataclass(frozen=True, slots=True)
class RunEnvelope:
    """Attempt identity, deliberately separate from semantic identity."""

    run_id: UUID
    mode: Literal["capture", "replay"]
    replay_of: UUID | None
    status: Literal["completed", "incomplete"]
    semantic_digest: str


@dataclass(frozen=True, slots=True)
class ReplayResult:
    """One immutable attempt envelope plus its canonical semantic outcome."""

    envelope: RunEnvelope
    semantic_artifact: Mapping[str, object]
    semantic_bytes: bytes
    semantic_digest: str
    request_hashes: tuple[str, ...]


class ReplayOnlyRunner:
    """Network-incapable replay composition backed only by exact recordings."""

    __slots__ = ("_recordings",)

    def __init__(self, *, recordings: _ExactRecordingLookup) -> None:
        self._recordings = recordings

    def run_one_day(
        self,
        run_input: Mapping[str, object],
        *,
        run_id: UUID,
        replay_of: UUID,
        execution_order: Sequence[str],
    ) -> ReplayResult:
        """Execute one bounded day without possessing a live-call capability."""

        return _run_replay_one_day(
            recordings=self._recordings,
            run_input=run_input,
            run_id=run_id,
            replay_of=replay_of,
            execution_order=execution_order,
        )


class ReplayRunner:
    """Capture responses once or replay them through exact offline lookup."""

    def __init__(
        self,
        *,
        recordings: RecordingStore,
        source_call: ExternalCall,
        model_call: ExternalCall,
    ) -> None:
        self._recordings = recordings
        self._source_call = source_call
        self._model_call = model_call

    def run_one_day(
        self,
        run_input: Mapping[str, object],
        *,
        mode: Literal["capture", "replay"],
        run_id: UUID,
        replay_of: UUID | None,
        execution_order: Sequence[str],
    ) -> ReplayResult:
        """Execute a bounded day with stable ordering and exact request identity."""

        if mode == "replay":
            return _run_replay_one_day(
                recordings=self._recordings,
                run_input=run_input,
                run_id=run_id,
                replay_of=replay_of,
                execution_order=execution_order,
            )

        requests = validate_one_day_input(run_input)
        self._validate_attempt(mode=mode, run_id=run_id, replay_of=replay_of)
        by_id = {cast(str, request["request_id"]): request for request in requests}
        if len(execution_order) != len(by_id) or set(execution_order) != set(by_id):
            raise ScenarioError("execution_order must name every request exactly once")

        config = _mapping(run_input["config"], "config")
        config_hash = _digest(_canonical(config))
        if run_input["config_hash"] != config_hash:
            raise ScenarioError("config_hash does not match the canonical configuration")

        request_hash_by_id = {
            request_id: _digest(_canonical(request)) for request_id, request in by_id.items()
        }
        response_by_id: dict[str, bytes] = {}
        missing: list[str] = []
        for request_id in execution_order:
            request = by_id[request_id]
            request_hash = request_hash_by_id[request_id]
            kind = request.get("kind")
            if kind == "source":
                response = self._source_call(request)
            elif kind == "model":
                response = self._model_call(request)
            else:
                raise ScenarioError(f"request {request_id!r} has an unsupported kind")
            if not isinstance(response, bytes):
                raise ScenarioError("capture transports must return exact response bytes")
            self._recordings.put(request_hash, response)
            response_by_id[request_id] = response

        artifact = self._semantic_artifact(
            run_input,
            by_id=by_id,
            request_hash_by_id=request_hash_by_id,
            response_by_id=response_by_id,
            missing=missing,
        )
        semantic_bytes = _canonical(artifact)
        semantic_digest = _digest(semantic_bytes)
        status: Literal["completed", "incomplete"] = "incomplete" if missing else "completed"
        envelope = RunEnvelope(
            run_id=run_id,
            mode=mode,
            replay_of=replay_of,
            status=status,
            semantic_digest=semantic_digest,
        )
        return ReplayResult(
            envelope=envelope,
            semantic_artifact=deepcopy(artifact),
            semantic_bytes=semantic_bytes,
            semantic_digest=semantic_digest,
            request_hashes=tuple(sorted(request_hash_by_id.values())),
        )

    @staticmethod
    def _validate_attempt(
        *,
        mode: Literal["capture", "replay"],
        run_id: UUID,
        replay_of: UUID | None,
    ) -> None:
        if mode == "capture" and replay_of is not None:
            raise ScenarioError("a capture attempt cannot replay another run")
        if mode == "replay" and (replay_of is None or replay_of == run_id):
            raise ScenarioError("a replay requires a distinct captured run identity")

    @staticmethod
    def _semantic_artifact(
        run_input: Mapping[str, object],
        *,
        by_id: Mapping[str, Mapping[str, object]],
        request_hash_by_id: Mapping[str, str],
        response_by_id: Mapping[str, bytes],
        missing: Sequence[str],
    ) -> dict[str, object]:
        fragments = {
            request_id: _response_fragment(response)
            for request_id, response in response_by_id.items()
        }
        typed_output_order = (
            "documents",
            "claims",
            "evidence_proposals",
            "evidence_spans",
            "decisions",
            "accepted_fact_changes",
        )
        typed_outputs: dict[str, list[object]] = {}
        for output_name in typed_output_order:
            values: list[object] = []
            for request_id in sorted(fragments):
                fragment_outputs = _mapping(
                    fragments[request_id].get("typed_outputs", {}),
                    f"response {request_id}.typed_outputs",
                )
                raw = fragment_outputs.get(output_name)
                if raw is None:
                    continue
                values.extend(_list(raw, f"response {request_id}.{output_name}"))
            if values or any(
                output_name in _mapping(fragment.get("typed_outputs", {}), "response.typed_outputs")
                for fragment in fragments.values()
            ):
                typed_outputs[output_name] = _stable_values(values)

        recording_pairs = [
            {
                "request_hash": request_hash_by_id[request_id],
                "response_digest": _digest(response),
            }
            for request_id, response in response_by_id.items()
        ]
        recording_pairs.sort(key=lambda pair: pair["request_hash"])
        coverage = _collect_list(fragments, "coverage")
        failures: list[object] = []
        if missing:
            total = len(by_id)
            available = total - len(missing)
            for request_hash in sorted(missing):
                failures.append(
                    {
                        "code": "recording_miss",
                        "missing_request_hash": request_hash,
                        "coverage_impact": {
                            "available_requests": available,
                            "total_requests": total,
                        },
                        "actionable_options": [
                            {
                                "action": "authorized_capture",
                                "request_hash": request_hash,
                                "requires_authorization": True,
                            }
                        ],
                    }
                )
            coverage.append(
                {
                    "scope": "recordings",
                    "status": "incomplete",
                    "available_requests": available,
                    "total_requests": total,
                }
            )

        return {
            "schema": "nodetrust.semantic-artifact",
            "schema_version": "1.0.0",
            "contract_versions": deepcopy(run_input["contract_versions"]),
            "config_hash": run_input["config_hash"],
            "world_clock": deepcopy(run_input["world_clock"]),
            "source_snapshot_digest": run_input["source_snapshot_digest"],
            "recording_set_digest": _digest(_canonical(recording_pairs)),
            "request_hashes": sorted(request_hash_by_id.values()),
            "seed": run_input["seed"],
            "typed_input": deepcopy(run_input["typed_input"]),
            "typed_outputs": typed_outputs,
            "coverage": _stable_values(coverage),
            "explicit_unknowns": _collect_list(fragments, "explicit_unknowns"),
            "open_questions": _collect_list(fragments, "open_questions"),
            "failure_categories": failures,
            "source_digests": _stable_values(_collect_list(fragments, "source_digests")),
            "status": "incomplete" if missing else "completed",
        }


def _run_replay_one_day(
    *,
    recordings: _ExactRecordingLookup,
    run_input: Mapping[str, object],
    run_id: UUID,
    replay_of: UUID | None,
    execution_order: Sequence[str],
) -> ReplayResult:
    """Run through exact lookups only; a miss remains an explicit outcome."""

    requests = validate_one_day_input(run_input)
    ReplayRunner._validate_attempt(mode="replay", run_id=run_id, replay_of=replay_of)
    by_id = {cast(str, request["request_id"]): request for request in requests}
    if len(execution_order) != len(by_id) or set(execution_order) != set(by_id):
        raise ScenarioError("execution_order must name every request exactly once")

    config = _mapping(run_input["config"], "config")
    config_hash = _digest(_canonical(config))
    if run_input["config_hash"] != config_hash:
        raise ScenarioError("config_hash does not match the canonical configuration")

    request_hash_by_id = {
        request_id: _digest(_canonical(request)) for request_id, request in by_id.items()
    }
    response_by_id: dict[str, bytes] = {}
    missing: list[str] = []
    for request_id in execution_order:
        request_hash = request_hash_by_id[request_id]
        response = recordings.get_exact(request_hash)
        if response is None:
            missing.append(request_hash)
            continue
        response_by_id[request_id] = response

    artifact = ReplayRunner._semantic_artifact(
        run_input,
        by_id=by_id,
        request_hash_by_id=request_hash_by_id,
        response_by_id=response_by_id,
        missing=missing,
    )
    semantic_bytes = _canonical(artifact)
    semantic_digest = _digest(semantic_bytes)
    status: Literal["completed", "incomplete"] = "incomplete" if missing else "completed"
    envelope = RunEnvelope(
        run_id=run_id,
        mode="replay",
        replay_of=replay_of,
        status=status,
        semantic_digest=semantic_digest,
    )
    return ReplayResult(
        envelope=envelope,
        semantic_artifact=deepcopy(artifact),
        semantic_bytes=semantic_bytes,
        semantic_digest=semantic_digest,
        request_hashes=tuple(sorted(request_hash_by_id.values())),
    )


def _canonical(value: object) -> bytes:
    public = import_module("nodetrust_orchestration")
    canonicalize = cast(Callable[[object], object], getattr(public, "canonicalize_rfc8785"))
    result = canonicalize(cast(JsonValue, value))
    if not isinstance(result, bytes):
        raise ScenarioError("the RFC 8785 canonicalizer did not return bytes")
    return result


def _digest(value: bytes) -> str:
    return f"sha256:{hashlib.sha256(value).hexdigest()}"


def _response_fragment(response: bytes) -> Mapping[str, object]:
    try:
        decoded = json.loads(response, object_pairs_hook=_closed_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ScenarioError("a retained response is not valid duplicate-free JSON") from error
    return _mapping(decoded, "response")


def _closed_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ScenarioError(f"duplicate response key {key!r}")
        result[key] = value
    return result


def _mapping(value: object, field: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise ScenarioError(f"{field} must be an object")
    return cast(Mapping[str, object], value)


def _list(value: object, field: str) -> list[object]:
    if not isinstance(value, list):
        raise ScenarioError(f"{field} must be an array")
    return cast(list[object], value)


def _stable_values(values: Sequence[object]) -> list[object]:
    return sorted((deepcopy(value) for value in values), key=_canonical)


def _collect_list(fragments: Mapping[str, Mapping[str, object]], field: str) -> list[object]:
    collected: list[object] = []
    for request_id in sorted(fragments):
        raw = fragments[request_id].get(field, [])
        collected.extend(_list(raw, f"response {request_id}.{field}"))
    return _stable_values(collected)


__all__ = [
    "ExternalCall",
    "RecordingStore",
    "ReplayResult",
    "ReplayOnlyRunner",
    "ReplayRunner",
    "RunEnvelope",
]
