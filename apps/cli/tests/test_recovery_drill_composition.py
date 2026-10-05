from __future__ import annotations

import importlib
import json
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest

CLI_MAIN = importlib.import_module("nodetrust_cli.main")
CLI_RUNTIME = importlib.import_module("nodetrust_cli.runtime")
main = cast(Callable[[], int], CLI_MAIN.main)

RUN_ID = "1abcdef0-1234-4abc-8def-1234567890ab"
REPLAY_RUN_ID = "2abcdef0-1234-4abc-8def-1234567890ab"
CHECKPOINT_ID = "3abcdef0-1234-4abc-8def-1234567890ab"
CONFIG_HASH = "a" * 64
OUTBOX_HIGH_WATER_MARK = 17


@dataclass(frozen=True, slots=True)
class _FaultCase:
    fault: str
    recovery_action: str
    checkpoint_selectable: bool
    run_completed: bool


FAULT_CASES: tuple[_FaultCase, ...] = (
    _FaultCase("after_claimset_publication", "resume_replay", False, False),
    _FaultCase("after_database_outbox_commit", "retry_checkpoint", False, False),
    _FaultCase("during_archive_creation", "retry_checkpoint", False, False),
    _FaultCase("during_second_medium_copy", "retry_checkpoint", False, False),
    _FaultCase("after_manifest_publication", "reverify_checkpoint", True, False),
    _FaultCase(
        "before_graph_projection_completion",
        "rebuild_graph_from_event_zero",
        True,
        True,
    ),
)

FAULT_CASE_BY_ID = {case.fault: case for case in FAULT_CASES}

MEASUREMENT: Mapping[str, object] = {
    "archive_digest": "1" * 64,
    "artifact_root_digest": "2" * 64,
    "deletion_catalog_digest": "3" * 64,
    "elapsed_ms": 1250,
    "fact_evidence_digests_verified": True,
    "finished_at": "2026-09-09T10:00:01.250000Z",
    "graph_semantic_equality_verified": True,
    "graph_start_event_id": 0,
    "graph_through_event_id": OUTBOX_HIGH_WATER_MARK,
    "manifest_digest": "4" * 64,
    "outbox_high_water_mark": OUTBOX_HIGH_WATER_MARK,
    "quadrant": "②",
    "started_at": "2026-09-09T10:00:00Z",
    "tier": "T0",
    "unavailable_reason": None,
}


@dataclass(slots=True)
class _MechanicalScenario:
    case: _FaultCase
    substitute_boundary: str | None = None
    observed_state_override: tuple[bool, bool] | None = None
    recovery_postconditions_hold: bool = True
    events: list[tuple[object, ...]] = field(default_factory=list)
    fault_injected: bool = False
    checkpoint_selectable: bool = False
    run_completed: bool = False
    recovery_verified: bool = False

    def state_at_boundary(self, boundary: str) -> None:
        case = FAULT_CASE_BY_ID.get(boundary)
        if case is None:
            return
        self.checkpoint_selectable = case.checkpoint_selectable
        self.run_completed = case.run_completed

    def inject(self, callback: Callable[[str], None], boundary: str) -> None:
        emitted_boundary = boundary
        if boundary == self.case.fault and self.substitute_boundary is not None:
            emitted_boundary = self.substitute_boundary
        self.state_at_boundary(emitted_boundary)
        self.events.append(("mechanical_hook", emitted_boundary))
        try:
            callback(emitted_boundary)
        except BaseException:
            self.fault_injected = True
            self.events.append(("fault_injected", emitted_boundary))
            raise

    def complete_recovery(self, action: str) -> None:
        self.events.append(("recovery_action", action))
        if not self.recovery_postconditions_hold:
            return
        self.recovery_verified = True
        if action != "resume_replay":
            self.checkpoint_selectable = True
            self.run_completed = True


