"""Deployment fitness tests for the replay-only INV-104 runtime boundary."""

from __future__ import annotations

import inspect
import socket
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from importlib import import_module
from typing import Literal, NoReturn, Protocol, cast
from uuid import UUID

import pytest
import rfc8785
from hypothesis import given, settings
from hypothesis import strategies as st

_CAPTURE_RUN_ID = UUID("81000000-0000-4000-8000-000000000001")
_REPLAY_RUN_ID = UUID("81000000-0000-4000-8000-000000000002")
_FORBIDDEN_CAPABILITY_WORDS = (
    "capture",
    "live",
    "mode",
    "model",
    "network",
    "source",
    "transport",
)

type _JsonValue = None | bool | int | float | str | list[_JsonValue] | dict[str, _JsonValue]


class _ReadOnlyRecordingStore(Protocol):
    """The only capability available to a replay deployment."""

    def get_exact(self, request_hash: str) -> bytes | None: ...


class _RunEnvelope(Protocol):
    @property
    def mode(self) -> Literal["replay"]: ...

    @property
    def status(self) -> Literal["completed", "incomplete"]: ...


class _ReplayResult(Protocol):
    @property
    def envelope(self) -> _RunEnvelope: ...

    @property
    def semantic_artifact(self) -> Mapping[str, object]: ...


class _ReplayOnlyRunner(Protocol):
    def run_one_day(
        self,
        run_input: Mapping[str, object],
        *,
        run_id: UUID,
        replay_of: UUID,
        execution_order: Sequence[str],
    ) -> _ReplayResult: ...


class _ReplayOnlyRunnerFactory(Protocol):
    def __call__(self, *, recordings: _ReadOnlyRecordingStore) -> _ReplayOnlyRunner: ...


def _replay_only_factory() -> _ReplayOnlyRunnerFactory:
    public = import_module("nodetrust_simulation")
    candidate = getattr(public, "ReplayOnlyRunner", None)
    assert callable(candidate), (
        "INV-104 requires a public ReplayOnlyRunner composition whose only external "
        "capability is exact recording lookup"
    )
    return cast(_ReplayOnlyRunnerFactory, candidate)


def _canonical_bytes(value: object) -> bytes:
    return rfc8785.dumps(cast(_JsonValue, value))


def _canonical_digest(value: object) -> str:
    return f"sha256:{sha256(_canonical_bytes(value)).hexdigest()}"


@dataclass(frozen=True, slots=True)
class _ReplayFixture:
    run_input: Mapping[str, object]
    request: Mapping[str, object]
    request_hash: str


def _fixture(*, target_ref: str = "company:synthetic:offline") -> _ReplayFixture:
    seed = 104
    config: dict[str, object] = {
        "config_version": "inv-104-v1",
        "day_start": "2026-06-01T00:00:00Z",
        "day_end": "2026-06-02T00:00:00Z",
    }
    config_hash = _canonical_digest(config)
    source_snapshot_digest = _canonical_digest({"snapshot": "inv-104"})
    request: dict[str, object] = {
        "request_id": "source.fetch",
        "kind": "source",
        "provider": "synthetic",
        "version": "1.0.0",
        "role": "researcher",
        "prompt_hash": None,
        "output_schema_hash": _canonical_digest({"schema": "document-version-v1"}),
        "parameters": {"limit": 1},
        "seed": seed,
        "source_snapshot_digest": source_snapshot_digest,
        "config_hash": config_hash,
        "payload": {
            "target_ref": target_ref,
            "as_of": "2026-06-01T23:59:59Z",
        },
    }
    run_input: dict[str, object] = {
        "schema_version": "1.0.0",
        "contract_versions": {
            "claim": "1.0.0",
            "decision": "1.0.0",
            "document_version": "1.0.0",
            "evidence": "1.0.0",
            "evidence_proposal": "1.0.0",
            "run_envelope": "1.0.0",
        },
        "config": config,
        "config_hash": config_hash,
        "world_clock": {
            "mode": "synthetic",
            "as_of": "2026-06-01T23:59:59Z",
            "day_start": "2026-06-01T00:00:00Z",
            "day_end": "2026-06-02T00:00:00Z",
            "seed": seed,
        },
        "source_snapshot_digest": source_snapshot_digest,
        "seed": seed,
        "typed_input": {"target_ref": target_ref},
        "requests": [request],
    }
    return _ReplayFixture(
        run_input=run_input,
        request=request,
        request_hash=_canonical_digest(request),
    )


@dataclass(slots=True)
class _ExactReadOnlyRecordings:
    records: Mapping[str, bytes]
    lookup_calls: list[str] = field(default_factory=list)

    def get_exact(self, request_hash: str) -> bytes | None:
        self.lookup_calls.append(request_hash)
        return self.records.get(request_hash)


@dataclass(slots=True)
class _LiveCapabilityTripwire:
    calls: int = 0

    def __call__(self, request: Mapping[str, object]) -> bytes:
        del request
        self.calls += 1
        raise AssertionError("a replay-only runtime invoked a live capability")


def _forbidden_public_names(value: object) -> set[str]:
    return {
        name
        for name in dir(value)
        if not name.startswith("_")
        and any(word in name.casefold() for word in _FORBIDDEN_CAPABILITY_WORDS)
    }


