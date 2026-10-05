"""Public file-backed replay invocation contract for T372 and INV-104."""

from __future__ import annotations

import inspect
import json
import socket
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import Literal, NoReturn, Protocol, cast
from uuid import UUID

import pytest
import rfc8785

_CAPTURE_RUN_ID = UUID("82000000-0000-4000-8000-000000000001")
_REPLAY_RUN_ID = UUID("82000000-0000-4000-8000-000000000002")
_MAX_FILE_BYTES = 64 * 1024
_CONFIG_NAME = "run-config.json"
_SCENARIO_NAME = "scenario.json"
_MANIFEST_NAME = "manifest.json"
_FORBIDDEN_CAPABILITY_WORDS = (
    "capture",
    "live",
    "mode",
    "model",
    "network",
    "source_call",
    "transport",
)
_CONFIG_PROJECTION = (
    "schema_version",
    "canonicalization_version",
    "software",
    "world_clock",
    "source_policy",
    "model_assignments",
    "extraction_policy",
    "resolution_policy",
    "adjudication_policy",
    "budgets",
    "semaphores",
    "orchestration",
    "storage",
    "recording",
    "scope",
)

type _JsonValue = None | bool | int | float | str | list[_JsonValue] | dict[str, _JsonValue]


class _RunEnvelope(Protocol):
    @property
    def mode(self) -> Literal["replay"]: ...

    @property
    def replay_of(self) -> UUID: ...

    @property
    def status(self) -> Literal["completed", "incomplete"]: ...


class _ReplayResult(Protocol):
    @property
    def envelope(self) -> _RunEnvelope: ...

    @property
    def semantic_artifact(self) -> Mapping[str, object]: ...

    @property
    def request_hashes(self) -> tuple[str, ...]: ...


class _FileReplayInvocation(Protocol):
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


def _file_replay_invocation() -> _FileReplayInvocation:
    public = import_module("nodetrust_simulation")
    candidate = getattr(public, "invoke_file_replay", None)
    assert callable(candidate), (
        "T372 requires a public invoke_file_replay composition over ReplayOnlyRunner"
    )
    return cast(_FileReplayInvocation, candidate)


def _canonical_bytes(value: object) -> bytes:
    return rfc8785.dumps(cast(_JsonValue, value))


def _hex_digest(value: bytes) -> str:
    return sha256(value).hexdigest()


def _artifact_digest(value: object) -> str:
    return f"sha256:{_hex_digest(_canonical_bytes(value))}"


def _write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )


def _mapping(value: object) -> Mapping[str, object]:
    assert isinstance(value, Mapping)
    return cast(Mapping[str, object], value)


