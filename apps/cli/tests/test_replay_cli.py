from __future__ import annotations

import importlib
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Literal, cast
from uuid import UUID

import pytest
import rfc8785
from nodetrust_cli.main import main
from nodetrust_simulation import ReplayResult, RunEnvelope

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CLI_MAIN_MODULE = importlib.import_module("nodetrust_cli.main")
CLI_RUN_MODULE = importlib.import_module("nodetrust_cli.run")
CLI_RUNTIME_MODULE = importlib.import_module("nodetrust_cli.runtime")
SIMULATION_MODULE = importlib.import_module("nodetrust_simulation")

SCENARIO_ID = "83000000-0000-4000-8000-000000000001"
REPLAY_OF = UUID("82000000-0000-4000-8000-000000000001")
EXECUTION_ORDER = ("source.fetch",)
MISSING_REQUEST_HASH = f"sha256:{'b' * 64}"
SECOND_REQUEST_HASH = f"sha256:{'e' * 64}"
COMPLETED_SEMANTIC_DIGEST = f"sha256:{'c' * 64}"
INCOMPLETE_SEMANTIC_DIGEST = f"sha256:{'d' * 64}"
MAX_FILE_BYTES = 65_536
SCENARIO_NAME = f"{SCENARIO_ID}.json"
DESCRIPTOR_NAME = f"{SCENARIO_ID}.replay.json"
CONFIG_NAME = "accepted.json"
MANIFEST_NAME = "manifest.json"
CONFIG_PROJECTION = (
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


def _model_assignment(role: str, provider: str, seed: int) -> dict[str, object]:
    digest = _hex_digest(f"{role}-v1".encode())
    return {
        "role": role,
        "provider": provider,
        "model": f"offline-{role}",
        "version": "1.0.0",
        "prompt": {
            "path": f"prompts/{role}.txt",
            "version": "1.0.0",
            "sha256": digest,
        },
        "schema": {
            "id": f"schema:{role}",
            "version": "1.0.0",
            "sha256": digest,
        },
        "parameters": {
            "temperature": 0,
            "top_p": 1,
            "max_output_tokens": 128,
            "seed": seed,
        },
        "fallback_policy": "forbid",
    }


@dataclass(frozen=True, slots=True)
class _ReplayFiles:
    config_path: Path
    scenario_root: Path
    recordings_root: Path
    descriptor_path: Path
    config: dict[str, object]
    scenario: dict[str, object]
    descriptor: dict[str, object]
    run_input: dict[str, object]
    request_hash: str
    response_path: Path


def _replay_files(tmp_path: Path) -> _ReplayFiles:
    seed = 104_729
    entity_id = "83000000-0000-4000-8000-000000000002"
    document_id = "83000000-0000-4000-8000-000000000003"
    snapshot_id = "83000000-0000-4000-8000-000000000004"
    injection_id = "83000000-0000-4000-8000-000000000005"
    label_id = "83000000-0000-4000-8000-000000000006"
    snapshot_digest = _hex_digest(b"m1-cli-file-replay-snapshot")
    world_clock: dict[str, object] = {
        "schema_version": "1.0.0",
        "mode": "synthetic",
        "as_of": "2026-06-01T23:59:59Z",
        "seed": seed,
        "provenance": {
            "kind": "scenario",
            "reference": SCENARIO_ID,
            "version": "m1-v1",
        },
    }
    scenario: dict[str, object] = {
        "schema_version": "1.0.0",
        "scenario_id": SCENARIO_ID,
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
        _canonical_bytes(
            {key: value for key, value in scenario.items() if key != "scenario_digest"}
        )
    )
    request: dict[str, object] = {
        "request_id": EXECUTION_ORDER[0],
        "kind": "source",
        "provider": "synthetic",
        "version": "1.0.0",
        "role": "researcher",
        "prompt_hash": None,
        "output_schema_hash": _artifact_digest({"schema": "document-version-v1"}),
        "parameters": {"limit": 1},
        "seed": seed,
        "source_snapshot_digest": f"sha256:{snapshot_digest}",
        "payload": {
            "scenario_id": SCENARIO_ID,
            "as_of": world_clock["as_of"],
        },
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
                {
                    "adapter": "synthetic",
                    "max_concurrency": 1,
                    "requests_per_minute": 1,
                }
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
                        "key_id": "m1-cli-test-key",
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
            "recording_set_digest": _hex_digest(_canonical_bytes(manifest)),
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
    config["config_hash"] = _hex_digest(
        _canonical_bytes({key: config[key] for key in CONFIG_PROJECTION})
    )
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
        "typed_input": {"scenario_id": SCENARIO_ID},
        "requests": [request],
    }
    descriptor: dict[str, object] = {
        "run_input": run_input,
        "replay_of": str(REPLAY_OF),
        "execution_order": list(EXECUTION_ORDER),
    }

    config_root = tmp_path / "config"
    scenario_root = tmp_path / "scenarios"
    recordings_root = tmp_path / "recordings"
    config_root.mkdir()
    scenario_root.mkdir()
    recordings_root.mkdir()
    config_path = config_root / CONFIG_NAME
    descriptor_path = scenario_root / DESCRIPTOR_NAME
    _write_json(config_path, config)
    _write_json(scenario_root / SCENARIO_NAME, scenario)
    _write_json(descriptor_path, descriptor)
    _write_json(recordings_root / MANIFEST_NAME, manifest)
    response_path = recordings_root / request_hash.removeprefix("sha256:")
    response_path.write_bytes(response)
    return _ReplayFiles(
        config_path=config_path,
        scenario_root=scenario_root,
        recordings_root=recordings_root,
        descriptor_path=descriptor_path,
        config=config,
        scenario=scenario,
        descriptor=descriptor,
        run_input=run_input,
        request_hash=request_hash,
        response_path=response_path,
    )


def _file_snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.iterdir())
        if path.is_file()
    }


class _ReplayProbeServer(ThreadingHTTPServer):
    daemon_threads = True
    observed_paths: queue.Queue[str]


