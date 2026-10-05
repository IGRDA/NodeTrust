"""OPS-006 early recovery boundaries are reached from retained authority.

The first boundary belongs to replay recovery from an immutable signed ClaimSet.  The
second belongs to checkpoint recovery from the authoritative committed run and outbox.
Neither boundary may infer its safe state from the requested fault identifier.
"""

from __future__ import annotations

import copy
import hashlib
import importlib
import inspect
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast, get_type_hints
from uuid import UUID, uuid5

import pytest
from nodetrust_storage import RecoveryError, RecoveryManager

JsonObject = dict[str, Any]
_FIXTURE_NAMESPACE = UUID("62005a9b-e1b1-5cc7-9717-6612b926d739")
_AFTER_CLAIMSET = "after_claimset_publication"
_AFTER_DATABASE_OUTBOX = "after_database_outbox_commit"


class _InjectedFault(RuntimeError):
    """A test-only process interruption at an observed recovery boundary."""


class _NextSideEffectReached(RuntimeError):
    """The operation crossed the required stop boundary."""


@dataclass(frozen=True, slots=True)
class _ObservedMedium:
    physical_store_id: str
    encrypted: bool
    available_bytes: int = 1_073_741_824


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _stable_id(label: str) -> str:
    return str(uuid5(_FIXTURE_NAMESPACE, label))


def _signed_claimset(label: str) -> tuple[str, JsonObject]:
    run_id = _stable_id(f"{label}:run")
    claimset_id = _stable_id(f"{label}:claimset")
    payload: JsonObject = {
        "as_of": "2026-09-09",
        "claims": [],
        "claimset_id": claimset_id,
        "document_versions": [],
        "evidence": [],
        "producer_config_hash": _digest(f"{label}:config".encode()),
        "producer_id": "producer-fixture-v1",
        "run_id": run_id,
    }
    payload_bytes = _canonical_bytes(payload)
    signed: JsonObject = {
        "envelope": {
            "protected": {
                "artifact_type": "nodetrust.claimset",
                "canonicalization": "RFC8785",
                "claimset_id": claimset_id,
                "digest_algorithm": "sha-256",
                "key_id": "producer-key-v1",
                "payload_digest": f"sha256:{_digest(payload_bytes)}",
                "payload_size": len(payload_bytes),
                "recorded_from": "2026-09-09T00:00:00Z",
                "run_id": run_id,
                "schema_version": 1,
                "semantic_digest": _digest(f"{label}:semantics".encode()),
                "semantic_projection_version": 1,
                "signature_algorithm": "Ed25519",
            },
            "signature": "A" * 86,
        },
        "payload": payload,
    }
    return run_id, signed


def _retain_claimset(root: Path, claimset: Mapping[str, object]) -> Path:
    content = _canonical_bytes(claimset)
    digest = _digest(content)
    destination = root / "objects" / digest[:2] / digest
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    destination.chmod(0o444)
    return destination


def _file_snapshot(root: Path) -> dict[str, tuple[bytes, int]]:
    if not root.exists():
        return {}
    return {
        str(path.relative_to(root)): (path.read_bytes(), path.stat().st_mode & 0o777)
        for path in root.rglob("*")
        if path.is_file()
    }


class _ClaimSetBoundaryHarness(RecoveryManager):
    """No authoritative run exists; recovery must use the retained ClaimSet."""

    def __init__(
        self,
        artifact_root: Path,
        recovery_root: Path,
        events: list[str],
        fault_injector: Callable[[str], None],
    ) -> None:
        super().__init__(
            "postgresql://unused.invalid/nodetrust",
            artifact_root,
            recovery_root,
            fault_injector=fault_injector,
        )
        self.events = events

    def _load_run(self, run_id: str) -> JsonObject:
        self.events.append(f"authoritative-run-absent:{run_id}")
        raise RecoveryError(
            "RUN_NOT_FOUND",
            "the authoritative run is absent",
            next_action="recover from retained immutable input",
        )


def _checkpointing_run(label: str, *, state: str = "checkpointing") -> JsonObject:
    run_id = _stable_id(f"{label}:run")
    state_value: JsonObject = {"state": state}
    if state == "checkpointing":
        state_value.update(
            {
                "checkpoint_id": _stable_id(f"{label}:checkpoint"),
                "verification_state": "pending",
            }
        )
    return {
        "artifacts": [],
        "config_hash": _digest(f"{label}:config".encode()),
        "run_id": run_id,
        "state": state_value,
    }


