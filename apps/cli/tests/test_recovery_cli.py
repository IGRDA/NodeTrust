from __future__ import annotations

import importlib
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import cast

import pytest
from nodetrust_cli.main import main

CLI_MAIN_MODULE = importlib.import_module("nodetrust_cli.main")

RUN_ID = "1abcdef0-1234-4abc-8def-1234567890ab"
REPLAY_RUN_ID = "2abcdef0-1234-4abc-8def-1234567890ab"
CHECKPOINT_ID = "3abcdef0-1234-4abc-8def-1234567890ab"
CONFIG_HASH = "a" * 64

FAULT_OUTCOMES: Mapping[str, tuple[str, bool, bool]] = {
    "after_claimset_publication": ("resume_replay", False, False),
    "after_database_outbox_commit": ("retry_checkpoint", False, False),
    "during_archive_creation": ("retry_checkpoint", False, False),
    "during_second_medium_copy": ("retry_checkpoint", False, False),
    "after_manifest_publication": ("reverify_checkpoint", True, False),
    "before_graph_projection_completion": (
        "rebuild_graph_from_event_zero",
        True,
        True,
    ),
}

RECOVERY_ENVIRONMENT: Mapping[str, str] = {
    "NODETRUST_RECOVERY_DATABASE_URL": "postgresql://recovery-user:db-secret@db/recovery",
    "NODETRUST_RECOVERY_ARTIFACT_ROOT": "/authority/retained-artifacts",
    "NODETRUST_RECOVERY_ROOT": "/media/encrypted-recovery",
    "NODETRUST_RECOVERY_KEY_REFERENCE": "local-key-reference-secret",
    "NODETRUST_RECOVERY_EXPECTED_MEDIUM_ID": "physical-store-02",
    "NODETRUST_RESTORE_DATABASE_URL": "postgresql://restore-user:restore-secret@db/restored",
    "NODETRUST_RESTORE_ARTIFACT_ROOT": "/replacement/retained-artifacts",
    "NODETRUST_RECOVERY_GRAPH_URI": "neo4j://graph-secret@graph:7687",
    "NODETRUST_RECOVERY_GRAPH_USERNAME": "recovery-graph-user",
    "NODETRUST_RECOVERY_GRAPH_PASSWORD": "graph-password-secret",
    "NODETRUST_RECOVERY_GRAPH_DATABASE": "restored-knowledge",
    "NODETRUST_RECOVERY_GRAPH_PROJECTION": "restored-projection",
}

MEASUREMENT: Mapping[str, object] = {
    "archive_digest": "1" * 64,
    "artifact_root_digest": "2" * 64,
    "deletion_catalog_digest": "3" * 64,
    "elapsed_ms": 1250,
    "fact_evidence_digests_verified": True,
    "finished_at": "2026-09-09T10:00:01.250000Z",
    "graph_semantic_equality_verified": True,
    "graph_start_event_id": 0,
    "graph_through_event_id": 17,
    "manifest_digest": "4" * 64,
    "outbox_high_water_mark": 17,
    "quadrant": "②",
    "started_at": "2026-09-09T10:00:00Z",
    "tier": "T0",
    "unavailable_reason": None,
}


@dataclass(frozen=True)
class _Invocation:
    operation: str
    arguments: Mapping[str, object]


class _InjectedRecoveryError(RuntimeError):
    code = "RECOVERY_ARCHIVE_INVALID"
    next_action = "retry only after inspecting db-secret at /authority/retained-artifacts"
    actionable_options = (
        "replace graph-password-secret",
        "connect to neo4j://graph-secret@graph:7687",
    )