class _ReplayProbeHandler(BaseHTTPRequestHandler):
    server: _ReplayProbeServer

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self.server.observed_paths.put(self.path)
        body = b'{"legacy_http_replay":true}'
        self.send_response(202)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *args: object) -> None:
        del args


@contextmanager
def _serve_replay_probe() -> Iterator[tuple[str, queue.Queue[str]]]:
    server = _ReplayProbeServer(("127.0.0.1", 0), _ReplayProbeHandler)
    server.observed_paths = queue.Queue()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    assert isinstance(host, str)
    assert isinstance(port, int)
    try:
        yield f"http://{host}:{port}", server.observed_paths
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _closed_environment(overrides: Mapping[str, str]) -> dict[str, str]:
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("NODETRUST_")
    }
    environment.update(overrides)
    return environment


def _run_cli(
    arguments: Sequence[str],
    *,
    environment: Mapping[str, str],
    timeout_seconds: float = 8.0,
) -> subprocess.CompletedProcess[str]:
    executable = shutil.which("nodetrust")
    assert executable is not None, "the installed nodetrust console script is required"
    return subprocess.run(
        [executable, *arguments],
        cwd=REPOSITORY_ROOT,
        env=_closed_environment(environment),
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout_seconds,
    )


def _semantic_artifact(status: str) -> dict[str, object]:
    if status == "completed":
        return {
            "coverage": {"missing_request_hashes": [], "status": "complete"},
            "explicit_unknowns": [],
            "failure_categories": [],
            "schema": "nodetrust.semantic-artifact",
            "schema_version": "1.0.0",
            "status": "completed",
        }
    assert status == "incomplete"
    return {
        "coverage": {
            "missing_request_hashes": [MISSING_REQUEST_HASH],
            "status": "incomplete",
        },
        "explicit_unknowns": [{"reason": "exact recording unavailable"}],
        "failure_categories": [
            {
                "actionable_options": [
                    {
                        "action": "authorized_capture",
                        "requires_authorization": True,
                    }
                ],
                "code": "recording_miss",
                "missing_request_hash": MISSING_REQUEST_HASH,
            }
        ],
        "schema": "nodetrust.semantic-artifact",
        "schema_version": "1.0.0",
        "status": "incomplete",
    }


@dataclass(frozen=True)
class _ReplayInvocation:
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


class _RecordingReplayInvoker:
    def __init__(self, status: str) -> None:
        self.status = status
        self.invocations: list[_ReplayInvocation] = []
        self.last_result: ReplayResult | None = None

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
    ) -> ReplayResult:
        invocation = _ReplayInvocation(
            run_input=dict(run_input),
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
        self.invocations.append(invocation)
        digest = (
            COMPLETED_SEMANTIC_DIGEST if self.status == "completed" else INCOMPLETE_SEMANTIC_DIGEST
        )
        semantic_artifact = _semantic_artifact(self.status)
        result = ReplayResult(
            envelope=RunEnvelope(
                run_id=run_id,
                mode="replay",
                replay_of=replay_of,
                status=cast(Literal["completed", "incomplete"], self.status),
                semantic_digest=digest,
            ),
            semantic_artifact=semantic_artifact,
            semantic_bytes=json.dumps(
                semantic_artifact,
                separators=(",", ":"),
                sort_keys=True,
            ).encode(),
            semantic_digest=digest,
            request_hashes=(MISSING_REQUEST_HASH, SECOND_REQUEST_HASH),
        )
        self.last_result = result
        return result


def _patch_replay_invoker(
    monkeypatch: pytest.MonkeyPatch,
    invoker: _RecordingReplayInvoker,
) -> None:
    for module in (
        CLI_MAIN_MODULE,
        CLI_RUN_MODULE,
        CLI_RUNTIME_MODULE,
        SIMULATION_MODULE,
    ):
        monkeypatch.setattr(module, "invoke_file_replay", invoker, raising=False)


def _set_replay_environment(
    monkeypatch: pytest.MonkeyPatch,
    environment: Mapping[str, str],
) -> None:
    for name in tuple(os.environ):
        if name.startswith("NODETRUST_"):
            monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)


def _result_projection(result: ReplayResult) -> dict[str, object]:
    envelope = asdict(result.envelope)
    envelope["run_id"] = str(result.envelope.run_id)
    envelope["replay_of"] = str(result.envelope.replay_of)
    return {
        "envelope": envelope,
        "request_hashes": list(result.request_hashes),
        "semantic_artifact": dict(result.semantic_artifact),
        "semantic_digest": result.semantic_digest,
    }