class _CommittedBoundaryHarness(RecoveryManager):
    """Expose only read observations before the archive side effect."""

    def __init__(
        self,
        artifact_root: Path,
        recovery_root: Path,
        run: JsonObject,
        events: list[str],
        fault_injector: Callable[[str], None],
        *,
        outbox_high_water_mark: int | None = 17,
    ) -> None:
        super().__init__(
            "postgresql://unused.invalid/nodetrust",
            artifact_root,
            recovery_root,
            fault_injector=fault_injector,
        )
        self.run = copy.deepcopy(run)
        self.events = events
        self.observed_outbox_high_water_mark = outbox_high_water_mark
        self.completed: list[str] = []

    def _load_run(self, run_id: str) -> JsonObject:
        self.events.append(f"authoritative-run:{run_id}")
        assert run_id == self.run["run_id"]
        return copy.deepcopy(self.run)

    def _outbox_high_water_mark(self) -> int:
        self.events.append("authoritative-outbox")
        if self.observed_outbox_high_water_mark is None:
            raise RecoveryError(
                "OUTBOX_POSITION_AMBIGUOUS",
                "the authoritative outbox position is unavailable",
                next_action="verify the committed run and outbox transaction",
            )
        return self.observed_outbox_high_water_mark

    def _preflight(self) -> tuple[Any, Any]:
        self.events.append("read-only-medium-preflight")
        return (
            _ObservedMedium("observed-primary-disk", False),
            _ObservedMedium("observed-encrypted-recovery-disk", True),
        )

    def _create_archive(self, destination: Path) -> int:
        del destination
        self.events.append("archive-started")
        raise _NextSideEffectReached("archive work began before the injected interruption")

    def _complete_run(self, manifest: JsonObject, *, database_url: str | None = None) -> None:
        del database_url
        self.events.append("run-completed")
        self.completed.append(cast(str, manifest["checkpoint_id"]))


def _observe_safe_state(manager: RecoveryManager, run_id: str) -> tuple[bool, bool]:
    observe = getattr(manager, "observe_safe_state", None)
    assert callable(observe), "OPS-006 requires a public read-only safe-state observation"
    observed = observe(run_id)
    selectable = getattr(observed, "checkpoint_selectable", None)
    completed = getattr(observed, "run_completed", None)
    assert isinstance(selectable, bool)
    assert isinstance(completed, bool)
    return selectable, completed


def test_safe_state_observation_is_public_typed_immutable_and_not_fault_derived(
    tmp_path: Path,
) -> None:
    surface = importlib.import_module("nodetrust_storage")
    safe_state_type = getattr(surface, "RecoverySafeState", None)
    assert isinstance(safe_state_type, type), (
        "nodetrust_storage must export the typed RecoverySafeState observation"
    )
    assert get_type_hints(safe_state_type) == {
        "checkpoint_selectable": bool,
        "run_completed": bool,
    }

    operation = getattr(RecoveryManager, "observe_safe_state", None)
    assert callable(operation)
    parameters = inspect.signature(operation).parameters
    assert tuple(parameters) == ("self", "run_id")
    assert all(
        parameter.kind is not inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    )

    events: list[str] = []
    run = _checkpointing_run("typed-safe-state")
    manager = _CommittedBoundaryHarness(
        tmp_path / "artifacts",
        tmp_path / "recovery",
        run,
        events,
        lambda _stage: None,
    )
    (tmp_path / "recovery").mkdir()
    observed = operation(manager, cast(str, run["run_id"]))

    assert type(observed) is safe_state_type
    assert _observe_safe_state(manager, cast(str, run["run_id"])) == (False, False)
    assert any(event.startswith("authoritative-run:") for event in events)
    with pytest.raises((AttributeError, TypeError)):
        setattr(observed, "run_completed", True)
    with pytest.raises(TypeError):
        operation(
            manager,
            cast(str, run["run_id"]),
            fault=_AFTER_DATABASE_OUTBOX,
            checkpoint_selectable=True,
            run_completed=True,
        )