def _mutable_mapping(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast(dict[str, object], value)


def _list(value: object) -> list[object]:
    assert isinstance(value, list)
    return cast(list[object], value)


def _model_assignment(role: str, provider: str, seed: int) -> dict[str, object]:
    digest = _hex_digest(f"{role}-v1".encode())
    return {
        "role": role,
        "provider": provider,
        "model": f"offline-{role}",
        "version": "1.0.0",
        "prompt": {"path": f"prompts/{role}.txt", "version": "1.0.0", "sha256": digest},
        "schema": {"id": f"schema:{role}", "version": "1.0.0", "sha256": digest},
        "parameters": {
            "temperature": 0,
            "top_p": 1,
            "max_output_tokens": 128,
            "seed": seed,
        },
        "fallback_policy": "forbid",
    }


@dataclass(frozen=True, slots=True)
class _InvocationFixture:
    config_root: Path
    scenario_root: Path
    recordings_root: Path
    config: dict[str, object]
    scenario: dict[str, object]
    manifest: dict[str, object]
    run_input: Mapping[str, object]
    request_hash: str
    response_path: Path

    @property
    def config_path(self) -> Path:
        return self.config_root / _CONFIG_NAME

    @property
    def scenario_path(self) -> Path:
        return self.scenario_root / _SCENARIO_NAME

    @property
    def manifest_path(self) -> Path:
        return self.recordings_root / _MANIFEST_NAME


def _fixture(tmp_path: Path) -> _InvocationFixture:
    seed = 104_729
    scenario_id = "83000000-0000-4000-8000-000000000001"
    entity_id = "83000000-0000-4000-8000-000000000002"
    document_id = "83000000-0000-4000-8000-000000000003"
    snapshot_id = "83000000-0000-4000-8000-000000000004"
    injection_id = "83000000-0000-4000-8000-000000000005"
    label_id = "83000000-0000-4000-8000-000000000006"
    snapshot_digest = _hex_digest(b"m1-file-replay-snapshot")
    world_clock: dict[str, object] = {
        "schema_version": "1.0.0",
        "mode": "synthetic",
        "as_of": "2026-06-01T23:59:59Z",
        "seed": seed,
        "provenance": {
            "kind": "scenario",
            "reference": scenario_id,
            "version": "m1-v1",
        },
    }
    scenario: dict[str, object] = {
        "schema_version": "1.0.0",
        "scenario_id": scenario_id,
        "scenario_version": "m1-v1",
        "scenario_digest": "",
        "simulated_date": "2026-06-01",
        "world_clock": world_clock,
        "source_snapshot": {
            "schema_version": "1.0.0",
            "snapshot_id": snapshot_id,
            "snapshot_version": "m1-v1",
            "sha256": snapshot_digest,
            "generated_at": "2026-06-01T00:00:00Z",
            "source_ids": ["83000000-0000-4000-8000-000000000007"],
            "document_version_ids": [document_id],
        },
        "entities": [
            {
                "entity_id": entity_id,
                "fixture_ref": "fixtures/acme.json",
                "fixture_sha256": _hex_digest(b"fictional-acme"),
                "fictional": True,
            }
        ],
        "injections": [
            {
                "injection_id": injection_id,
                "sequence": 0,
                "kind": "ownership_threshold_crossing",
                "occurs_at": "2026-06-01T12:00:00Z",
                "affected_entity_ids": [entity_id],
                "document_version_ids": [document_id],
                "fixture_sha256": _hex_digest(b"ownership-crossing"),
            }
        ],
        "expected_label_source": {
            "kind": "synthetic_oracle",
            "artifact_id": label_id,
            "schema_version": "1.0.0",
            "sha256": _hex_digest(b"opaque-labels"),
            "access_scope": "evaluator_only",
        },
    }
    scenario["scenario_digest"] = _hex_digest(
        _canonical_bytes({key: value for key, value in scenario.items() if key != "scenario_digest"})
    )

    request: dict[str, object] = {
        "request_id": "source.fetch",
        "kind": "source",
        "provider": "synthetic",
        "version": "1.0.0",
        "role": "researcher",
        "prompt_hash": None,
        "output_schema_hash": _artifact_digest({"schema": "document-version-v1"}),
        "parameters": {"limit": 1},
        "seed": seed,
        "source_snapshot_digest": f"sha256:{snapshot_digest}",
        "payload": {"scenario_id": scenario_id, "as_of": world_clock["as_of"]},
    }
    request_hash = _artifact_digest(request)
    response = _canonical_bytes({})
    manifest: dict[str, object] = {
        "schema_version": "1.0.0",
        "recordings": [
            {
                "request_hash": request_hash,
                "response_sha256": _hex_digest(response),
            }
        ],
    }
    recording_set_digest = _hex_digest(_canonical_bytes(manifest))
    config: dict[str, object] = {
        "config_hash": "",
        "schema_version": "1.0.0",
        "canonicalization_version": "RFC8785-1.0.0",
        "software": {
            "code_commit": "a" * 40,
            "dependency_lock_digest": _hex_digest(b"lock-v1"),
        },
        "world_clock": world_clock,
        "source_policy": {
            "policy_version": "m1-v1",
            "snapshot_digest": snapshot_digest,
            "adapters": [{"adapter": "synthetic", "version": "1.0.0", "enabled": True}],
            "denied_adapters": [],
        },
        "model_assignments": [
            _model_assignment("adjudicator", "offline-a", seed),
            _model_assignment("extractor", "offline-a", seed),
            _model_assignment("judge", "offline-b", seed),
            _model_assignment("planner", "offline-a", seed),
            _model_assignment("researcher", "offline-a", seed),
            _model_assignment("resolver", "offline-a", seed),
        ],
        "extraction_policy": {
            "adapter": "extract-v1",
            "adapter_version": "1.0.0",
            "policy_version": "1.0.0",
            "predicate_registry_version": "1.0.0",
            "max_claims_per_document": 16,
        },
        "resolution_policy": {
            "adapter": "resolve-v1",
            "adapter_version": "1.0.0",
            "policy_version": "1.0.0",
            "merge_threshold_bps": 9_000,
            "abstain_below_bps": 6_000,
        },
        "adjudication_policy": {
            "adapter": "adjudicate-v1",
            "adapter_version": "1.0.0",
            "policy_version": "1.0.0",
            "evidence_bar_version": "1.0.0",
            "acceptance_threshold_bps": 8_000,
            "minimum_independence_groups": 1,
        },
        "budgets": {
            "max_source_requests": 1,
            "max_model_requests": 2,
            "max_tokens": 1_024,
            "max_cost_microusd": 0,
            "max_run_seconds": 30,
            "max_task_seconds": 10,
        },
        "semaphores": {
            "global_research": 1,
            "model_calls": 1,
            "per_source": [
                {"adapter": "synthetic", "max_concurrency": 1, "requests_per_minute": 1}
            ],
        },
        "orchestration": {
            "adapter": "orchestrator-v1",
            "adapter_version": "1.0.0",
            "research_adapter": "research-v1",
            "research_adapter_version": "1.0.0",
            "concurrency_mode": "deterministic",
            "retry": {"max_attempts": 1, "backoff_ms": 0, "jitter": "none"},
            "claimset_key_manifest": {
                "manifest_version": "1.0.0",
                "keys": [
                    {
                        "key_id": "m1-test-key",
                        "public_key": "A" * 43,
                        "valid_from": "2026-01-01T00:00:00Z",
                        "valid_to": None,
                        "state": "active",
                    }
                ],
            },
        },
        "storage": {
            "adapter": "postgres",
            "adapter_version": "1.0.0",
            "migration_version": "m1",
            "mailbox_format_version": "1.0.0",
            "projection_version": "1.0.0",
        },
        "recording": {
            "mode": "replay",
            "format_version": "1.0.0",
            "recording_set_digest": recording_set_digest,
            "capture_responses": False,
            "network_policy": "deny",
            "on_miss": "incomplete",
        },
        "scope": {
            "feature_ids": ["BEH-034"],
            "query_classes": ["PROFILE"],
            "dataset_version": _hex_digest(b"dataset-v1"),
            "target_set_digest": _hex_digest(_canonical_bytes([entity_id])),
        },
    }
    config_projection = {key: config[key] for key in _CONFIG_PROJECTION}
    config["config_hash"] = _hex_digest(_canonical_bytes(config_projection))

    config_root = tmp_path / "config"
    scenario_root = tmp_path / "scenario"
    recordings_root = tmp_path / "recordings"
    config_root.mkdir()
    scenario_root.mkdir()
    recordings_root.mkdir()
    _write_json(config_root / _CONFIG_NAME, config)
    _write_json(scenario_root / _SCENARIO_NAME, scenario)
    _write_json(recordings_root / _MANIFEST_NAME, manifest)
    response_path = recordings_root / request_hash.removeprefix("sha256:")
    response_path.write_bytes(response)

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
        "config_hash": config["config_hash"],
        "world_clock": world_clock,
        "source_snapshot_digest": f"sha256:{snapshot_digest}",
        "seed": seed,
        "typed_input": {"scenario_id": scenario_id},
        "requests": [request],
    }
    return _InvocationFixture(
        config_root=config_root,
        scenario_root=scenario_root,
        recordings_root=recordings_root,
        config=config,
        scenario=scenario,
        manifest=manifest,
        run_input=run_input,
        request_hash=request_hash,
        response_path=response_path,
    )