@pytest.mark.parametrize("status", ["completed", "incomplete"])
def test_replay_delegates_to_file_composition_and_preserves_its_semantic_result(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    status: str,
) -> None:
    files = _replay_files(tmp_path)
    scenario_before = _file_snapshot(files.scenario_root)
    recordings_before = _file_snapshot(files.recordings_root)
    invoker = _RecordingReplayInvoker(status)
    _patch_replay_invoker(monkeypatch, invoker)

    forbidden_factories: list[str] = []

    def forbid_live_capability(*_args: object, **_kwargs: object) -> object:
        forbidden_factories.append("live")
        raise AssertionError("replay attempted to construct a live capability")

    for module in (CLI_MAIN_MODULE, CLI_RUN_MODULE, CLI_RUNTIME_MODULE):
        for name in (
            "create_source",
            "create_model",
            "create_capture",
            "create_network_client",
        ):
            monkeypatch.setattr(module, name, forbid_live_capability, raising=False)

    with _serve_replay_probe() as (api_base_url, observed_paths):
        _set_replay_environment(
            monkeypatch,
            {
                "NODETRUST_API_BASE_URL": api_base_url,
                "NODETRUST_REPLAY_SCENARIO_ROOT": str(files.scenario_root),
                "NODETRUST_REPLAY_RECORDINGS_ROOT": str(files.recordings_root),
                "NODETRUST_REPLAY_MAX_FILE_BYTES": str(MAX_FILE_BYTES),
            },
        )
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "nodetrust",
                "replay",
                "--scenario",
                SCENARIO_ID,
                "--days",
                "1",
                "--config",
                str(files.config_path),
            ],
        )
        exit_code = main()
        captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""
    assert observed_paths.empty(), "replay must not issue the invented /v1/replays request"
    assert forbidden_factories == []
    assert _file_snapshot(files.scenario_root) == scenario_before
    assert _file_snapshot(files.recordings_root) == recordings_before
    assert len(invoker.invocations) == 1
    invocation = invoker.invocations[0]
    assert invocation.run_input == files.run_input
    assert invocation.config_root == files.config_path.parent.resolve()
    assert invocation.config_path == files.config_path.name
    assert invocation.scenario_root == files.scenario_root.resolve()
    assert invocation.scenario_path == SCENARIO_NAME
    assert invocation.recordings_root == files.recordings_root.resolve()
    assert invocation.replay_of == REPLAY_OF
    assert invocation.run_id != REPLAY_OF
    assert invocation.execution_order == EXECUTION_ORDER
    assert invocation.max_file_bytes == MAX_FILE_BYTES
    assert invoker.last_result is not None
    expected = _result_projection(invoker.last_result)
    assert json.loads(captured.out) == expected
    assert (
        captured.out
        == json.dumps(
            expected,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    )
    if status == "incomplete":
        envelope = cast(dict[str, object], expected["envelope"])
        assert envelope["status"] == "incomplete"
        semantic_artifact = cast(dict[str, object], expected["semantic_artifact"])
        failure_categories = cast(list[dict[str, object]], semantic_artifact["failure_categories"])
        assert failure_categories[0]["code"] == "recording_miss"
        coverage = cast(dict[str, object], semantic_artifact["coverage"])
        assert coverage["missing_request_hashes"] == [MISSING_REQUEST_HASH]


def test_replay_generates_a_fresh_attempt_identity_for_each_invocation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    files = _replay_files(tmp_path)
    invoker = _RecordingReplayInvoker("completed")
    _patch_replay_invoker(monkeypatch, invoker)
    arguments = [
        "nodetrust",
        "replay",
        "--scenario",
        SCENARIO_ID,
        "--days",
        "1",
        "--config",
        str(files.config_path),
    ]

    with _serve_replay_probe() as (api_base_url, observed_paths):
        _set_replay_environment(
            monkeypatch,
            {
                "NODETRUST_API_BASE_URL": api_base_url,
                "NODETRUST_REPLAY_SCENARIO_ROOT": str(files.scenario_root),
                "NODETRUST_REPLAY_RECORDINGS_ROOT": str(files.recordings_root),
                "NODETRUST_REPLAY_MAX_FILE_BYTES": str(MAX_FILE_BYTES),
            },
        )
        for _ in range(2):
            monkeypatch.setattr(sys, "argv", arguments)
            assert main() == 0
            capsys.readouterr()

    assert observed_paths.empty()
    assert len(invoker.invocations) == 2
    first, second = invoker.invocations
    assert first.run_input == second.run_input == files.run_input
    assert first.replay_of == second.replay_of == REPLAY_OF
    assert first.execution_order == second.execution_order == EXECUTION_ORDER
    assert first.run_id != REPLAY_OF
    assert second.run_id != REPLAY_OF
    assert first.run_id != second.run_id


def _install_sitecustomized_replay(
    tmp_path: Path,
) -> tuple[Path, Mapping[str, str]]:
    site_directory = tmp_path / "site"
    site_directory.mkdir()
    invocation_path = tmp_path / "public-composition-invocation.json"
    sitecustomize = site_directory / "sitecustomize.py"
    sitecustomize.write_text(
        "from __future__ import annotations\n"
        "import builtins\n"
        "import json\n"
        "import os\n"
        "from pathlib import Path\n"
        "import nodetrust_simulation\n"
        "_real_invoke = nodetrust_simulation.invoke_file_replay\n"
        "_real_import = builtins.__import__\n"
        "def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):\n"
        "    forbidden = ('nodetrust_sources', 'nodetrust_models', "
        "'nodetrust_simulation.capture')\n"
        "    if name.startswith(forbidden):\n"
        "        raise RuntimeError('live replay capability import forbidden')\n"
        "    return _real_import(name, globals, locals, fromlist, level)\n"
        "builtins.__import__ = _guarded_import\n"
        "def _invoke(run_input, *, config_root, config_path, scenario_root, "
        "scenario_path, recordings_root, run_id, replay_of, execution_order, "
        "max_file_bytes):\n"
        "    invocation = {'run_input': run_input, 'config_root': str(config_root), "
        "'config_path': config_path, 'scenario_root': str(scenario_root), "
        "'scenario_path': scenario_path, 'recordings_root': str(recordings_root), "
        "'run_id': str(run_id), 'replay_of': str(replay_of), "
        "'execution_order': list(execution_order), "
        "'max_file_bytes': max_file_bytes}\n"
        "    Path(os.environ['NODETRUST_TEST_REPLAY_INVOCATION']).write_text("
        "json.dumps(invocation, sort_keys=True))\n"
        "    return _real_invoke(run_input, config_root=config_root, "
        "config_path=config_path, scenario_root=scenario_root, "
        "scenario_path=scenario_path, recordings_root=recordings_root, "
        "run_id=run_id, replay_of=replay_of, execution_order=execution_order, "
        "max_file_bytes=max_file_bytes)\n"
        "nodetrust_simulation.invoke_file_replay = _invoke\n"
    )
    return invocation_path, {
        "PYTHONPATH": str(site_directory),
        "NODETRUST_TEST_REPLAY_INVOCATION": str(invocation_path),
    }


@pytest.mark.parametrize("status", ["completed", "incomplete"])
def test_installed_replay_uses_public_file_composition_without_http_or_live_capabilities(
    tmp_path: Path,
    status: str,
) -> None:
    files = _replay_files(tmp_path)
    if status == "incomplete":
        files.response_path.unlink()
    invocation_path, site_environment = _install_sitecustomized_replay(tmp_path)
    scenario_before = _file_snapshot(files.scenario_root)
    recordings_before = _file_snapshot(files.recordings_root)

    with _serve_replay_probe() as (api_base_url, observed_paths):
        result = _run_cli(
            [
                "replay",
                "--scenario",
                SCENARIO_ID,
                "--days",
                "1",
                "--config",
                str(files.config_path),
            ],
            environment={
                **site_environment,
                "NODETRUST_API_BASE_URL": api_base_url,
                "NODETRUST_REPLAY_SCENARIO_ROOT": str(files.scenario_root),
                "NODETRUST_REPLAY_RECORDINGS_ROOT": str(files.recordings_root),
                "NODETRUST_REPLAY_MAX_FILE_BYTES": str(MAX_FILE_BYTES),
            },
        )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert observed_paths.empty(), "installed replay called /v1/replays"
    assert invocation_path.is_file(), "public invoke_file_replay was not called"
    assert _file_snapshot(files.scenario_root) == scenario_before
    assert _file_snapshot(files.recordings_root) == recordings_before
    invocation = json.loads(invocation_path.read_text())
    assert invocation["run_input"] == files.run_input
    assert invocation["config_root"] == str(files.config_path.parent.resolve())
    assert invocation["config_path"] == files.config_path.name
    assert invocation["scenario_root"] == str(files.scenario_root.resolve())
    assert invocation["scenario_path"] == SCENARIO_NAME
    assert invocation["recordings_root"] == str(files.recordings_root.resolve())
    run_id = UUID(invocation["run_id"])
    replay_of = UUID(invocation["replay_of"])
    assert replay_of == REPLAY_OF
    assert run_id != REPLAY_OF
    assert invocation["execution_order"] == list(EXECUTION_ORDER)
    assert invocation["max_file_bytes"] == MAX_FILE_BYTES

    payload = json.loads(result.stdout)
    assert set(payload) == {
        "envelope",
        "request_hashes",
        "semantic_artifact",
        "semantic_digest",
    }
    envelope = payload["envelope"]
    assert envelope["mode"] == "replay"
    assert envelope["replay_of"] == str(REPLAY_OF)
    assert envelope["run_id"] == str(run_id)
    assert envelope["status"] == status
    assert envelope["semantic_digest"] == payload["semantic_digest"]
    assert payload["request_hashes"] == [files.request_hash]
    assert payload["semantic_artifact"]["config_hash"] == files.config["config_hash"]
    assert payload["semantic_artifact"]["world_clock"] == files.scenario["world_clock"]
    assert (
        result.stdout
        == json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    )
    for path in (
        files.config_path,
        files.scenario_root,
        files.recordings_root,
        files.descriptor_path,
        invocation_path,
    ):
        assert str(path) not in result.stdout
    if status == "incomplete":
        assert payload["envelope"]["status"] == "incomplete"
        failure_categories = payload["semantic_artifact"]["failure_categories"]
        assert len(failure_categories) == 1
        assert failure_categories[0]["code"] == "recording_miss"
        assert failure_categories[0]["missing_request_hash"] == files.request_hash


@pytest.mark.parametrize(
    "case",
    [
        "missing",
        "malformed",
        "unknown-field",
        "missing-field",
        "invalid-value",
        "symlink",
        "oversized",
        "duplicate-key",
        "scenario-identity-mismatch",
        "config-identity-mismatch",
        "execution-identity-mismatch",
    ],
)
def test_installed_replay_rejects_an_invalid_companion_descriptor_before_any_capability(
    tmp_path: Path,
    case: str,
) -> None:
    files = _replay_files(tmp_path)
    descriptor = deepcopy(files.descriptor)
    if case == "missing":
        files.descriptor_path.unlink()
    elif case == "malformed":
        files.descriptor_path.write_text("{", encoding="utf-8")
    elif case == "unknown-field":
        descriptor["run_id"] = "84000000-0000-4000-8000-000000000001"
        _write_json(files.descriptor_path, descriptor)
    elif case == "missing-field":
        descriptor.pop("execution_order")
        _write_json(files.descriptor_path, descriptor)
    elif case == "invalid-value":
        descriptor["replay_of"] = "not-a-uuid"
        _write_json(files.descriptor_path, descriptor)
    elif case == "symlink":
        outside = tmp_path / "outside.replay.json"
        _write_json(outside, descriptor)
        files.descriptor_path.unlink()
        files.descriptor_path.symlink_to(outside)
    elif case == "oversized":
        files.descriptor_path.write_bytes(b" " * (MAX_FILE_BYTES + 1))
    elif case == "duplicate-key":
        files.descriptor_path.write_text(
            "{"
            f'"run_input":{json.dumps(files.run_input, separators=(",", ":"))},'
            f'"replay_of":{json.dumps(str(REPLAY_OF))},'
            f'"replay_of":{json.dumps(str(REPLAY_OF))},'
            f'"execution_order":{json.dumps(list(EXECUTION_ORDER))}'
            "}",
            encoding="utf-8",
        )
    elif case == "scenario-identity-mismatch":
        run_input = cast(dict[str, object], descriptor["run_input"])
        typed_input = cast(dict[str, object], run_input["typed_input"])
        typed_input["scenario_id"] = "84000000-0000-4000-8000-000000000002"
        _write_json(files.descriptor_path, descriptor)
    elif case == "config-identity-mismatch":
        run_input = cast(dict[str, object], descriptor["run_input"])
        run_input["config_hash"] = "0" * 64
        _write_json(files.descriptor_path, descriptor)
    else:
        assert case == "execution-identity-mismatch"
        descriptor["execution_order"] = ["unrecorded.request"]
        _write_json(files.descriptor_path, descriptor)

    invocation_path, site_environment = _install_sitecustomized_replay(tmp_path)

    with _serve_replay_probe() as (api_base_url, observed_paths):
        result = _run_cli(
            [
                "replay",
                "--scenario",
                SCENARIO_ID,
                "--days",
                "1",
                "--config",
                str(files.config_path),
            ],
            environment={
                **site_environment,
                "NODETRUST_API_BASE_URL": api_base_url,
                "NODETRUST_REPLAY_SCENARIO_ROOT": str(files.scenario_root),
                "NODETRUST_REPLAY_RECORDINGS_ROOT": str(files.recordings_root),
                "NODETRUST_REPLAY_MAX_FILE_BYTES": str(MAX_FILE_BYTES),
            },
        )

    assert result.returncode != 0
    assert not invocation_path.exists(), "invalid descriptor reached invoke_file_replay"
    assert observed_paths.empty()
    combined_output = f"{result.stdout}\n{result.stderr}"
    assert "traceback" not in combined_output.lower()
    assert str(tmp_path) not in combined_output


@pytest.mark.parametrize(
    "case",
    [
        "config-missing",
        "config-directory",
        "config-symlink",
        "config-oversized",
        "scenario-traversal",
        "scenario-symlink",
        "recording-root-symlink",
    ],
)
def test_installed_replay_rejects_unbounded_or_nonregular_authorized_paths_without_http(
    tmp_path: Path,
    case: str,
) -> None:
    files = _replay_files(tmp_path)
    config = files.config_path
    scenario_root = files.scenario_root
    recordings_root = files.recordings_root
    scenario_id = SCENARIO_ID

    if case == "config-missing":
        config = tmp_path / "missing.json"
    elif case == "config-directory":
        config = tmp_path / "config-directory"
        config.mkdir()
    elif case == "config-symlink":
        target = tmp_path / "config-target.json"
        _write_json(target, files.config)
        config = tmp_path / "config-link.json"
        config.symlink_to(target)
    elif case == "config-oversized":
        config.write_bytes(b" " * (MAX_FILE_BYTES + 1))
    elif case == "scenario-traversal":
        scenario_id = "../outside"
    elif case == "scenario-symlink":
        target = tmp_path / "outside-scenario.json"
        _write_json(target, files.scenario)
        (scenario_root / SCENARIO_NAME).unlink()
        (scenario_root / SCENARIO_NAME).symlink_to(target)
    else:
        assert case == "recording-root-symlink"
        linked_recordings = tmp_path / "recording-root-link"
        linked_recordings.symlink_to(recordings_root, target_is_directory=True)
        recordings_root = linked_recordings

    with _serve_replay_probe() as (api_base_url, observed_paths):
        result = _run_cli(
            [
                "replay",
                "--scenario",
                scenario_id,
                "--days",
                "1",
                "--config",
                str(config),
            ],
            environment={
                "NODETRUST_API_BASE_URL": api_base_url,
                "NODETRUST_REPLAY_SCENARIO_ROOT": str(scenario_root),
                "NODETRUST_REPLAY_RECORDINGS_ROOT": str(recordings_root),
                "NODETRUST_REPLAY_MAX_FILE_BYTES": str(MAX_FILE_BYTES),
            },
        )

    assert result.returncode != 0
    assert observed_paths.empty(), "invalid local input was redirected to /v1/replays"
    combined_output = f"{result.stdout}\n{result.stderr}"
    assert "traceback" not in combined_output.lower()
    assert str(tmp_path) not in combined_output


@pytest.mark.parametrize("max_file_bytes", ["0", "-1", "not-an-integer"])
def test_replay_rejects_an_invalid_file_bound_before_composition(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    max_file_bytes: str,
) -> None:
    files = _replay_files(tmp_path)
    invoker = _RecordingReplayInvoker("completed")
    _patch_replay_invoker(monkeypatch, invoker)

    with _serve_replay_probe() as (api_base_url, observed_paths):
        _set_replay_environment(
            monkeypatch,
            {
                "NODETRUST_API_BASE_URL": api_base_url,
                "NODETRUST_REPLAY_SCENARIO_ROOT": str(files.scenario_root),
                "NODETRUST_REPLAY_RECORDINGS_ROOT": str(files.recordings_root),
                "NODETRUST_REPLAY_MAX_FILE_BYTES": max_file_bytes,
            },
        )
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "nodetrust",
                "replay",
                "--scenario",
                SCENARIO_ID,
                "--days",
                "1",
                "--config",
                str(files.config_path),
            ],
        )
        exit_code = main()
        captured = capsys.readouterr()

    assert exit_code != 0
    assert invoker.invocations == []
    assert observed_paths.empty()
    assert str(tmp_path) not in f"{captured.out}\n{captured.err}"


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(["--days", "0"], id="zero-days"),
        pytest.param(["--days", "-1"], id="negative-days"),
        pytest.param(["--days", "1.5"], id="noninteger-days"),
        pytest.param(["--days", "2"], id="multi-day-out-of-scope"),
        pytest.param(["--days", "2147483648"], id="unbounded-days"),
        pytest.param(["--scenario", "../outside"], id="scenario-traversal"),
        pytest.param(["--scenario", "/absolute/outside"], id="absolute-scenario"),
        pytest.param(["--config-root", "/argv/config"], id="config-root-argv"),
        pytest.param(["--scenario-root", "/argv/scenarios"], id="scenario-root-argv"),
        pytest.param(
            ["--recording-root", "/argv/recordings"],
            id="recording-root-argv",
        ),
        pytest.param(
            ["--descriptor", "/argv/invocation.replay.json"],
            id="descriptor-argv",
        ),
        pytest.param(
            ["--run-id", "84000000-0000-4000-8000-000000000001"],
            id="run-id-argv",
        ),
        pytest.param(
            ["--replay-of", str(REPLAY_OF)],
            id="replay-lineage-argv",
        ),
        pytest.param(
            ["--execution-order", EXECUTION_ORDER[0]],
            id="execution-order-argv",
        ),
        pytest.param(
            ["--source-url", "https://live-source.invalid"],
            id="live-source-argv",
        ),
        pytest.param(
            ["--model-url", "https://live-model.invalid"],
            id="live-model-argv",
        ),
        pytest.param(["--capture", "true"], id="capture-mode-argv"),
    ],
)
def test_replay_rejects_unbounded_values_and_live_capability_argv_before_composition(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    arguments: list[str],
) -> None:
    files = _replay_files(tmp_path)
    invoker = _RecordingReplayInvoker("completed")
    _patch_replay_invoker(monkeypatch, invoker)

    baseline = [
        "nodetrust",
        "replay",
        "--scenario",
        SCENARIO_ID,
        "--days",
        "1",
        "--config",
        str(files.config_path),
    ]
    option = arguments[0]
    if option in {"--days", "--scenario"}:
        value_index = baseline.index(option) + 1
        baseline[value_index] = arguments[1]
    else:
        baseline.extend(arguments)

    with _serve_replay_probe() as (api_base_url, observed_paths):
        _set_replay_environment(
            monkeypatch,
            {
                "NODETRUST_API_BASE_URL": api_base_url,
                "NODETRUST_REPLAY_SCENARIO_ROOT": str(files.scenario_root),
                "NODETRUST_REPLAY_RECORDINGS_ROOT": str(files.recordings_root),
                "NODETRUST_REPLAY_MAX_FILE_BYTES": str(MAX_FILE_BYTES),
            },
        )
        monkeypatch.setattr(sys, "argv", baseline)
        exit_code = main()
        captured = capsys.readouterr()

    assert exit_code != 0
    assert invoker.invocations == []
    assert observed_paths.empty()
    if option in {
        "--scenario",
        "--config-root",
        "--scenario-root",
        "--recording-root",
        "--descriptor",
        "--run-id",
        "--replay-of",
        "--execution-order",
        "--source-url",
        "--model-url",
    }:
        assert arguments[1] not in f"{captured.out}\n{captured.err}"