def test_after_claimset_publication_interrupts_retained_signed_input_before_replay_planning(
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    recovery_root = tmp_path / "recovery"
    recovery_root.mkdir()
    run_id, claimset = _signed_claimset("claimset-boundary")
    retained = _retain_claimset(artifact_root, claimset)
    before_artifacts = _file_snapshot(artifact_root)
    events: list[str] = []

    def interrupt(stage: str) -> None:
        events.append(f"fault:{stage}")
        if stage == _AFTER_CLAIMSET:
            raise _InjectedFault(stage)

    manager = _ClaimSetBoundaryHarness(
        artifact_root,
        recovery_root,
        events,
        interrupt,
    )

    with pytest.raises(RecoveryError) as captured:
        manager.resume_interrupted(run_id)

    assert captured.value.code == "CHECKPOINT_INTERRUPTED"
    assert events[-1] == f"fault:{_AFTER_CLAIMSET}"
    assert retained.read_bytes() == _canonical_bytes(claimset)
    assert _file_snapshot(artifact_root) == before_artifacts
    assert _file_snapshot(recovery_root) == {}
    assert _observe_safe_state(manager, run_id) == (False, False)


@pytest.mark.parametrize("corruption", ("unsigned", "payload-digest-mismatch"))
def test_claimset_boundary_rejects_unverified_retained_input(
    tmp_path: Path,
    corruption: str,
) -> None:
    artifact_root = tmp_path / corruption / "artifacts"
    recovery_root = tmp_path / corruption / "recovery"
    recovery_root.mkdir(parents=True)
    run_id, claimset = _signed_claimset(f"claimset-{corruption}")
    envelope = cast(JsonObject, claimset["envelope"])
    if corruption == "unsigned":
        envelope["signature"] = ""
    else:
        protected = cast(JsonObject, envelope["protected"])
        protected["payload_digest"] = f"sha256:{'0' * 64}"
    _retain_claimset(artifact_root, claimset)
    events: list[str] = []
    manager = _ClaimSetBoundaryHarness(
        artifact_root,
        recovery_root,
        events,
        lambda stage: events.append(f"fault:{stage}"),
    )

    with pytest.raises(RecoveryError):
        manager.resume_interrupted(run_id)

    assert f"fault:{_AFTER_CLAIMSET}" not in events
    assert _file_snapshot(recovery_root) == {}


def test_after_database_outbox_commit_interrupts_before_archive_work(
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    recovery_root = tmp_path / "recovery"
    recovery_root.mkdir()
    run = _checkpointing_run("database-outbox-boundary")
    events: list[str] = []

    def interrupt(stage: str) -> None:
        events.append(f"fault:{stage}")
        if stage == _AFTER_DATABASE_OUTBOX:
            raise _InjectedFault(stage)

    manager = _CommittedBoundaryHarness(
        artifact_root,
        recovery_root,
        run,
        events,
        interrupt,
    )

    with pytest.raises(RecoveryError) as captured:
        manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert captured.value.code == "CHECKPOINT_INTERRUPTED"
    fault_event = f"fault:{_AFTER_DATABASE_OUTBOX}"
    assert f"authoritative-run:{run['run_id']}" in events
    assert "authoritative-outbox" in events
    assert fault_event in events
    assert (
        events.index(f"authoritative-run:{run['run_id']}")
        < events.index("authoritative-outbox")
        < events.index(fault_event)
    )
    assert "archive-started" not in events
    assert "run-completed" not in events
    assert manager.completed == []
    assert _file_snapshot(recovery_root) == {}
    assert _observe_safe_state(manager, cast(str, run["run_id"])) == (False, False)


def test_database_outbox_boundary_rejects_a_run_in_the_wrong_phase(
    tmp_path: Path,
) -> None:
    recovery_root = tmp_path / "wrong-phase" / "recovery"
    recovery_root.mkdir(parents=True)
    run = _checkpointing_run("wrong-phase", state="planned")
    events: list[str] = []
    manager = _CommittedBoundaryHarness(
        tmp_path / "wrong-phase" / "artifacts",
        recovery_root,
        run,
        events,
        lambda stage: events.append(f"fault:{stage}"),
    )

    with pytest.raises(RecoveryError):
        manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert f"fault:{_AFTER_DATABASE_OUTBOX}" not in events
    assert "authoritative-outbox" not in events
    assert "archive-started" not in events
    assert "run-completed" not in events


def test_database_outbox_boundary_rejects_an_ambiguous_outbox_position(
    tmp_path: Path,
) -> None:
    recovery_root = tmp_path / "ambiguous-outbox" / "recovery"
    recovery_root.mkdir(parents=True)
    run = _checkpointing_run("ambiguous-outbox")
    events: list[str] = []
    manager = _CommittedBoundaryHarness(
        tmp_path / "ambiguous-outbox" / "artifacts",
        recovery_root,
        run,
        events,
        lambda stage: events.append(f"fault:{stage}"),
        outbox_high_water_mark=None,
    )

    with pytest.raises(RecoveryError) as captured:
        manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert captured.value.code == "OUTBOX_POSITION_AMBIGUOUS"
    assert events[:2] == [
        f"authoritative-run:{run['run_id']}",
        "authoritative-outbox",
    ]
    assert f"fault:{_AFTER_DATABASE_OUTBOX}" not in events
    assert "archive-started" not in events
    assert "run-completed" not in events


def test_early_boundaries_keep_the_established_recovery_phase_seams() -> None:
    for operation in (
        "_create_archive",
        "_copy_artifacts",
        "_build_manifest",
        "_complete_run",
        "restore_latest",
    ):
        assert callable(getattr(RecoveryManager, operation, None)), operation

    restore_parameters = inspect.signature(RecoveryManager.restore_latest).parameters
    assert "graph_rebuilder" in restore_parameters
