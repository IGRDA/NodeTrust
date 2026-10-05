"""Installed one-shot replay process boundary for T381 and INV-104."""

from __future__ import annotations

import ast
import inspect
import io
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib import import_module, metadata, util
from pathlib import Path
from types import ModuleType
from typing import Literal, Protocol, cast
from uuid import UUID

import pytest

_ENTRY_POINT = "nodetrust-replay-runtime"
_ENTRY_POINT_TARGET = "nodetrust_simulation.runtime:main"
_RUN_ID = UUID("94000000-0000-4000-8000-000000000001")
_CAPTURE_RUN_ID = UUID("94000000-0000-4000-8000-000000000002")
_SEMANTIC_DIGEST = f"sha256:{'a' * 64}"
_REQUEST_HASHES = (f"sha256:{'b' * 64}", f"sha256:{'c' * 64}")
_MAX_STDIN_BYTES = 1024 * 1024
_ENVIRONMENT = {
    "NODETRUST_REPLAY_CONFIG_ROOT": "/caller-authorized/config",
    "NODETRUST_REPLAY_CONFIG_PATH": "run-config.json",
    "NODETRUST_REPLAY_SCENARIO_ROOT": "/caller-authorized/scenarios",
    "NODETRUST_REPLAY_SCENARIO_PATH": "one-day.json",
    "NODETRUST_REPLAY_RECORDINGS_ROOT": "/caller-authorized/recordings",
    "NODETRUST_REPLAY_MAX_FILE_BYTES": "65536",
}
_PATH_MARKERS = (
    "/caller-authorized/config",
    "run-config.json",
    "/caller-authorized/scenarios",
    "one-day.json",
    "/caller-authorized/recordings",
)
_FORBIDDEN_IMPORT_ROOTS = {
    "aiohttp",
    "http",
    "httpx",
    "requests",
    "socket",
    "urllib",
}
_FORBIDDEN_CAPABILITY_NAMES = {
    "accept",
    "capture",
    "connect",
    "create_connection",
    "external_call",
    "getaddrinfo",
    "listen",
    "listener",
    "model",
    "serve",
    "serve_forever",
    "server",
    "socket",
    "source",
    "source_call",
    "transport",
}


class _ReplayInvocation(Protocol):
    def __call__(
        self,
        run_input: Mapping[str, object],
        *,
        config_root: Path,
        config_path: str,
        scenario_root: Path,
        scenario_path: str,
        recordings_root: Path,
        run_id: UUID,
        replay_of: UUID,
        execution_order: Sequence[str],
        max_file_bytes: int,
    ) -> _ReplayResult: ...


class _RunEnvelope(Protocol):
    @property
    def run_id(self) -> UUID: ...

    @property
    def mode(self) -> Literal["replay"]: ...

    @property
    def replay_of(self) -> UUID: ...

    @property
    def status(self) -> Literal["completed", "incomplete"]: ...

    @property
    def semantic_digest(self) -> str: ...


class _ReplayResult(Protocol):
    @property
    def envelope(self) -> _RunEnvelope: ...

    @property
    def semantic_artifact(self) -> Mapping[str, object]: ...

    @property
    def semantic_bytes(self) -> bytes: ...

    @property
    def semantic_digest(self) -> str: ...

    @property
    def request_hashes(self) -> tuple[str, ...]: ...


class _RunEnvelopeConstructor(Protocol):
    def __call__(
        self,
        *,
        run_id: UUID,
        mode: Literal["replay"],
        replay_of: UUID,
        status: Literal["completed", "incomplete"],
        semantic_digest: str,
    ) -> _RunEnvelope: ...


class _ReplayResultConstructor(Protocol):
    def __call__(
        self,
        *,
        envelope: _RunEnvelope,
        semantic_artifact: Mapping[str, object],
        semantic_bytes: bytes,
        semantic_digest: str,
        request_hashes: tuple[str, ...],
    ) -> _ReplayResult: ...