class _MechanicalRecoveryManager:
    def __init__(
        self,
        scenario: _MechanicalScenario,
        *,
        fault_injector: Callable[[str], None] | None,
    ) -> None:
        self._scenario = scenario
        self._fault_injector = fault_injector

    def resume_interrupted(self, run_id: str) -> Mapping[str, object]:
        assert run_id == RUN_ID
        if self._fault_injector is not None and not self._scenario.fault_injected:
            self._scenario.inject(
                self._fault_injector,
                "after_claimset_publication",
            )
            return {"mechanical_result": "uninterrupted_replay_envelope"}

        self._scenario.complete_recovery("resume_replay")
        return {"mechanical_result": "replay_envelope"}

    def create_checkpoint(self, run_id: str, config_hash: str) -> Mapping[str, object]:
        assert run_id == RUN_ID
        assert config_hash == CONFIG_HASH
        if self._fault_injector is not None and not self._scenario.fault_injected:
            for boundary in (
                "after_database_outbox_commit",
                "during_archive_creation",
                "during_second_medium_copy",
                "after_manifest_publication",
            ):
                self._scenario.inject(self._fault_injector, boundary)
            return {"mechanical_result": "uninterrupted_checkpoint"}

        action = (
            "reverify_checkpoint"
            if self._scenario.case.fault == "after_manifest_publication"
            else "retry_checkpoint"
        )
        self._scenario.complete_recovery(action)
        return {"mechanical_result": "verified_checkpoint"}

    def observe_safe_state(self, run_id: str) -> object:
        assert run_id == RUN_ID
        selectable = self._scenario.checkpoint_selectable
        completed = self._scenario.run_completed
        if self._scenario.observed_state_override is not None:
            selectable, completed = self._scenario.observed_state_override
        self._scenario.events.append(("safe_state_observed", selectable, completed))
        return CLI_RUNTIME.nodetrust_storage.RecoverySafeState(
            checkpoint_selectable=selectable,
            run_completed=completed,
        )

    def restore_latest(
        self,
        destination_database_url: str,
        destination_artifact_root: str,
        graph_rebuilder: Callable[[int, int], object],
    ) -> Mapping[str, object]:
        del destination_database_url, destination_artifact_root
        if not self._scenario.fault_injected:
            self._scenario.state_at_boundary("before_graph_projection_completion")
            self._scenario.events.append(("mechanical_hook", "before_graph_projection_completion"))
            try:
                graph_rebuilder(0, OUTBOX_HIGH_WATER_MARK)
            except BaseException:
                self._scenario.fault_injected = True
                self._scenario.events.append(
                    ("fault_injected", "before_graph_projection_completion")
                )
                raise

        graph_rebuilder(0, OUTBOX_HIGH_WATER_MARK)
        return {"mechanical_result": "verified_restore"}


class _MechanicalGraphRecovery:
    def __init__(self, scenario: _MechanicalScenario) -> None:
        self._scenario = scenario

    def rebuild_from_event_zero(
        self,
        database_url: str,
        *,
        through_event_id: int,
    ) -> object:
        del database_url
        assert through_event_id == OUTBOX_HIGH_WATER_MARK
        self._scenario.complete_recovery("rebuild_graph_from_event_zero")
        return CLI_RUNTIME.nodetrust_storage.GraphRecoveryMeasurement(
            start_event_id=0,
            through_event_id=through_event_id,
            semantic_digest="5" * 64,
        )

    def rebuild_projection_from_event_zero(self, database_url: str) -> int:
        del database_url
        self._scenario.complete_recovery("rebuild_graph_from_event_zero")
        return OUTBOX_HIGH_WATER_MARK