class _RecordingRecoveryRuntime:
    def __init__(self, *, failure: Exception | None = None) -> None:
        self.invocations: list[_Invocation] = []
        self._failure = failure

    def checkpoint(self, *, run_id: str, config_hash: str) -> Mapping[str, object]:
        self._record("checkpoint", run_id=run_id, config_hash=config_hash)
        return {
            "run_id": run_id,
            "checkpoint_id": CHECKPOINT_ID,
            "run_state": "completed",
            "measurement": dict(MEASUREMENT),
        }

    def resume(self, *, run_id: str) -> Mapping[str, object]:
        self._record("resume", run_id=run_id)
        return {
            "interrupted_run_id": run_id,
            "replay_run_id": REPLAY_RUN_ID,
            "attempt_number": 2,
            "state": "planned",
            "execution_mode": "replay",
        }

    def restore(self, *, graph_start_event_id: int) -> Mapping[str, object]:
        self._record("restore", graph_start_event_id=graph_start_event_id)
        return {
            "run_id": RUN_ID,
            "checkpoint_id": CHECKPOINT_ID,
            "run_state": "completed",
            "measurement": dict(MEASUREMENT),
        }

    def drill(
        self,
        *,
        run_id: str,
        config_hash: str,
        fault: str,
        graph_start_event_id: int | None = None,
    ) -> Mapping[str, object]:
        self._record(
            "drill",
            run_id=run_id,
            config_hash=config_hash,
            fault=fault,
            graph_start_event_id=graph_start_event_id,
        )
        action, selectable, completed = FAULT_OUTCOMES[fault]
        return {
            "run_id": run_id,
            "fault": fault,
            "outcome": "passed",
            "recovery_action": action,
            "checkpoint_selectable_after_fault": selectable,
            "run_completed_after_fault": completed,
            "retry_succeeded": True,
            "measurement": dict(MEASUREMENT),
        }

    def _record(self, operation: str, **arguments: object) -> None:
        self.invocations.append(_Invocation(operation=operation, arguments=arguments))
        if self._failure is not None:
            raise self._failure


class _RecordingRuntimeFactory:
    def __init__(self, runtime: _RecordingRecoveryRuntime) -> None:
        self.runtime = runtime
        self.operations: list[str] = []
        self.environments: list[dict[str, str]] = []

    def __call__(
        self,
        *,
        operation: str,
        environment: Mapping[str, str],
    ) -> _RecordingRecoveryRuntime:
        self.operations.append(operation)
        self.environments.append(
            {key: value for key, value in environment.items() if key.startswith("NODETRUST_")}
        )
        return self.runtime


def _invoke_main(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: Sequence[str],
    *,
    runtime: _RecordingRecoveryRuntime | None = None,
    environment: Mapping[str, str] = RECOVERY_ENVIRONMENT,
) -> tuple[int, str, str, _RecordingRuntimeFactory]:
    for name in tuple(os.environ):
        if name.startswith("NODETRUST_"):
            monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    selected_runtime = runtime or _RecordingRecoveryRuntime()
    factory = _RecordingRuntimeFactory(selected_runtime)
    monkeypatch.setattr(CLI_MAIN_MODULE, "create_recovery_runtime", factory, raising=False)
    monkeypatch.setattr(sys, "argv", ["nodetrust", *arguments])

    exit_code = main()
    captured = capsys.readouterr()
    return exit_code, captured.out, captured.err, factory


def _canonical_json(payload: Mapping[str, object]) -> str:
    return (
        json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    )


def _success_envelope(operation: str, result: Mapping[str, object]) -> dict[str, object]:
    return {
        "operation": operation,
        "result": dict(result),
        "schema_version": "1.0.0",
        "status": "succeeded",
        "type": "recovery_result",
    }


def _expected_result(invocation: _Invocation) -> dict[str, object]:
    if invocation.operation == "checkpoint":
        return {
            "run_id": RUN_ID,
            "checkpoint_id": CHECKPOINT_ID,
            "run_state": "completed",
            "measurement": dict(MEASUREMENT),
        }
    if invocation.operation == "resume":
        return {
            "interrupted_run_id": RUN_ID,
            "replay_run_id": REPLAY_RUN_ID,
            "attempt_number": 2,
            "state": "planned",
            "execution_mode": "replay",
        }
    if invocation.operation == "restore":
        return {
            "run_id": RUN_ID,
            "checkpoint_id": CHECKPOINT_ID,
            "run_state": "completed",
            "measurement": dict(MEASUREMENT),
        }
    assert invocation.operation == "drill"
    fault = cast(str, invocation.arguments["fault"])
    action, selectable, completed = FAULT_OUTCOMES[fault]
    return {
        "run_id": RUN_ID,
        "fault": fault,
        "outcome": "passed",
        "recovery_action": action,
        "checkpoint_selectable_after_fault": selectable,
        "run_completed_after_fault": completed,
        "retry_succeeded": True,
        "measurement": dict(MEASUREMENT),
    }