TIMELINE_CORPUS_NAME = f"{SCENARIO_ID}.timeline.json"
TIMELINE_FIRST_DATE = date(2026, 6, 1)
TIMELINE_DAY_COUNT = 7
TIMELINE_MAX_RECORDINGS = 32


@dataclass(frozen=True, slots=True)
class _TimelineFiles:
    config_path: Path
    corpus_root: Path
    recordings_root: Path
    checkpoints_root: Path
    descriptor_path: Path
    dates: tuple[date, ...]
    capture_run_ids: Mapping[date, UUID]
    corpus_digest: str


def _timeline_files(tmp_path: Path) -> _TimelineFiles:
    one_day = _replay_files(tmp_path)
    dates = tuple(
        TIMELINE_FIRST_DATE + timedelta(days=offset)
        for offset in range(TIMELINE_DAY_COUNT)
    )
    capture_run_ids = {
        simulated_date: UUID(f"85000000-0000-4000-8000-{offset + 1:012d}")
        for offset, simulated_date in enumerate(dates)
    }
    timeline_config = {
        key: deepcopy(one_day.config[key]) for key in CONFIG_PROJECTION
    }
    timeline_config_hash = _artifact_digest(timeline_config)
    days: list[dict[str, object]] = []
    daily_inputs: list[dict[str, object]] = []
    for simulated_date in dates:
        run_input = deepcopy(one_day.run_input)
        run_input["config"] = deepcopy(timeline_config)
        run_input["config_hash"] = timeline_config_hash
        run_input["world_clock"] = deepcopy(one_day.run_input["world_clock"])
        clock = cast(dict[str, object], run_input["world_clock"])
        clock["as_of"] = f"{simulated_date.isoformat()}T23:59:59Z"
        run_input["source_snapshot"] = deepcopy(one_day.scenario["source_snapshot"])
        run_input["typed_input"] = {
            "scenario_id": SCENARIO_ID,
            "simulated_date": simulated_date.isoformat(),
        }
        requests = cast(list[dict[str, object]], run_input["requests"])
        payload = cast(dict[str, object], requests[0]["payload"])
        payload["as_of"] = clock["as_of"]
        daily_inputs.append(run_input)
        days.append(
            {
                "simulated_date": simulated_date.isoformat(),
                "capture_run_id": str(capture_run_ids[simulated_date]),
                "run_input": run_input,
            }
        )

    manifest = json.loads(
        (one_day.recordings_root / MANIFEST_NAME).read_text(encoding="utf-8")
    )
    descriptor: dict[str, object] = {
        "schema_version": "1.0.0",
        "corpus_id": "85000000-0000-4000-8000-000000000100",
        "captured_at": "2026-06-08T00:00:00Z",
        "corpus_digest": _artifact_digest(daily_inputs),
        "recording_manifest_sha256": _artifact_digest(manifest),
        "start_date": dates[0].isoformat(),
        "end_date": dates[-1].isoformat(),
        "day_count": TIMELINE_DAY_COUNT,
        "days": days,
    }
    corpus_root = tmp_path / "timeline-corpus"
    checkpoints_root = tmp_path / "timeline-checkpoints"
    corpus_root.mkdir()
    checkpoints_root.mkdir()
    descriptor_path = corpus_root / TIMELINE_CORPUS_NAME
    _write_json(descriptor_path, descriptor)
    return _TimelineFiles(
        config_path=one_day.config_path,
        corpus_root=corpus_root,
        recordings_root=one_day.recordings_root,
        checkpoints_root=checkpoints_root,
        descriptor_path=descriptor_path,
        dates=dates,
        capture_run_ids=capture_run_ids,
        corpus_digest=cast(str, descriptor["corpus_digest"]),
    )