def _recovery_environment(tmp_path: Path) -> dict[str, str]:
    # OPS-007: recovery is GCS-primary now — there is no local recovery medium to mount, so
    # this fixture supplies the ADC project/bucket capability every real recovery operation
    # (including this fault-injection drill) validates, instead of the retired
    # `NODETRUST_RECOVERY_ROOT`/`_KEY_REFERENCE`/`_EXPECTED_MEDIUM_ID` local-medium variables.
    root = str(tmp_path)
    return {
        "NODETRUST_RECOVERY_DATABASE_URL": (
            "postgresql://recovery-user:database-password-canary@db/recovery"
        ),
        "NODETRUST_RECOVERY_ARTIFACT_ROOT": f"{root}/retained-artifact-canary",
        "NODETRUST_GCS_RECOVERY_PROJECT": "nodetrust-recovery-drill-canary",
        "NODETRUST_GCS_RECOVERY_BUCKET": "nodetrust-recovery-drill-canary-eu",
        "NODETRUST_RESTORE_DATABASE_URL": (
            "postgresql://restore-user:restore-password-canary@db/restored"
        ),
        "NODETRUST_RESTORE_ARTIFACT_ROOT": f"{root}/restore-artifact-canary",
        "NODETRUST_RECOVERY_GRAPH_URI": "neo4j://graph-canary:7687",
        "NODETRUST_RECOVERY_GRAPH_USERNAME": "graph-user-canary",
        "NODETRUST_RECOVERY_GRAPH_PASSWORD": "graph-password-canary",
        "NODETRUST_RECOVERY_GRAPH_DATABASE": "graph-database-canary",
        "NODETRUST_RECOVERY_GRAPH_PROJECTION": "graph-projection-canary",
    }


def _checkpoint_projection() -> dict[str, object]:
    return {
        "run_id": RUN_ID,
        "checkpoint_id": CHECKPOINT_ID,
        "run_state": "completed",
        "measurement": dict(MEASUREMENT),
    }


def _install_mechanical_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    scenario: _MechanicalScenario,
) -> None:
    def manager_factory(
        database_url: str,
        artifact_root: str,
        recovery_root: str | None,
        *,
        fault_injector: Callable[[str], None] | None = None,
        graph_recovery: object | None = None,
        gcs_recovery_store: object | None = None,
        gcs_target: Mapping[str, str] | None = None,
    ) -> _MechanicalRecoveryManager:
        del database_url, artifact_root, recovery_root, graph_recovery
        del gcs_recovery_store, gcs_target
        scenario.events.append(("storage_manager_composed", fault_injector is not None))
        return _MechanicalRecoveryManager(
            scenario,
            fault_injector=fault_injector,
        )

    def graph_factory(configuration: Mapping[str, str]) -> _MechanicalGraphRecovery:
        del configuration
        scenario.events.append(("graph_recovery_composed",))
        return _MechanicalGraphRecovery(scenario)

    def project_checkpoint(
        manifest: Mapping[str, object],
        **_arguments: object,
    ) -> dict[str, object]:
        assert manifest["mechanical_result"] in {
            "verified_checkpoint",
            "verified_restore",
        }
        scenario.events.append(("postconditions_verified", scenario.recovery_verified))
        if not scenario.recovery_verified:
            raise CLI_RUNTIME.RecoveryRuntimeError(
                "RECOVERY_POSTCONDITION_UNVERIFIED",
                "the documented recovery action did not verify its postconditions",
                next_action="retry the documented recovery action",
            )
        return _checkpoint_projection()

    def project_replay(
        envelope: Mapping[str, object],
        *,
        interrupted_run_id: str,
    ) -> dict[str, object]:
        assert envelope == {"mechanical_result": "replay_envelope"}
        assert interrupted_run_id == RUN_ID
        scenario.events.append(("postconditions_verified", scenario.recovery_verified))
        if not scenario.recovery_verified:
            raise CLI_RUNTIME.RecoveryRuntimeError(
                "RECOVERY_POSTCONDITION_UNVERIFIED",
                "the documented replay action did not verify its postconditions",
                next_action="retry the documented replay action",
            )
        return {
            "interrupted_run_id": RUN_ID,
            "replay_run_id": REPLAY_RUN_ID,
            "attempt_number": 2,
            "state": "planned",
            "execution_mode": "replay",
        }

    def fake_from_adc(bucket_name: str, *, project: str | None = None) -> object:
        scenario.events.append(("gcs_object_store_composed", bucket_name, project))
        return object()

    monkeypatch.setattr(
        CLI_RUNTIME.nodetrust_storage.GoogleCloudStorageObjectStore,
        "from_application_default_credentials",
        fake_from_adc,
    )
    monkeypatch.setattr(
        CLI_RUNTIME.nodetrust_storage,
        "RecoveryManager",
        manager_factory,
    )
    monkeypatch.setattr(CLI_RUNTIME, "_GraphRecoveryAdapter", graph_factory)
    monkeypatch.setattr(CLI_RUNTIME, "_project_completed_manifest", project_checkpoint)
    monkeypatch.setattr(CLI_RUNTIME, "_project_resume_envelope", project_replay)