@dataclass(frozen=True, slots=True)
class _InvocationCall:
    run_input: Mapping[str, object]
    config_root: Path
    config_path: str
    scenario_root: Path
    scenario_path: str
    recordings_root: Path
    run_id: UUID
    replay_of: UUID
    execution_order: tuple[str, ...]
    max_file_bytes: int


class _FakeInvocation:
    def __init__(self, result: _ReplayResult, *, refusal: Exception | None = None) -> None:
        self._result = result
        self._refusal = refusal
        self.calls: list[_InvocationCall] = []

    def __call__(
        self,
        run_input: Mapping[str, object],
        *,
        config_root: Path,
        config_path: str,
        scenario_root: Path,
        scenario_path: str,
        recordings_root: Path,
        run_id: UUID,
        replay_of: UUID,
        execution_order: Sequence[str],
        max_file_bytes: int,
    ) -> _ReplayResult:
        self.calls.append(
            _InvocationCall(
                run_input=run_input,
                config_root=config_root,
                config_path=config_path,
                scenario_root=scenario_root,
                scenario_path=scenario_path,
                recordings_root=recordings_root,
                run_id=run_id,
                replay_of=replay_of,
                execution_order=tuple(execution_order),
                max_file_bytes=max_file_bytes,
            )
        )
        if self._refusal is not None:
            raise self._refusal
        return self._result


@dataclass(frozen=True, slots=True)
class _ProcessOutcome:
    return_code: int
    stdout: str
    stderr: str


def _runtime_module() -> ModuleType:
    if util.find_spec("nodetrust_simulation.runtime") is None:
        pytest.fail(
            "T381 requires the installed one-shot nodetrust_simulation.runtime adapter",
            pytrace=False,
        )
    return import_module("nodetrust_simulation.runtime")


def _result(status: Literal["completed", "incomplete"]) -> _ReplayResult:
    failure_categories: list[object] = []
    if status == "incomplete":
        failure_categories.append(
            {
                "code": "recording_miss",
                "missing_request_hash": _REQUEST_HASHES[1],
                "actionable_options": [
                    {
                        "action": "authorized_capture",
                        "requires_authorization": True,
                    }
                ],
            }
        )
    artifact: dict[str, object] = {
        "schema": "nodetrust.semantic-artifact",
        "schema_version": "1.0.0",
        "status": status,
        "failure_categories": failure_categories,
        "explicit_unknowns": [{"reason": "desconocido — 東京"}],
    }
    public = import_module("nodetrust_simulation")
    envelope_constructor = cast(_RunEnvelopeConstructor, getattr(public, "RunEnvelope"))
    result_constructor = cast(_ReplayResultConstructor, getattr(public, "ReplayResult"))
    return result_constructor(
        envelope=envelope_constructor(
            run_id=_RUN_ID,
            mode="replay",
            replay_of=_CAPTURE_RUN_ID,
            status=status,
            semantic_digest=_SEMANTIC_DIGEST,
        ),
        semantic_artifact=artifact,
        semantic_bytes=b"semantic bytes are not part of the process projection",
        semantic_digest=_SEMANTIC_DIGEST,
        request_hashes=_REQUEST_HASHES,
    )


def _invocation_object() -> dict[str, object]:
    return {
        "run_input": {
            "schema_version": "1.0.0",
            "typed_input": {"scenario_id": "94000000-0000-4000-8000-000000000003"},
        },
        "run_id": str(_RUN_ID),
        "replay_of": str(_CAPTURE_RUN_ID),
        "execution_order": ["source.fetch", "model.extract"],
    }


def _payload(value: object | None = None) -> bytes:
    invocation = _invocation_object() if value is None else value
    return json.dumps(invocation, ensure_ascii=False, separators=(",", ":")).encode()