def _parse_error(stderr: str) -> dict[str, object]:
    try:
        parsed = json.loads(stderr)
    except json.JSONDecodeError as error:
        pytest.fail(f"recovery failure is not one JSON object: {error}; output={stderr!r}")
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def _assert_closed_error(
    payload: Mapping[str, object],
    *,
    operation: str | None,
    code: str,
) -> Mapping[str, object]:
    assert set(payload) == {"error", "operation", "schema_version", "status", "type"}
    assert payload["operation"] == operation
    assert payload["schema_version"] == "1.0.0"
    assert payload["status"] == "failed"
    assert payload["type"] == "recovery_error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert set(error) == {
        "actionable_options",
        "code",
        "message",
        "next_action",
    }
    assert error["code"] == code
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["next_action"], str) and error["next_action"]
    assert isinstance(error["actionable_options"], list)
    assert all(isinstance(option, str) and option for option in error["actionable_options"])
    return cast(Mapping[str, object], error)


@pytest.mark.parametrize(
    ("arguments", "expected_operation", "expected_invocation"),
    [
        pytest.param(
            [
                "recovery",
                "checkpoint",
                "--config-hash",
                CONFIG_HASH,
                "--run-id",
                RUN_ID,
            ],
            "checkpoint",
            _Invocation(
                "checkpoint",
                {"run_id": RUN_ID, "config_hash": CONFIG_HASH},
            ),
            id="checkpoint-options-in-either-order",
        ),
        pytest.param(
            ["recovery", "resume", "--run-id", RUN_ID],
            "resume",
            _Invocation("resume", {"run_id": RUN_ID}),
            id="resume",
        ),
        pytest.param(
            ["recovery", "restore"],
            "restore",
            _Invocation("restore", {"graph_start_event_id": 0}),
            id="restore-newest-valid",
        ),
        pytest.param(
            [
                "recovery",
                "drill",
                "--fault",
                "during_archive_creation",
                "--run-id",
                RUN_ID,
                "--config-hash",
                CONFIG_HASH,
            ],
            "drill",
            _Invocation(
                "drill",
                {
                    "run_id": RUN_ID,
                    "config_hash": CONFIG_HASH,
                    "fault": "during_archive_creation",
                    "graph_start_event_id": None,
                },
            ),
            id="drill-options-in-any-order",
        ),
    ],
)
def test_each_closed_command_form_delegates_and_emits_one_closed_success(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    expected_operation: str,
    expected_invocation: _Invocation,
) -> None:
    runtime = _RecordingRecoveryRuntime()

    exit_code, stdout, stderr, factory = _invoke_main(
        monkeypatch,
        capsys,
        arguments,
        runtime=runtime,
    )

    assert exit_code == 0
    assert stderr == ""
    assert factory.operations == [expected_operation]
    assert factory.environments == [dict(RECOVERY_ENVIRONMENT)]
    assert runtime.invocations == [expected_invocation]
    expected = _success_envelope(expected_operation, _expected_result(expected_invocation))
    assert stdout == _canonical_json(expected)
    for secret_or_capability in RECOVERY_ENVIRONMENT.values():
        assert secret_or_capability not in stdout


@pytest.mark.parametrize("fault", FAULT_OUTCOMES)
def test_only_each_exact_fault_boundary_is_accepted_with_its_observed_safe_state(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fault: str,
) -> None:
    runtime = _RecordingRecoveryRuntime()
    arguments = [
        "recovery",
        "drill",
        "--run-id",
        RUN_ID,
        "--config-hash",
        CONFIG_HASH,
        "--fault",
        fault,
    ]

    exit_code, stdout, stderr, factory = _invoke_main(
        monkeypatch,
        capsys,
        arguments,
        runtime=runtime,
    )

    assert exit_code == 0
    assert stderr == ""
    assert factory.operations == ["drill"]
    graph_start = 0 if fault == "before_graph_projection_completion" else None
    assert runtime.invocations == [
        _Invocation(
            "drill",
            {
                "run_id": RUN_ID,
                "config_hash": CONFIG_HASH,
                "fault": fault,
                "graph_start_event_id": graph_start,
            },
        )
    ]
    action, selectable, completed = FAULT_OUTCOMES[fault]
    expected_result = {
        "run_id": RUN_ID,
        "fault": fault,
        "outcome": "passed",
        "recovery_action": action,
        "checkpoint_selectable_after_fault": selectable,
        "run_completed_after_fault": completed,
        "retry_succeeded": True,
        "measurement": dict(MEASUREMENT),
    }
    expected = _success_envelope("drill", expected_result)
    assert stdout == _canonical_json(expected)