def _invoke(
    fixture: _InvocationFixture,
    *,
    config_path: str = _CONFIG_NAME,
    scenario_path: str = _SCENARIO_NAME,
    max_file_bytes: int = _MAX_FILE_BYTES,
) -> _ReplayResult:
    return _file_replay_invocation()(
        fixture.run_input,
        config_root=fixture.config_root,
        config_path=config_path,
        scenario_root=fixture.scenario_root,
        scenario_path=scenario_path,
        recordings_root=fixture.recordings_root,
        run_id=_REPLAY_RUN_ID,
        replay_of=_CAPTURE_RUN_ID,
        execution_order=("source.fetch",),
        max_file_bytes=max_file_bytes,
    )


def _install_network_tripwire(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    attempts: list[str] = []

    def deny_network(*args: object, **kwargs: object) -> NoReturn:
        del args, kwargs
        attempts.append("network")
        raise AssertionError("file replay attempted DNS or socket networking")

    for name in ("create_connection", "getaddrinfo", "socket"):
        monkeypatch.setattr(socket, name, deny_network)
    return attempts


def _recording_snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.iterdir())
        if path.is_file()
    }


def test_file_replay_uses_only_pinned_files_and_preserves_the_recording_set(
    tmp_path: Path,
) -> None:
    fixture = _fixture(tmp_path)
    invoke = _file_replay_invocation()
    parameters = inspect.signature(cast(Callable[..., object], invoke)).parameters
    assert not any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values())
    assert not {
        name
        for name in parameters
        if any(word in name.casefold() for word in _FORBIDDEN_CAPABILITY_WORDS)
    }
    assert {
        "config_root",
        "config_path",
        "scenario_root",
        "scenario_path",
        "recordings_root",
        "max_file_bytes",
    }.issubset(parameters)
    before = _recording_snapshot(fixture.recordings_root)

    with pytest.MonkeyPatch.context() as monkeypatch:
        network_attempts = _install_network_tripwire(monkeypatch)
        replay = _invoke(fixture)

    assert network_attempts == []
    assert _recording_snapshot(fixture.recordings_root) == before
    assert replay.envelope.mode == "replay"
    assert replay.envelope.replay_of == _CAPTURE_RUN_ID
    assert replay.envelope.status == "completed"
    assert replay.request_hashes == (fixture.request_hash,)
    assert replay.semantic_artifact["config_hash"] == fixture.config["config_hash"]
    assert replay.semantic_artifact["world_clock"] == fixture.scenario["world_clock"]