def _install_sitecustomized_timeline(
    tmp_path: Path,
) -> tuple[Path, Path, Mapping[str, str]]:
    site_directory = tmp_path / "timeline-site"
    site_directory.mkdir()
    invocation_path = tmp_path / "timeline-invocation.json"
    forbidden_path = tmp_path / "forbidden-live-capability.txt"
    sitecustomize = site_directory / "sitecustomize.py"
    sitecustomize.write_text(
        "from __future__ import annotations\n"
        "import builtins\n"
        "import hashlib\n"
        "import json\n"
        "import os\n"
        "import socket\n"
        "from datetime import date\n"
        "from pathlib import Path\n"
        "from uuid import UUID\n"
        "import nodetrust_simulation\n"
        "_real_import = builtins.__import__\n"
        "_forbidden_path = Path(os.environ['NODETRUST_TEST_FORBIDDEN_CAPABILITY'])\n"
        "def _deny(kind):\n"
        "    _forbidden_path.write_text(kind, encoding='utf-8')\n"
        "    raise RuntimeError('live capability forbidden during replay')\n"
        "def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):\n"
        "    forbidden = ('nodetrust_sources', 'nodetrust_models', "
        "'nodetrust_simulation.capture')\n"
        "    if name.startswith(forbidden):\n"
        "        _deny('import:' + name)\n"
        "    return _real_import(name, globals, locals, fromlist, level)\n"
        "builtins.__import__ = _guarded_import\n"
        "socket.create_connection = lambda *args, **kwargs: _deny('network')\n"
        "socket.getaddrinfo = lambda *args, **kwargs: _deny('dns')\n"
        "try:\n"
        "    import psycopg\n"
        "except ImportError:\n"
        "    pass\n"
        "else:\n"
        "    psycopg.connect = lambda *args, **kwargs: _deny('database')\n"
        "def _invoke(*, corpus_root, corpus_path, recordings_root, checkpoints_root, "
        "run_ids, execution_orders, max_days, max_recordings, max_file_bytes):\n"
        "    descriptor = json.loads((corpus_root / corpus_path).read_text(encoding='utf-8'))\n"
        "    capture_ids = {item['simulated_date']: item['capture_run_id'] "
        "for item in descriptor['days']}\n"
        "    ordered_dates = sorted(run_ids)\n"
        "    invocation = {\n"
        "        'corpus_root': str(corpus_root),\n"
        "        'corpus_path': corpus_path,\n"
        "        'recordings_root': str(recordings_root),\n"
        "        'checkpoints_root': str(checkpoints_root),\n"
        "        'run_ids': {value.isoformat(): str(run_ids[value]) for value in ordered_dates},\n"
        "        'execution_orders': {value.isoformat(): list(execution_orders[value]) "
        "for value in ordered_dates},\n"
        "        'max_days': max_days,\n"
        "        'max_recordings': max_recordings,\n"
        "        'max_file_bytes': max_file_bytes,\n"
        "    }\n"
        "    Path(os.environ['NODETRUST_TEST_TIMELINE_INVOCATION']).write_text(\n"
        "        json.dumps(invocation, sort_keys=True), encoding='utf-8')\n"
        "    requested_status = os.environ['NODETRUST_TEST_TIMELINE_STATUS']\n"
        "    result_dates = ordered_dates if requested_status == 'completed' else ordered_dates[:4]\n"
        "    results = []\n"
        "    for index, simulated_date in enumerate(result_dates):\n"
        "        day_status = ('incomplete' if requested_status == 'incomplete' "
        "and index == len(result_dates) - 1 else 'completed')\n"
        "        coverage = {\n"
        "            'status': 'incomplete' if day_status == 'incomplete' else 'complete',\n"
        "            'missing_request_hashes': (['sha256:' + 'f' * 64] "
        "if day_status == 'incomplete' else []),\n"
        "        }\n"
        "        artifact = {\n"
        "            'coverage': coverage,\n"
        "            'status': day_status,\n"
        "            'typed_input': {'simulated_date': simulated_date.isoformat()},\n"
        "        }\n"
        "        semantic_bytes = json.dumps(artifact, separators=(',', ':'), "
        "sort_keys=True).encode()\n"
        "        digest = 'sha256:' + hashlib.sha256(semantic_bytes).hexdigest()\n"
        "        results.append(nodetrust_simulation.ReplayResult(\n"
        "            envelope=nodetrust_simulation.RunEnvelope(\n"
        "                run_id=run_ids[simulated_date], mode='replay',\n"
        "                replay_of=UUID(capture_ids[simulated_date.isoformat()]), "
        "status=day_status,\n"
        "                semantic_digest=digest),\n"
        "            semantic_artifact=artifact, semantic_bytes=semantic_bytes,\n"
        "            semantic_digest=digest, request_hashes=()),\n"
        "        )\n"
        "    next_date = result_dates[-1] if requested_status == 'incomplete' else None\n"
        "    return nodetrust_simulation.ReplayTimelineResult(\n"
        "        status=requested_status, corpus_digest=descriptor['corpus_digest'],\n"
        "        day_results=tuple(results), next_uncommitted_date=next_date)\n"
        "nodetrust_simulation.invoke_file_timeline = _invoke\n"
        "import importlib\n"
        "for module_name in ('nodetrust_cli.main', 'nodetrust_cli.run', "
        "'nodetrust_cli.runtime'):\n"
        "    module = importlib.import_module(module_name)\n"
        "    for factory_name in ('create_source', 'create_model', 'create_capture', "
        "'create_network_client', 'create_database', 'connect_database', "
        "'create_pool', 'connect'):\n"
        "        if hasattr(module, factory_name):\n"
        "            setattr(module, factory_name, lambda *args, _name=factory_name, "
        "**kwargs: _deny('factory:' + _name))\n",
        encoding="utf-8",
    )
    return invocation_path, forbidden_path, {
        "PYTHONPATH": str(site_directory),
        "NODETRUST_TEST_TIMELINE_INVOCATION": str(invocation_path),
        "NODETRUST_TEST_FORBIDDEN_CAPABILITY": str(forbidden_path),
    }