INVALID_GRAMMAR: Sequence[tuple[list[str], str | None]] = (
    (["recovery"], None),
    (["recovery", "unknown"], None),
    (["recovery", "checkpoint", "--run-id", RUN_ID], "checkpoint"),
    (
        [
            "recovery",
            "checkpoint",
            "--run-id",
            RUN_ID,
            "--run-id",
            RUN_ID,
            "--config-hash",
            CONFIG_HASH,
        ],
        "checkpoint",
    ),
    (
        [
            "recovery",
            "checkpoint",
            f"--run-id={RUN_ID}",
            "--config-hash",
            CONFIG_HASH,
        ],
        "checkpoint",
    ),
    (
        [
            "recovery",
            "checkpoint",
            "--run-i",
            RUN_ID,
            "--config-hash",
            CONFIG_HASH,
        ],
        "checkpoint",
    ),
    (
        ["recovery", "checkpoint", RUN_ID, "--config-hash", CONFIG_HASH],
        "checkpoint",
    ),
    (
        [
            "recovery",
            "checkpoint",
            "--run-id",
            RUN_ID,
            "--config-hash",
            CONFIG_HASH,
            "trailing",
        ],
        "checkpoint",
    ),
    (
        [
            "recovery",
            "checkpoint",
            "--run-id",
            RUN_ID.upper(),
            "--config-hash",
            CONFIG_HASH,
        ],
        "checkpoint",
    ),
    (
        [
            "recovery",
            "checkpoint",
            "--run-id",
            RUN_ID.replace("-", ""),
            "--config-hash",
            CONFIG_HASH,
        ],
        "checkpoint",
    ),
    (
        [
            "recovery",
            "checkpoint",
            "--run-id",
            RUN_ID,
            "--config-hash",
            CONFIG_HASH.upper(),
        ],
        "checkpoint",
    ),
    (
        [
            "recovery",
            "checkpoint",
            "--run-id",
            RUN_ID,
            "--config-hash",
            f"sha256:{CONFIG_HASH}",
        ],
        "checkpoint",
    ),
    (["recovery", "resume", "--run-id", RUN_ID, "extra"], "resume"),
    (["recovery", "restore", "--run-id", RUN_ID], "restore"),
    (
        [
            "recovery",
            "drill",
            "--run-id",
            RUN_ID,
            "--config-hash",
            CONFIG_HASH,
        ],
        "drill",
    ),
    (
        [
            "recovery",
            "drill",
            "--run-id",
            RUN_ID,
            "--config-hash",
            CONFIG_HASH,
            "--fault",
            "after-claimset-publication",
        ],
        "drill",
    ),
    (
        [
            "recovery",
            "drill",
            "--run-id",
            RUN_ID,
            "--config-hash",
            CONFIG_HASH,
            "--fault",
            "AFTER_CLAIMSET_PUBLICATION",
        ],
        "drill",
    ),
)


@pytest.mark.parametrize(("arguments", "operation"), INVALID_GRAMMAR)
def test_invalid_grammar_is_rejected_before_any_capability_is_constructed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    operation: str | None,
) -> None:
    exit_code, stdout, stderr, factory = _invoke_main(monkeypatch, capsys, arguments)

    assert exit_code == 2
    assert stdout == ""
    assert factory.operations == []
    assert factory.environments == []
    error_payload = _parse_error(stderr)
    _assert_closed_error(
        error_payload,
        operation=operation,
        code="RECOVERY_USAGE_INVALID",
    )
    assert stderr == _canonical_json(error_payload)
    for environment_value in RECOVERY_ENVIRONMENT.values():
        assert environment_value not in stderr


PROHIBITED_AUTHORITY_OPTIONS: Sequence[tuple[str, str]] = (
    ("--dsn", "postgresql://argv-user:argv-secret@db/authority"),
    ("--database-url", "postgresql://argv-user:argv-secret@db/authority"),
    ("--key", "raw-encryption-key-secret"),
    ("--key-reference", "argv-key-reference-secret"),
    ("--artifact-root", "/argv/authority/artifacts"),
    ("--recovery-root", "/argv/authority/recovery"),
    ("--physical-store-id", "caller-attested-device"),
    ("--medium-id", "caller-attested-device"),
    ("--encrypted", "true"),
    ("--restore-database-url", "postgresql://argv-restore:secret@db/restored"),
    ("--restore-artifact-root", "/argv/destination/artifacts"),
    ("--graph-uri", "neo4j://argv-user:secret@graph:7687"),
    ("--graph-password", "argv-graph-password-secret"),
    ("--graph-database", "argv-destination-database"),
    ("--graph-projection", "argv-destination-projection"),
)