def _forbidden_parameter_names(callable_value: Callable[..., object]) -> set[str]:
    return {
        name
        for name in inspect.signature(callable_value).parameters
        if any(word in name.casefold() for word in _FORBIDDEN_CAPABILITY_WORDS)
    }


def _accepts_arbitrary_keywords(callable_value: Callable[..., object]) -> bool:
    return any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in inspect.signature(callable_value).parameters.values()
    )


def _as_mapping(value: object) -> Mapping[str, object]:
    assert isinstance(value, Mapping)
    return cast(Mapping[str, object], value)


def _as_list(value: object) -> list[object]:
    assert isinstance(value, list)
    return cast(list[object], value)


def test_replay_deployment_has_no_live_or_capture_capability_surface() -> None:
    fixture = _fixture()
    recordings = _ExactReadOnlyRecordings(records={fixture.request_hash: _canonical_bytes({})})
    factory = _replay_only_factory()

    assert _forbidden_parameter_names(factory) == set()
    assert not _accepts_arbitrary_keywords(factory)
    runner = factory(recordings=recordings)
    assert _forbidden_public_names(runner) == set()
    assert _forbidden_parameter_names(runner.run_one_day) == set()
    assert not _accepts_arbitrary_keywords(runner.run_one_day)

    tripwire = _LiveCapabilityTripwire()
    unsafe_factory = cast(Callable[..., object], factory)
    with pytest.raises(TypeError):
        unsafe_factory(
            recordings=recordings,
            source_call=tripwire,
            model_call=tripwire,
        )
    assert tripwire.calls == 0

    for forbidden_attribute in ("source_call", "model_call", "mode", "capture"):
        with pytest.raises((AttributeError, TypeError)):
            setattr(runner, forbidden_attribute, tripwire)

    unsafe_run = cast(Callable[..., object], runner.run_one_day)
    with pytest.raises(TypeError):
        unsafe_run(
            fixture.run_input,
            mode="capture",
            run_id=_REPLAY_RUN_ID,
            replay_of=_CAPTURE_RUN_ID,
            execution_order=("source.fetch",),
        )

    replay = runner.run_one_day(
        fixture.run_input,
        run_id=_REPLAY_RUN_ID,
        replay_of=_CAPTURE_RUN_ID,
        execution_order=("source.fetch",),
    )
    assert replay.envelope.mode == "replay"
    assert replay.envelope.status == "completed"
    assert recordings.lookup_calls == [fixture.request_hash]


def _nearby_hash(request_hash: str) -> str:
    replacement = "0" if request_hash[-1] != "0" else "1"
    return f"{request_hash[:-1]}{replacement}"


def _install_network_tripwire(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    attempts: list[str] = []

    def deny_network(*args: object, **kwargs: object) -> NoReturn:
        del args, kwargs
        attempts.append("network")
        raise AssertionError("recording miss fell through to DNS or socket networking")

    for name in (
        "create_connection",
        "getaddrinfo",
        "gethostbyaddr",
        "gethostbyname",
        "gethostbyname_ex",
        "socket",
    ):
        monkeypatch.setattr(socket, name, deny_network)
    return attempts


@settings(max_examples=12, deadline=None)
@given(
    target_suffix=st.text(
        alphabet=st.characters(
            whitelist_categories=("Ll", "Lu", "Nd"),
            min_codepoint=48,
            max_codepoint=122,
        ),
        min_size=1,
        max_size=16,
    )
)
def test_exact_recording_miss_is_incomplete_actionable_and_never_networks(
    target_suffix: str,
) -> None:
    fixture = _fixture(target_ref=f"company:synthetic:{target_suffix}")
    near_match = _nearby_hash(fixture.request_hash)
    recordings = _ExactReadOnlyRecordings(
        records={near_match: _canonical_bytes({"near": "match is not exact"})}
    )
    runner = _replay_only_factory()(recordings=recordings)

    with pytest.MonkeyPatch.context() as monkeypatch:
        network_attempts = _install_network_tripwire(monkeypatch)
        replay = runner.run_one_day(
            fixture.run_input,
            run_id=_REPLAY_RUN_ID,
            replay_of=_CAPTURE_RUN_ID,
            execution_order=("source.fetch",),
        )

    assert recordings.lookup_calls == [fixture.request_hash]
    assert near_match not in recordings.lookup_calls
    assert network_attempts == []
    assert replay.envelope.mode == "replay"
    assert replay.envelope.status == "incomplete"

    failures = _as_list(replay.semantic_artifact["failure_categories"])
    assert len(failures) == 1
    assert _as_mapping(failures[0]) == {
        "code": "recording_miss",
        "missing_request_hash": fixture.request_hash,
        "coverage_impact": {"available_requests": 0, "total_requests": 1},
        "actionable_options": [
            {
                "action": "authorized_capture",
                "request_hash": fixture.request_hash,
                "requires_authorization": True,
            }
        ],
    }
    coverage = [_as_mapping(item) for item in _as_list(replay.semantic_artifact["coverage"])]
    assert {
        "scope": "recordings",
        "status": "incomplete",
        "available_requests": 0,
        "total_requests": 1,
    } in coverage