def _timeline_environment(
    files: _TimelineFiles,
    site_environment: Mapping[str, str],
    *,
    api_base_url: str,
    status: str,
) -> dict[str, str]:
    return {
        **site_environment,
        "NODETRUST_API_BASE_URL": api_base_url,
        "NODETRUST_REPLAY_SCENARIO_ROOT": str(files.corpus_root),
        "NODETRUST_REPLAY_RECORDINGS_ROOT": str(files.recordings_root),
        "NODETRUST_REPLAY_CHECKPOINTS_ROOT": str(files.checkpoints_root),
        "NODETRUST_REPLAY_MAX_RECORDINGS": str(TIMELINE_MAX_RECORDINGS),
        "NODETRUST_REPLAY_MAX_FILE_BYTES": str(MAX_FILE_BYTES),
        "NODETRUST_TEST_TIMELINE_STATUS": status,
    }


@pytest.mark.parametrize(
    ("status", "result_count", "next_uncommitted_date"),
    [
        pytest.param("completed", 7, None, id="completed-seven-day-timeline"),
        pytest.param("incomplete", 4, "2026-06-04", id="resumable-incomplete-prefix"),
    ],
)
def test_installed_seven_day_replay_emits_one_closed_offline_timeline_aggregate(
    tmp_path: Path,
    status: str,
    result_count: int,
    next_uncommitted_date: str | None,
) -> None:
    files = _timeline_files(tmp_path)
    invocation_path, forbidden_path, site_environment = _install_sitecustomized_timeline(
        tmp_path
    )

    with _serve_replay_probe() as (api_base_url, observed_paths):
        result = _run_cli(
            [
                "replay",
                "--scenario",
                SCENARIO_ID,
                "--days",
                "7",
                "--config",
                str(files.config_path),
            ],
            environment=_timeline_environment(
                files,
                site_environment,
                api_base_url=api_base_url,
                status=status,
            ),
        )

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert observed_paths.empty(), "seven-day replay must not issue an HTTP request"
    assert not forbidden_path.exists(), "replay resolved a forbidden live capability"
    assert invocation_path.is_file(), "public invoke_file_timeline was not called"

    invocation = json.loads(invocation_path.read_text(encoding="utf-8"))
    assert invocation["corpus_root"] == str(files.corpus_root.resolve())
    assert invocation["corpus_path"] == TIMELINE_CORPUS_NAME
    assert invocation["recordings_root"] == str(files.recordings_root.resolve())
    assert invocation["checkpoints_root"] == str(files.checkpoints_root.resolve())
    assert invocation["max_days"] == TIMELINE_DAY_COUNT
    assert invocation["max_recordings"] == TIMELINE_MAX_RECORDINGS
    assert invocation["max_file_bytes"] == MAX_FILE_BYTES
    assert list(invocation["run_ids"]) == [value.isoformat() for value in files.dates]
    assert list(invocation["execution_orders"]) == [
        value.isoformat() for value in files.dates
    ]
    replay_run_ids = [UUID(value) for value in invocation["run_ids"].values()]
    assert len(replay_run_ids) == len(set(replay_run_ids)) == TIMELINE_DAY_COUNT
    assert not set(replay_run_ids).intersection(files.capture_run_ids.values())
    assert all(
        value == list(EXECUTION_ORDER)
        for value in invocation["execution_orders"].values()
    )

    assert result.stdout.count("\n") == 1
    payload = json.loads(result.stdout)
    assert set(payload) == {
        "corpus_digest",
        "day_results",
        "next_uncommitted_date",
        "status",
    }
    assert payload["status"] == status
    assert payload["corpus_digest"] == files.corpus_digest
    assert payload["next_uncommitted_date"] == next_uncommitted_date
    day_results = payload["day_results"]
    assert len(day_results) == result_count
    assert [item["simulated_date"] for item in day_results] == [
        value.isoformat() for value in files.dates[:result_count]
    ]
    assert len({item["semantic_digest"] for item in day_results}) == result_count
    for index, item in enumerate(day_results):
        assert set(item) == {
            "coverage",
            "envelope",
            "semantic_digest",
            "simulated_date",
        }
        assert set(item["envelope"]) == {
            "mode",
            "replay_of",
            "run_id",
            "semantic_digest",
            "status",
        }
        simulated_date = files.dates[index]
        assert item["envelope"]["mode"] == "replay"
        assert item["envelope"]["replay_of"] == str(
            files.capture_run_ids[simulated_date]
        )
        assert item["envelope"]["run_id"] == invocation["run_ids"][
            simulated_date.isoformat()
        ]
        assert item["envelope"]["semantic_digest"] == item["semantic_digest"]
        assert set(item["coverage"]) == {"missing_request_hashes", "status"}
    assert (
        result.stdout
        == json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    )
    combined_output = f"{result.stdout}\n{result.stderr}"
    for path in (
        files.config_path,
        files.corpus_root,
        files.recordings_root,
        files.checkpoints_root,
        invocation_path,
        forbidden_path,
    ):
        assert str(path) not in combined_output