@pytest.mark.parametrize(
    ("option", "unsafe_value"),
    PROHIBITED_AUTHORITY_OPTIONS,
    ids=[option.removeprefix("--") for option, _value in PROHIBITED_AUTHORITY_OPTIONS],
)
def test_authority_and_attestation_options_are_absent_from_argv_and_never_echoed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    option: str,
    unsafe_value: str,
) -> None:
    exit_code, stdout, stderr, factory = _invoke_main(
        monkeypatch,
        capsys,
        [
            "recovery",
            "checkpoint",
            "--run-id",
            RUN_ID,
            "--config-hash",
            CONFIG_HASH,
            option,
            unsafe_value,
        ],
    )

    assert exit_code == 2
    assert stdout == ""
    assert factory.operations == []
    assert unsafe_value not in stderr
    error_payload = _parse_error(stderr)
    _assert_closed_error(
        error_payload,
        operation="checkpoint",
        code="RECOVERY_USAGE_INVALID",
    )
    assert stderr == _canonical_json(error_payload)


def test_operational_failure_preserves_stable_code_but_redacts_boundary_and_credentials(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    raw_failure = (
        "pg_restore failed for postgresql://recovery-user:db-secret@db/recovery; "
        "key local-key-reference-secret; root /authority/retained-artifacts; "
        "graph neo4j://graph-secret@graph:7687; raw child output"
    )
    runtime = _RecordingRecoveryRuntime(failure=_InjectedRecoveryError(raw_failure))

    exit_code, stdout, stderr, factory = _invoke_main(
        monkeypatch,
        capsys,
        ["recovery", "resume", "--run-id", RUN_ID],
        runtime=runtime,
    )

    assert exit_code == 1
    assert stdout == ""
    assert factory.operations == ["resume"]
    error_payload = _parse_error(stderr)
    error = _assert_closed_error(
        error_payload,
        operation="resume",
        code="RECOVERY_ARCHIVE_INVALID",
    )
    assert stderr == _canonical_json(error_payload)
    rendered = json.dumps(error, ensure_ascii=False)
    unsafe_fragments = {
        raw_failure,
        "db-secret",
        "local-key-reference-secret",
        "/authority/retained-artifacts",
        "graph-secret",
        "graph-password-secret",
        "raw child output",
    }
    assert all(fragment not in rendered for fragment in unsafe_fragments)


def test_checkpoint_and_restore_successes_carry_closed_t0_quadrant_two_evidence(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for arguments in (
        [
            "recovery",
            "checkpoint",
            "--run-id",
            RUN_ID,
            "--config-hash",
            CONFIG_HASH,
        ],
        ["recovery", "restore"],
    ):
        runtime = _RecordingRecoveryRuntime()
        exit_code, stdout, stderr, _factory = _invoke_main(
            monkeypatch,
            capsys,
            arguments,
            runtime=runtime,
        )
        assert exit_code == 0
        assert stderr == ""
        payload = json.loads(stdout)
        assert isinstance(payload, dict)
        result = payload["result"]
        assert isinstance(result, dict)
        assert set(result) == {"checkpoint_id", "measurement", "run_id", "run_state"}
        assert result["run_state"] == "completed"
        measurement = result["measurement"]
        assert isinstance(measurement, dict)
        assert set(measurement) == set(MEASUREMENT)
        assert measurement["tier"] == "T0"
        assert measurement["quadrant"] == "②"
        assert isinstance(measurement["elapsed_ms"], int)
        assert measurement["elapsed_ms"] >= 0
        started_at = datetime.fromisoformat(
            cast(str, measurement["started_at"]).replace("Z", "+00:00")
        )
        finished_at = datetime.fromisoformat(
            cast(str, measurement["finished_at"]).replace("Z", "+00:00")
        )
        assert finished_at >= started_at
        for digest_field in (
            "archive_digest",
            "artifact_root_digest",
            "deletion_catalog_digest",
            "manifest_digest",
        ):
            assert re.fullmatch(r"[0-9a-f]{64}", cast(str, measurement[digest_field]))
        assert measurement["fact_evidence_digests_verified"] is True
        assert measurement["graph_semantic_equality_verified"] is True
        assert measurement["graph_start_event_id"] == 0
        assert measurement["graph_through_event_id"] == measurement["outbox_high_water_mark"]
        assert measurement["unavailable_reason"] is None