def test_missing_exact_recording_remains_an_explicit_offline_incomplete_outcome(
    tmp_path: Path,
) -> None:
    fixture = _fixture(tmp_path)
    fixture.response_path.unlink()

    with pytest.MonkeyPatch.context() as monkeypatch:
        network_attempts = _install_network_tripwire(monkeypatch)
        replay = _invoke(fixture)

    assert network_attempts == []
    assert replay.envelope.status == "incomplete"
    failures = _list(replay.semantic_artifact["failure_categories"])
    assert len(failures) == 1
    failure = _mapping(failures[0])
    assert failure["code"] == "recording_miss"
    assert failure["missing_request_hash"] == fixture.request_hash


@pytest.mark.parametrize(
    "case",
    (
        "config_traversal",
        "scenario_traversal",
        "config_symlink",
        "scenario_symlink",
        "manifest_symlink",
        "recording_symlink",
        "config_tamper",
        "scenario_tamper",
        "config_scenario_mismatch",
        "recording_tamper",
        "extra_recording",
        "non_regular_config",
        "oversized_artifact",
    ),
)
def test_file_replay_fails_closed_before_execution(
    tmp_path: Path,
    case: str,
) -> None:
    fixture = _fixture(tmp_path)
    config_path = _CONFIG_NAME
    scenario_path = _SCENARIO_NAME
    max_file_bytes = _MAX_FILE_BYTES

    if case == "config_traversal":
        outside = tmp_path / "outside-config.json"
        _write_json(outside, fixture.config)
        config_path = "../outside-config.json"
    elif case == "scenario_traversal":
        outside = tmp_path / "outside-scenario.json"
        _write_json(outside, fixture.scenario)
        scenario_path = "../outside-scenario.json"
    elif case == "config_symlink":
        outside = tmp_path / "outside-config.json"
        _write_json(outside, fixture.config)
        fixture.config_path.unlink()
        fixture.config_path.symlink_to(outside)
    elif case == "scenario_symlink":
        outside = tmp_path / "outside-scenario.json"
        _write_json(outside, fixture.scenario)
        fixture.scenario_path.unlink()
        fixture.scenario_path.symlink_to(outside)
    elif case == "manifest_symlink":
        outside = tmp_path / "outside-manifest.json"
        _write_json(outside, fixture.manifest)
        fixture.manifest_path.unlink()
        fixture.manifest_path.symlink_to(outside)
    elif case == "recording_symlink":
        outside = tmp_path / "outside-response"
        outside.write_bytes(fixture.response_path.read_bytes())
        fixture.response_path.unlink()
        fixture.response_path.symlink_to(outside)
    elif case == "config_tamper":
        tampered = deepcopy(fixture.config)
        _mutable_mapping(tampered["budgets"])["max_tokens"] = 2_048
        _write_json(fixture.config_path, tampered)
    elif case == "scenario_tamper":
        tampered = deepcopy(fixture.scenario)
        _mutable_mapping(_list(tampered["injections"])[0])["sequence"] = 1
        _write_json(fixture.scenario_path, tampered)
    elif case == "config_scenario_mismatch":
        mismatched = deepcopy(fixture.scenario)
        _mutable_mapping(mismatched["world_clock"])["seed"] = 7
        mismatched["scenario_digest"] = _hex_digest(
            _canonical_bytes(
                {key: value for key, value in mismatched.items() if key != "scenario_digest"}
            )
        )
        _write_json(fixture.scenario_path, mismatched)
    elif case == "recording_tamper":
        fixture.response_path.write_bytes(_canonical_bytes({"tampered": True}))
    elif case == "extra_recording":
        (fixture.recordings_root / ("f" * 64)).write_bytes(_canonical_bytes({}))
    elif case == "non_regular_config":
        fixture.config_path.unlink()
        fixture.config_path.mkdir()
    elif case == "oversized_artifact":
        max_file_bytes = 32
    else:
        pytest.fail(f"unknown boundary case: {case}")

    with pytest.MonkeyPatch.context() as monkeypatch:
        network_attempts = _install_network_tripwire(monkeypatch)
        with pytest.raises((OSError, RuntimeError, ValueError)):
            _invoke(
                fixture,
                config_path=config_path,
                scenario_path=scenario_path,
                max_file_bytes=max_file_bytes,
            )

    assert network_attempts == []