def test_installed_seven_day_replay_rejects_descriptor_count_mismatch_before_invocation(
    tmp_path: Path,
) -> None:
    files = _timeline_files(tmp_path)
    descriptor = json.loads(files.descriptor_path.read_text(encoding="utf-8"))
    descriptor["days"] = descriptor["days"][:-1]
    descriptor["day_count"] = TIMELINE_DAY_COUNT - 1
    descriptor["end_date"] = files.dates[-2].isoformat()
    descriptor["corpus_digest"] = _artifact_digest(
        [item["run_input"] for item in descriptor["days"]]
    )
    _write_json(files.descriptor_path, descriptor)
    invocation_path, forbidden_path, site_environment = _install_sitecustomized_timeline(
        tmp_path
    )

    with _serve_replay_probe() as (api_base_url, observed_paths):
        result = _run_cli(
            [
                "replay",
                "--scenario",
                SCENARIO_ID,
                "--days",
                "7",
                "--config",
                str(files.config_path),
            ],
            environment=_timeline_environment(
                files,
                site_environment,
                api_base_url=api_base_url,
                status="completed",
            ),
        )

    assert result.returncode != 0
    assert not invocation_path.exists(), "day-count mismatch reached timeline replay"
    assert not forbidden_path.exists(), "invalid input resolved a live capability"
    assert observed_paths.empty()
    combined_output = f"{result.stdout}\n{result.stderr}"
    assert "traceback" not in combined_output.lower()
    assert "day" in combined_output.lower()
    assert "match" in combined_output.lower()
    assert str(tmp_path) not in combined_output