def _invoke_drill(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    case: _FaultCase,
    environment: Mapping[str, str],
) -> tuple[int, str, str]:
    for name in tuple(os.environ):
        if name.startswith("NODETRUST_"):
            monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "nodetrust",
            "recovery",
            "drill",
            "--run-id",
            RUN_ID,
            "--config-hash",
            CONFIG_HASH,
            "--fault",
            case.fault,
        ],
    )

    exit_code = main()
    captured = capsys.readouterr()
    return exit_code, captured.out, captured.err


def _parse_canonical_json(stream: str) -> dict[str, object]:
    parsed = json.loads(stream)
    assert isinstance(parsed, dict)
    typed = cast(dict[str, object], parsed)
    assert (
        stream
        == json.dumps(
            typed,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    )
    return typed


def _assert_closed_credential_safe_failure(
    *,
    exit_code: int,
    stdout: str,
    stderr: str,
    environment: Mapping[str, str],
) -> None:
    assert exit_code == 1
    assert stdout == ""
    payload = _parse_canonical_json(stderr)
    assert set(payload) == {"error", "operation", "schema_version", "status", "type"}
    assert payload["operation"] == "drill"
    assert payload["schema_version"] == "1.0.0"
    assert payload["status"] == "failed"
    assert payload["type"] == "recovery_error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert set(error) == {"actionable_options", "code", "message", "next_action"}
    assert all(value not in stderr for value in environment.values())


@pytest.mark.parametrize("case", FAULT_CASES, ids=lambda case: case.fault)
def test_production_drill_observes_safe_state_before_the_exact_recovery_action(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    case: _FaultCase,
) -> None:
    scenario = _MechanicalScenario(case)
    _install_mechanical_boundaries(monkeypatch, scenario)
    environment = _recovery_environment(tmp_path)

    exit_code, stdout, stderr = _invoke_drill(
        monkeypatch,
        capsys,
        case=case,
        environment=environment,
    )

    assert exit_code == 0, f"stdout={stdout!r}; stderr={stderr!r}"
    assert stderr == ""
    payload = _parse_canonical_json(stdout)
    assert set(payload) == {"operation", "result", "schema_version", "status", "type"}
    assert payload["operation"] == "drill"
    assert payload["schema_version"] == "1.0.0"
    assert payload["status"] == "succeeded"
    assert payload["type"] == "recovery_result"
    result = payload["result"]
    assert isinstance(result, dict)
    assert set(result) == {
        "checkpoint_selectable_after_fault",
        "fault",
        "measurement",
        "outcome",
        "recovery_action",
        "retry_succeeded",
        "run_completed_after_fault",
        "run_id",
    }
    assert result["run_id"] == RUN_ID
    assert result["fault"] == case.fault
    assert result["outcome"] == "passed"
    assert result["recovery_action"] == case.recovery_action
    assert result["checkpoint_selectable_after_fault"] is case.checkpoint_selectable
    assert result["run_completed_after_fault"] is case.run_completed
    assert result["retry_succeeded"] is True
    assert all(value not in stdout for value in environment.values())

    observations = [event for event in scenario.events if event[0] == "safe_state_observed"]
    assert observations == [
        ("safe_state_observed", case.checkpoint_selectable, case.run_completed)
    ], f"the drill must observe storage state exactly once; events={scenario.events!r}"
    injected_index = scenario.events.index(("fault_injected", case.fault))
    observation_index = scenario.events.index(observations[0])
    action_event = ("recovery_action", case.recovery_action)
    action_index = scenario.events.index(action_event)
    verification_index = scenario.events.index(("postconditions_verified", True))
    assert injected_index < observation_index < action_index < verification_index


@pytest.mark.parametrize(
    "case",
    (
        FAULT_CASE_BY_ID["during_archive_creation"],
        FAULT_CASE_BY_ID["after_manifest_publication"],
    ),
    ids=lambda case: case.fault,
)
def test_drill_rejects_an_observation_that_disagrees_with_the_mechanical_state(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    case: _FaultCase,
) -> None:
    scenario = _MechanicalScenario(
        case,
        observed_state_override=(
            not case.checkpoint_selectable,
            not case.run_completed,
        ),
    )
    _install_mechanical_boundaries(monkeypatch, scenario)
    environment = _recovery_environment(tmp_path)

    exit_code, stdout, stderr = _invoke_drill(
        monkeypatch,
        capsys,
        case=case,
        environment=environment,
    )

    _assert_closed_credential_safe_failure(
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        environment=environment,
    )
    assert not any(event[0] == "recovery_action" for event in scenario.events)


@pytest.mark.parametrize(
    "case",
    (
        FAULT_CASE_BY_ID["after_claimset_publication"],
        FAULT_CASE_BY_ID["during_archive_creation"],
        FAULT_CASE_BY_ID["after_manifest_publication"],
        FAULT_CASE_BY_ID["before_graph_projection_completion"],
    ),
    ids=lambda case: case.recovery_action,
)
def test_retry_succeeds_only_after_the_recovery_action_verifies_its_postconditions(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    case: _FaultCase,
) -> None:
    scenario = _MechanicalScenario(case, recovery_postconditions_hold=False)
    _install_mechanical_boundaries(monkeypatch, scenario)
    environment = _recovery_environment(tmp_path)

    exit_code, stdout, stderr = _invoke_drill(
        monkeypatch,
        capsys,
        case=case,
        environment=environment,
    )

    _assert_closed_credential_safe_failure(
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        environment=environment,
    )
    assert ("recovery_action", case.recovery_action) in scenario.events
    assert ("postconditions_verified", False) in scenario.events
    assert '"retry_succeeded":true' not in stderr


@pytest.mark.parametrize(
    ("case", "substitute"),
    (
        (
            FAULT_CASE_BY_ID["after_claimset_publication"],
            "after_claimset_persisted",
        ),
        (
            FAULT_CASE_BY_ID["after_database_outbox_commit"],
            "after_database_commit",
        ),
    ),
    ids=("claimset-substitute", "database-outbox-substitute"),
)
def test_drill_rejects_a_nearby_substitute_for_the_exact_mechanical_boundary(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    case: _FaultCase,
    substitute: str,
) -> None:
    scenario = _MechanicalScenario(case, substitute_boundary=substitute)
    _install_mechanical_boundaries(monkeypatch, scenario)
    environment = _recovery_environment(tmp_path)

    exit_code, stdout, stderr = _invoke_drill(
        monkeypatch,
        capsys,
        case=case,
        environment=environment,
    )

    _assert_closed_credential_safe_failure(
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        environment=environment,
    )
    assert ("mechanical_hook", substitute) in scenario.events
    assert ("fault_injected", case.fault) not in scenario.events
    assert not any(event[0] == "recovery_action" for event in scenario.events)