def _duplicate_key_payload() -> bytes:
    invocation = _invocation_object()
    return (
        "{"
        f'"run_input":{json.dumps(invocation["run_input"], separators=(",", ":"))},'
        f'"run_id":"{_RUN_ID}",'
        f'"run_id":"{_CAPTURE_RUN_ID}",'
        f'"replay_of":"{_CAPTURE_RUN_ID}",'
        '"execution_order":["source.fetch","model.extract"]'
        "}"
    ).encode()


def _oversized_payload() -> bytes:
    invocation = _invocation_object()
    run_input = cast(dict[str, object], invocation["run_input"])
    run_input["padding"] = "x" * _MAX_STDIN_BYTES
    encoded = _payload(invocation)
    assert len(encoded) > _MAX_STDIN_BYTES
    return encoded


def _replace_replay_environment(
    monkeypatch: pytest.MonkeyPatch,
    environment: Mapping[str, str],
) -> None:
    for key in tuple(os.environ):
        if key.startswith("NODETRUST_REPLAY_"):
            monkeypatch.delenv(key)
    for key, value in environment.items():
        monkeypatch.setenv(key, value)


def _run_runtime(
    monkeypatch: pytest.MonkeyPatch,
    *,
    payload: bytes,
    environment: Mapping[str, str],
    invoke: _ReplayInvocation,
    argv: Sequence[str] = (_ENTRY_POINT,),
) -> _ProcessOutcome:
    runtime = _runtime_module()
    monkeypatch.setattr(runtime, "invoke_file_replay", invoke)
    _replace_replay_environment(monkeypatch, environment)
    monkeypatch.setattr(sys, "argv", list(argv))

    stdin = io.TextIOWrapper(io.BytesIO(payload), encoding="utf-8", errors="strict")
    stdout_bytes = io.BytesIO()
    stderr_bytes = io.BytesIO()
    stdout = io.TextIOWrapper(stdout_bytes, encoding="utf-8", errors="strict")
    stderr = io.TextIOWrapper(stderr_bytes, encoding="utf-8", errors="strict")
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    candidate = getattr(runtime, "main", None)
    assert callable(candidate), "T381 requires nodetrust_simulation.runtime:main"
    return_code = cast(Callable[[], object], candidate)()
    assert type(return_code) is int, "the console entry point must return a process status"
    stdout.flush()
    stderr.flush()
    return _ProcessOutcome(
        return_code=return_code,
        stdout=stdout_bytes.getvalue().decode("utf-8"),
        stderr=stderr_bytes.getvalue().decode("utf-8"),
    )


def _assert_safe_failure(
    outcome: _ProcessOutcome,
    *,
    forbidden: Sequence[str] = (),
) -> None:
    assert outcome.return_code != 0
    assert outcome.stdout == ""
    assert outcome.stderr.strip()
    assert "Traceback" not in outcome.stderr
    assert len(outcome.stderr.encode()) <= 1024
    for marker in (*_PATH_MARKERS, *forbidden):
        assert marker not in outcome.stderr


def _expected_projection(result: _ReplayResult) -> dict[str, object]:
    return {
        "envelope": {
            "run_id": str(result.envelope.run_id),
            "mode": result.envelope.mode,
            "replay_of": str(result.envelope.replay_of),
            "status": result.envelope.status,
            "semantic_digest": result.envelope.semantic_digest,
        },
        "semantic_artifact": result.semantic_artifact,
        "semantic_digest": result.semantic_digest,
        "request_hashes": list(result.request_hashes),
    }


def test_installed_entry_point_and_module_have_only_a_one_shot_replay_boundary() -> None:
    distribution = metadata.distribution("nodetrust-simulation")
    scripts = sorted(
        (entry.name, entry.value)
        for entry in distribution.entry_points
        if entry.group == "console_scripts"
    )
    assert scripts == [(_ENTRY_POINT, _ENTRY_POINT_TARGET)]

    runtime = _runtime_module()
    main = getattr(runtime, "main", None)
    assert callable(main)
    assert inspect.signature(main).parameters == {}
    tree = ast.parse(inspect.getsource(runtime))
    assert not any(isinstance(node, (ast.While, ast.AsyncFor)) for node in ast.walk(tree))

    imported_roots: set[str] = set()
    public_invocation_imported = False
    identifiers: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_roots.update(alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module is not None:
                imported_roots.add(node.module.partition(".")[0])
            if node.module in {None, "nodetrust_simulation"}:
                public_invocation_imported |= any(
                    alias.name == "invoke_file_replay" for alias in node.names
                )
        elif isinstance(node, ast.Name):
            identifiers.add(node.id.casefold())
        elif isinstance(node, ast.Attribute):
            identifiers.add(node.attr.casefold())

    assert public_invocation_imported, "the adapter must delegate through the public composition"
    assert imported_roots.isdisjoint(_FORBIDDEN_IMPORT_ROOTS)
    assert identifiers.isdisjoint(_FORBIDDEN_CAPABILITY_NAMES)


@pytest.mark.parametrize("status", ("completed", "incomplete"))
def test_one_valid_invocation_delegates_once_and_emits_only_the_existing_result(
    monkeypatch: pytest.MonkeyPatch,
    status: Literal["completed", "incomplete"],
) -> None:
    result = _result(status)
    invoke = _FakeInvocation(result)
    invocation = _invocation_object()

    outcome = _run_runtime(
        monkeypatch,
        payload=_payload(invocation),
        environment=_ENVIRONMENT,
        invoke=invoke,
    )

    assert outcome.return_code == 0
    assert outcome.stderr == ""
    assert json.loads(outcome.stdout) == _expected_projection(result)
    assert len(invoke.calls) == 1
    call = invoke.calls[0]
    assert call == _InvocationCall(
        run_input=cast(Mapping[str, object], invocation["run_input"]),
        config_root=Path(_ENVIRONMENT["NODETRUST_REPLAY_CONFIG_ROOT"]),
        config_path=_ENVIRONMENT["NODETRUST_REPLAY_CONFIG_PATH"],
        scenario_root=Path(_ENVIRONMENT["NODETRUST_REPLAY_SCENARIO_ROOT"]),
        scenario_path=_ENVIRONMENT["NODETRUST_REPLAY_SCENARIO_PATH"],
        recordings_root=Path(_ENVIRONMENT["NODETRUST_REPLAY_RECORDINGS_ROOT"]),
        run_id=_RUN_ID,
        replay_of=_CAPTURE_RUN_ID,
        execution_order=("source.fetch", "model.extract"),
        max_file_bytes=65536,
    )


@pytest.mark.parametrize(
    ("case", "payload", "forbidden"),
    (
        pytest.param("eof", b"", (), id="eof"),
        pytest.param("oversize", _oversized_payload(), (), id="oversize"),
        pytest.param(
            "malformed",
            b'{"credential":"stdin-secret-marker",',
            ("stdin-secret-marker",),
            id="malformed",
        ),
        pytest.param("invalid_utf8", b"\xff\xfe", (), id="invalid-utf8"),
        pytest.param("duplicate", _duplicate_key_payload(), (), id="duplicate-key"),
        pytest.param(
            "unknown",
            _payload({**_invocation_object(), "credential": "unknown-secret-marker"}),
            ("unknown-secret-marker",),
            id="unknown-field",
        ),
        pytest.param(
            "invalid_run_id",
            _payload({**_invocation_object(), "run_id": "not-a-uuid"}),
            ("not-a-uuid",),
            id="invalid-run-id",
        ),
        pytest.param(
            "same_run_ids",
            _payload({**_invocation_object(), "replay_of": str(_RUN_ID)}),
            (str(_RUN_ID),),
            id="same-run-ids",
        ),
        pytest.param(
            "duplicate_order",
            _payload(
                {
                    **_invocation_object(),
                    "execution_order": ["source.fetch", "source.fetch"],
                }
            ),
            (),
            id="duplicate-execution-order",
        ),
        pytest.param(
            "non_object_run_input",
            _payload({**_invocation_object(), "run_input": []}),
            (),
            id="non-object-run-input",
        ),
    ),
)
def test_invalid_stdin_is_rejected_before_replay_composition(
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    payload: bytes,
    forbidden: Sequence[str],
) -> None:
    del case
    invoke = _FakeInvocation(_result("completed"))

    outcome = _run_runtime(
        monkeypatch,
        payload=payload,
        environment=_ENVIRONMENT,
        invoke=invoke,
    )

    _assert_safe_failure(outcome, forbidden=forbidden)
    assert invoke.calls == []


@pytest.mark.parametrize(
    "environment",
    (
        pytest.param(
            {
                key: value
                for key, value in _ENVIRONMENT.items()
                if key != "NODETRUST_REPLAY_CONFIG_ROOT"
            },
            id="missing",
        ),
        pytest.param(
            {**_ENVIRONMENT, "NODETRUST_REPLAY_UNDECLARED": "undeclared-value-marker"},
            id="extra",
        ),
        pytest.param(
            {**_ENVIRONMENT, "NODETRUST_REPLAY_API_KEY": "environment-secret-marker"},
            id="secret-like",
        ),
        pytest.param(
            {**_ENVIRONMENT, "NODETRUST_REPLAY_SCENARIO_PATH": ""},
            id="empty",
        ),
        pytest.param(
            {**_ENVIRONMENT, "NODETRUST_REPLAY_MAX_FILE_BYTES": "0"},
            id="zero-limit",
        ),
        pytest.param(
            {**_ENVIRONMENT, "NODETRUST_REPLAY_MAX_FILE_BYTES": "not-an-integer"},
            id="invalid-limit",
        ),
    ),
)
def test_invalid_or_capability_broadening_environment_is_rejected_before_invocation(
    monkeypatch: pytest.MonkeyPatch,
    environment: Mapping[str, str],
) -> None:
    invoke = _FakeInvocation(_result("completed"))

    outcome = _run_runtime(
        monkeypatch,
        payload=_payload(),
        environment=environment,
        invoke=invoke,
    )

    _assert_safe_failure(
        outcome,
        forbidden=(
            "undeclared-value-marker",
            "environment-secret-marker",
            "not-an-integer",
        ),
    )
    assert invoke.calls == []


def test_argv_is_closed_and_composition_refusals_are_genericized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    not_called = _FakeInvocation(_result("completed"))
    argv_outcome = _run_runtime(
        monkeypatch,
        payload=_payload(),
        environment=_ENVIRONMENT,
        invoke=not_called,
        argv=(_ENTRY_POINT, "--config", "/argv-secret-path"),
    )
    _assert_safe_failure(argv_outcome, forbidden=("/argv-secret-path",))
    assert not_called.calls == []

    refusal_marker = "credential=composition-secret-marker"
    refusing = _FakeInvocation(
        _result("completed"),
        refusal=ValueError(
            f"refused {_ENVIRONMENT['NODETRUST_REPLAY_CONFIG_ROOT']} {refusal_marker}"
        ),
    )
    refusal_outcome = _run_runtime(
        monkeypatch,
        payload=_payload(),
        environment=_ENVIRONMENT,
        invoke=refusing,
    )
    _assert_safe_failure(refusal_outcome, forbidden=(refusal_marker,))
    assert len(refusing.calls) == 1


def test_installed_process_rejects_eof_without_exposing_capabilities() -> None:
    executable = shutil.which(_ENTRY_POINT)
    assert executable is not None, f"{_ENTRY_POINT} must be installed"
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("NODETRUST_REPLAY_")
    }
    environment.update(_ENVIRONMENT)

    completed = subprocess.run(
        [executable],
        input=b"",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=environment,
        check=False,
        timeout=10,
    )

    outcome = _ProcessOutcome(
        return_code=completed.returncode,
        stdout=completed.stdout.decode("utf-8"),
        stderr=completed.stderr.decode("utf-8"),
    )
    _assert_safe_failure(outcome)
