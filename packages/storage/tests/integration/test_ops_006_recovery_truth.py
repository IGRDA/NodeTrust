"""OPS-006 recovery truth must be measured before completion is advertised.

These bounded units use controlled storage/process seams, but exercise only the public
``RecoveryManager`` operations.  Medium identities remain observations made by the host
probe; none is accepted from a recovery caller.
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol, cast
from uuid import UUID, uuid5

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from nodetrust_storage import (
    GraphRecoveryMeasurement,
    RecoveryError,
    RecoveryManager,
    SnapshotMeasurement,
)

JsonObject = dict[str, Any]
_FIXTURE_NAMESPACE = UUID("c31c4d6c-a13e-59b2-af6b-6be294628866")
_ARCHIVE_BYTES = b"mechanically-restorable-postgresql-archive"
_TRUTH_PATHS = (
    ("archive_restore_verified",),
    ("artifact_restore_verified",),
    ("deletion_catalog_verified",),
    ("outbox_position_verified",),
    ("fact_evidence_digests_verified",),
    ("graph_rebuild", "semantic_equality_verified"),
)


@dataclass(frozen=True, slots=True)
class _ObservedMedium:
    physical_store_id: str
    encrypted: bool
    available_bytes: int = 1_073_741_824


class _GraphObserver(Protocol):
    """Trusted projection adapter reports what it actually observed."""

    def __call__(
        self,
        start_event_id: int,
        through_event_id: int,
    ) -> GraphRecoveryMeasurement | None: ...


class _InjectedFault(RuntimeError):
    """A test-only process interruption, never a medium attestation."""


def _stable_id(label: str) -> str:
    return str(uuid5(_FIXTURE_NAMESPACE, label))


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _refresh_manifest_digest(manifest: JsonObject) -> None:
    projection = copy.deepcopy(manifest)
    projected_publication = cast(JsonObject, projection["publication"])
    projected_publication["manifest_digest"] = "0" * 64
    publication = cast(JsonObject, manifest["publication"])
    publication["manifest_digest"] = _digest(_canonical_bytes(projection))


def _run_fixture(label: str, content: bytes) -> JsonObject:
    return {
        "schema_version": "1.0.0",
        "run_id": _stable_id(f"{label}:run"),
        "config_hash": _digest(f"{label}:config".encode()),
        "state": {
            "state": "checkpointing",
            "checkpoint_id": _stable_id(f"{label}:checkpoint"),
            "verification_state": "pending",
        },
        "execution": {"mode": "synthetic"},
        "source_snapshot": {
            "snapshot_id": f"snapshot-{label}",
            "digest_algorithm": "sha256",
            "digest": _digest(f"{label}:snapshot".encode()),
        },
        "artifacts": [
            {
                "artifact_id": _stable_id(f"{label}:document"),
                "artifact_type": "document",
                "digest_algorithm": "sha256",
                "digest": _digest(content),
                "size_bytes": len(content),
            }
        ],
    }


def _write_primary_artifact(root: Path, content: bytes) -> None:
    digest = _digest(content)
    destination = root / "objects" / digest[:2] / digest
    destination.parent.mkdir(parents=True)
    destination.write_bytes(content)


class _RecoveryHarness(RecoveryManager):
    """Deterministic low-level capabilities for public recovery behavior tests."""

    def __init__(
        self,
        artifact_root: Path,
        recovery_root: Path,
        run: JsonObject,
        *,
        fault_injector: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(
            "postgresql://unused.invalid/nodetrust",
            artifact_root,
            recovery_root,
            fault_injector=fault_injector,
        )
        self.run = copy.deepcopy(run)
        self.completed: list[tuple[str, str | None]] = []
        self.restored_archives: list[tuple[Path, str]] = []
        self.lifecycle: list[str] = []
        self.primary_measurement_calls: list[str] = []
        self.archive_measurement_calls: list[Path] = []
        self.restored_measurement_calls: list[str] = []
        measurement = SnapshotMeasurement(
            outbox_high_water_mark=17,
            fact_evidence_digest=_digest(f"{run['run_id']}:fact-evidence".encode()),
            graph_semantic_digest=_digest(f"{run['run_id']}:graph".encode()),
            postgresql_version="17.6",
            database_schema_version="1.0.0",
            migration_digest=_digest(b"0009_citation_content_projection"),
            config_hash=cast(str, run["config_hash"]),
        )
        self.primary_snapshot_measurement: SnapshotMeasurement | None = measurement
        self.archive_snapshot_measurement: SnapshotMeasurement | None = measurement
        self.restored_snapshot_measurement: SnapshotMeasurement | None = measurement
        self.archive_graph_measurement: GraphRecoveryMeasurement | None = GraphRecoveryMeasurement(
            start_event_id=0,
            through_event_id=17,
            semantic_digest=measurement.graph_semantic_digest,
        )
        self.verification_cleanup_error: OSError | None = None
        self.recovery_available_bytes = 1_073_741_824
        self.host_probe_calls: list[Path] = []

    def _load_run(self, run_id: str) -> JsonObject:
        assert run_id == self.run["run_id"]
        return copy.deepcopy(self.run)

    def _create_archive(self, destination: Path) -> int:
        destination.write_bytes(_ARCHIVE_BYTES)
        (destination.parent / ".archive-complete").write_text("complete", encoding="utf-8")
        return 17

    def _copy_artifacts(
        self,
        run: JsonObject,
        destination: Path,
        checkpoint_id: str,
    ) -> tuple[list[Any], JsonObject]:
        artifacts, deletion = super()._copy_artifacts(run, destination, checkpoint_id)
        (destination / ".copy-complete").write_text("complete", encoding="utf-8")
        return cast(list[Any], artifacts), deletion

    def _postgres_version(self) -> str:
        return "17.6"

    def _world_clock_as_of(self, run_id: str) -> str:
        assert run_id == self.run["run_id"]
        return "2026-09-08T00:00:00Z"

    def _complete_run(self, manifest: JsonObject, *, database_url: str | None = None) -> None:
        self.lifecycle.append("completed")
        self.completed.append((cast(str, manifest["checkpoint_id"]), database_url))

    def _restore_archive(self, archive: Path, destination_database_url: str) -> None:
        self.lifecycle.append("archive-restored")
        self.restored_archives.append((archive, destination_database_url))

    def _measure_primary_snapshot(self, database_url: str) -> SnapshotMeasurement | None:
        self.primary_measurement_calls.append(database_url)
        return self.primary_snapshot_measurement

    def _measure_archive_snapshot(self, archive: Path) -> SnapshotMeasurement | None:
        self.archive_measurement_calls.append(archive)
        return self.archive_snapshot_measurement

    def _measure_restored_snapshot(self, database_url: str) -> SnapshotMeasurement | None:
        self.restored_measurement_calls.append(database_url)
        return self.restored_snapshot_measurement

    def _measure_archive_graph(self, archive: Path) -> GraphRecoveryMeasurement | None:
        assert archive.is_file()
        return self.archive_graph_measurement

    def _cleanup_restore_verification(self, database_url: str) -> None:
        self.lifecycle.append(f"cleanup:{database_url}")
        if self.verification_cleanup_error is not None:
            raise self.verification_cleanup_error


class _PreflightOverrideHarness(_RecoveryHarness):
    """Adversarial subclass: restore must not delegate host observation to this hook."""

    def __init__(self, artifact_root: Path, recovery_root: Path, run: JsonObject) -> None:
        super().__init__(artifact_root, recovery_root, run)
        self.preflight_override_calls = 0

    def _preflight(self) -> tuple[Any, Any]:
        self.preflight_override_calls += 1
        raise AssertionError("restore delegated replacement-medium observation to _preflight")


def _manager_fixture(
    tmp_path: Path,
    label: str,
    monkeypatch: pytest.MonkeyPatch,
    *,
    fault_injector: Callable[[str], None] | None = None,
) -> tuple[_RecoveryHarness, JsonObject, Path, Path]:
    artifact_root = tmp_path / label / "primary-artifacts"
    recovery_root = tmp_path / label / "encrypted-recovery-medium"
    content = f"retained evidence for {label}".encode()
    run = _run_fixture(label, content)
    _write_primary_artifact(artifact_root, content)
    recovery_root.mkdir(parents=True)
    manager = _RecoveryHarness(
        artifact_root,
        recovery_root,
        run,
        fault_injector=fault_injector,
    )

    primary_resolved = artifact_root.resolve()
    recovery_resolved = recovery_root.resolve()

    def probe(path: Path) -> _ObservedMedium:
        resolved = path.resolve()
        manager.host_probe_calls.append(resolved)
        if resolved == primary_resolved or resolved.is_relative_to(primary_resolved):
            return _ObservedMedium("observed-primary-disk", False)
        if resolved == recovery_resolved or resolved.is_relative_to(recovery_resolved):
            return _ObservedMedium(
                "observed-encrypted-recovery-disk",
                True,
                available_bytes=manager.recovery_available_bytes,
            )
        raise AssertionError(f"unexpected checkpoint host probe: {resolved}")

    monkeypatch.setattr(_recovery_module(), "_probe_medium", probe)
    return manager, run, artifact_root, recovery_root


def _published_manifests(recovery_root: Path) -> tuple[Path, ...]:
    checkpoint_root = recovery_root / "checkpoints"
    if not checkpoint_root.is_dir():
        return ()
    return tuple(sorted(checkpoint_root.glob("*/manifest.json")))


def _set_truth_value(manifest: JsonObject, path: Sequence[str], value: bool) -> None:
    current = cast(JsonObject, manifest["restore_verification"])
    for key in path[:-1]:
        current = cast(JsonObject, current[key])
    current[path[-1]] = value


@pytest.mark.parametrize("truth_path", _TRUTH_PATHS, ids=lambda path: "-".join(path))
def test_unmeasured_truth_cannot_be_asserted_into_a_selectable_checkpoint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    truth_path: tuple[str, ...],
) -> None:
    """Every CTR-026 restore claim must be an obtained result, not a trusted boolean."""

    publication_stages: list[str] = []

    def observe_publication(stage: str) -> None:
        publication_stages.append(stage)

    manager, run, _, recovery_root = _manager_fixture(
        tmp_path,
        "truth-" + "-".join(truth_path),
        monkeypatch,
        fault_injector=observe_publication,
    )
    build_manifest = manager._build_manifest

    def build_failed_truth(
        *,
        run: JsonObject,
        checkpoint_id: str,
        config_hash: str,
        archive_path: Path,
        artifacts: Sequence[Any],
        deletion: JsonObject,
        high_water_mark: int,
        primary: Any,
        recovery: Any,
    ) -> JsonObject:
        manifest = build_manifest(
            run=run,
            checkpoint_id=checkpoint_id,
            config_hash=config_hash,
            archive_path=archive_path,
            artifacts=artifacts,
            deletion=deletion,
            high_water_mark=high_water_mark,
            primary=primary,
            recovery=recovery,
        )
        _set_truth_value(manifest, truth_path, False)
        _refresh_manifest_digest(manifest)
        return manifest

    monkeypatch.setattr(manager, "_build_manifest", build_failed_truth)

    with pytest.raises(RecoveryError):
        manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert "after_manifest_publication" not in publication_stages
    assert not _published_manifests(recovery_root)
    assert not manager.completed


def test_checkpoint_restores_the_archive_before_completion_or_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager, run, _, recovery_root = _manager_fixture(
        tmp_path, "restore-before-publish", monkeypatch
    )
    restore_observed_when_manifest_became_selectable: list[bool] = []

    def observe_publication(stage: str) -> None:
        if stage == "after_manifest_publication":
            restore_observed_when_manifest_became_selectable.append(bool(manager.restored_archives))

    monkeypatch.setattr(manager, "_fault_injector", observe_publication)

    manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert manager.restored_archives, (
        "archive_restore_verified cannot become true until the new archive was actually restored"
    )
    assert restore_observed_when_manifest_became_selectable == [True]
    assert manager.completed
    assert _published_manifests(recovery_root)


def _nonclosed_candidate_manifest(
    checkpoint_id: str,
    *,
    created_at: str,
    recovery_store_id: str = "observed-encrypted-recovery-disk",
) -> JsonObject:
    return {
        "checkpoint_id": checkpoint_id,
        "created_at": created_at,
        "status": "verified",
        "restorable": True,
        "invalidation": None,
        "outbox_high_water_mark": 17,
        "failure_domain": {
            "primary_store": {
                "physical_store_id": "historical-primary-disk",
                "identity_basis": "os_physical_store_id",
                "medium_kind": "internal_disk",
            },
            "recovery_store": {
                "physical_store_id": recovery_store_id,
                "identity_basis": "os_physical_store_id",
                "medium_kind": "external_local_medium",
                "encryption": {
                    "status": "verified",
                    "scheme": "luks2",
                    "encryption_id": "observed-encrypted-volume",
                },
            },
        },
    }


def _write_candidate(root: Path, manifest: JsonObject) -> Path:
    checkpoint_id = cast(str, manifest["checkpoint_id"])
    checkpoint_root = root / "checkpoints" / checkpoint_id
    artifact_root = checkpoint_root / "content" / "artifacts"
    artifact_root.mkdir(parents=True)
    (artifact_root / "retained.bin").write_bytes(b"retained")
    (checkpoint_root / "content" / "database.dump").write_bytes(_ARCHIVE_BYTES)
    manifest_path = checkpoint_root / "manifest.json"
    manifest_path.write_bytes(_canonical_bytes(manifest))
    return manifest_path


def test_restore_rejects_a_nonclosed_manifest_even_when_a_callback_returns_true(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A callback boolean cannot upgrade an incomplete mapping into a CTR-026 checkpoint."""

    manager, _, _, recovery_root = _manager_fixture(
        tmp_path,
        "nonclosed-candidate",
        monkeypatch,
    )
    manifest = _nonclosed_candidate_manifest(
        _stable_id("nonclosed-candidate:checkpoint"),
        created_at="2026-09-08T08:00:00Z",
    )
    _write_candidate(recovery_root, manifest)

    def incomplete_candidate_cannot_be_blessed(
        _manifest: JsonObject,
        _checkpoint_root: Path,
        _replacement: object,
        _recovery: object,
    ) -> None:
        """Model a permissive extension hook; schema closure must precede it."""

    monkeypatch.setattr(
        manager,
        "_verify_published_manifest",
        incomplete_candidate_cannot_be_blessed,
    )

    with pytest.raises(RecoveryError):
        _restore_checkpoint(
            manager,
            recovery_root,
            tmp_path / "nonclosed-candidate" / "replacement" / "restored-artifacts",
            lambda _start, _through: True,
            monkeypatch,
        )

    assert not manager.completed


def _clone_as_newer_invalid_checkpoint(
    recovery_root: Path,
    source_manifest: JsonObject,
) -> tuple[Path, JsonObject]:
    source_id = cast(str, source_manifest["checkpoint_id"])
    newer_id = _stable_id("newest-valid:newer")
    source_root = recovery_root / "checkpoints" / source_id
    newer_root = recovery_root / "checkpoints" / newer_id
    shutil.copytree(source_root, newer_root)
    newer = copy.deepcopy(source_manifest)
    newer.update(
        {
            "checkpoint_id": newer_id,
            "created_at": "2026-09-08T09:00:00Z",
            "status": "invalidated",
            "restorable": False,
            "invalidation": {
                "category": "artifact_integrity_failed",
                "code": "ARTIFACT_INTEGRITY_FAILED",
                "detail": "newer checkpoint failed verification",
                "invalidated_at": "2026-09-08T09:00:00Z",
                "next_options": [
                    {
                        "action": "publish_clean_checkpoint",
                        "description": "retain the previous valid checkpoint",
                        "requires_authorization": False,
                    }
                ],
            },
        }
    )
    _refresh_manifest_digest(newer)
    manifest_path = newer_root / "manifest.json"
    manifest_path.write_bytes(_canonical_bytes(newer))
    return manifest_path, newer


def test_restore_selects_previous_valid_checkpoint_when_newer_material_is_invalid(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager, run, _, recovery_root = _manager_fixture(tmp_path, "newest-valid", monkeypatch)
    older = manager.create_checkpoint(
        cast(str, run["run_id"]),
        cast(str, run["config_hash"]),
    )
    older_path = recovery_root / "checkpoints" / cast(str, older["checkpoint_id"]) / "manifest.json"
    newer_path, newer = _clone_as_newer_invalid_checkpoint(recovery_root, older)
    older_bytes = older_path.read_bytes()

    try:
        restored = _restore_checkpoint(
            manager,
            recovery_root,
            tmp_path / "newest-valid" / "replacement" / "restored-artifacts",
            _matching_graph_observer(manager),
            monkeypatch,
        )
    except RecoveryError as error:
        pytest.fail(
            f"restore chose invalid newer material instead of the valid checkpoint: {error.code}"
        )

    assert restored["checkpoint_id"] == older["checkpoint_id"]
    assert newer["status"] == "invalidated"
    assert older_path.read_bytes() == older_bytes
    assert newer_path.is_file()


def _recovery_module() -> ModuleType:
    module = sys.modules.get(RecoveryManager.__module__)
    assert isinstance(module, ModuleType)
    return module


def _restore_checkpoint(
    manager: _RecoveryHarness,
    recovery_root: Path,
    destination_root: Path,
    graph_observer: _GraphObserver | Callable[[int, int], object],
    monkeypatch: pytest.MonkeyPatch,
) -> JsonObject:
    replacement_mount = destination_root.parent
    replacement_mount.mkdir(parents=True, exist_ok=True)
    recovery_resolved = recovery_root.resolve()
    replacement_resolved = replacement_mount.resolve()

    def probe(path: Path) -> _ObservedMedium:
        resolved = path.resolve()
        if resolved == recovery_resolved or resolved.is_relative_to(recovery_resolved):
            return _ObservedMedium("observed-encrypted-recovery-disk", True)
        if resolved == replacement_resolved or resolved.is_relative_to(replacement_resolved):
            return _ObservedMedium("replacement-primary-disk", False)
        raise AssertionError(f"unexpected recovery host probe: {resolved}")

    monkeypatch.setattr(_recovery_module(), "_probe_medium", probe)
    restored = manager.restore_latest(
        "postgresql://replacement.invalid/nodetrust",
        destination_root,
        cast(Callable[[int, int], Any], graph_observer),
    )
    assert isinstance(restored, dict)
    return restored


def _matching_graph_observer(manager: _RecoveryHarness) -> _GraphObserver:
    expected = manager.archive_snapshot_measurement
    assert expected is not None

    def observe(start_event_id: int, through_event_id: int) -> GraphRecoveryMeasurement:
        manager.lifecycle.append("graph-equality-observed")
        return GraphRecoveryMeasurement(
            start_event_id=start_event_id,
            through_event_id=through_event_id,
            semantic_digest=expected.graph_semantic_digest,
        )

    return observe


def _error_subject(error: RecoveryError) -> str:
    return f"{getattr(error, 'code', '')} {error}".lower()


def _replace_measurement(
    measurement: SnapshotMeasurement,
    field: str,
    value: object,
) -> SnapshotMeasurement:
    if field == "outbox_high_water_mark":
        assert isinstance(value, int)
        return replace(measurement, outbox_high_water_mark=value)
    assert isinstance(value, str)
    if field == "fact_evidence_digest":
        return replace(measurement, fact_evidence_digest=value)
    if field == "postgresql_version":
        return replace(measurement, postgresql_version=value)
    if field == "database_schema_version":
        return replace(measurement, database_schema_version=value)
    if field == "migration_digest":
        return replace(measurement, migration_digest=value)
    if field == "config_hash":
        return replace(measurement, config_hash=value)
    raise AssertionError(f"unsupported fixture measurement field: {field}")


@pytest.mark.parametrize(
    "missing_observation",
    (
        "primary_snapshot_measurement",
        "archive_snapshot_measurement",
        "restored_snapshot_measurement",
        "archive_graph_measurement",
    ),
)
def test_checkpoint_without_a_required_mechanical_observation_is_not_selectable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    missing_observation: str,
) -> None:
    manager, run, _, recovery_root = _manager_fixture(
        tmp_path,
        f"missing-{missing_observation}",
        monkeypatch,
    )
    setattr(manager, missing_observation, None)

    with pytest.raises(RecoveryError):
        manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert not manager.completed
    assert not _published_manifests(recovery_root)


@pytest.mark.parametrize("unmeasured_result", (None, True), ids=("none", "bare-boolean"))
def test_restore_requires_a_structured_event_zero_graph_observation_before_completion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    unmeasured_result: object,
) -> None:
    manager, run, _, recovery_root = _manager_fixture(
        tmp_path, "missing-restore-graph", monkeypatch
    )
    manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    completion_count = len(manager.completed)

    def no_observation(_start_event_id: int, _through_event_id: int) -> object:
        return unmeasured_result

    with pytest.raises(RecoveryError):
        _restore_checkpoint(
            manager,
            recovery_root,
            tmp_path / "missing-restore-graph" / "replacement" / "artifacts",
            no_observation,
            monkeypatch,
        )

    assert len(manager.completed) == completion_count


@pytest.mark.parametrize(
    ("altered_field", "altered_value"),
    (
        ("outbox_high_water_mark", 18),
        ("fact_evidence_digest", _digest(b"altered-restored-fact-evidence")),
    ),
)
def test_restore_rejects_a_database_snapshot_that_differs_from_the_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    altered_field: str,
    altered_value: object,
) -> None:
    manager, run, _, recovery_root = _manager_fixture(
        tmp_path, f"altered-{altered_field}", monkeypatch
    )
    manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    expected = manager.archive_snapshot_measurement
    assert expected is not None
    manager.restored_snapshot_measurement = _replace_measurement(
        expected, altered_field, altered_value
    )
    completion_count = len(manager.completed)

    with pytest.raises(RecoveryError) as captured:
        _restore_checkpoint(
            manager,
            recovery_root,
            tmp_path / f"altered-{altered_field}" / "replacement" / "artifacts",
            _matching_graph_observer(manager),
            monkeypatch,
        )

    assert altered_field.split("_")[0] in _error_subject(captured.value)
    assert len(manager.completed) == completion_count


def test_restore_rejects_graph_semantics_that_differ_from_the_archive_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager, run, _, recovery_root = _manager_fixture(tmp_path, "altered-graph", monkeypatch)
    manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    completion_count = len(manager.completed)

    def altered_graph(start_event_id: int, through_event_id: int) -> GraphRecoveryMeasurement:
        return GraphRecoveryMeasurement(
            start_event_id=start_event_id,
            through_event_id=through_event_id,
            semantic_digest=_digest(b"altered-destination-graph"),
        )

    with pytest.raises(RecoveryError) as captured:
        _restore_checkpoint(
            manager,
            recovery_root,
            tmp_path / "altered-graph" / "replacement" / "artifacts",
            altered_graph,
            monkeypatch,
        )

    assert "graph" in _error_subject(captured.value) or "semantic" in _error_subject(captured.value)
    assert len(manager.completed) == completion_count


@pytest.mark.parametrize(
    ("compatibility_field", "incompatible_value"),
    (
        ("postgresql_version", "16.0"),
        ("database_schema_version", "999.0.0"),
        ("migration_digest", _digest(b"different-migration-set")),
        ("config_hash", _digest(b"different-run-config")),
    ),
)
def test_checkpoint_compatibility_is_observed_not_unconditionally_asserted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    compatibility_field: str,
    incompatible_value: object,
) -> None:
    manager, run, _, recovery_root = _manager_fixture(
        tmp_path,
        f"incompatible-{compatibility_field}",
        monkeypatch,
    )
    measured = manager.restored_snapshot_measurement
    assert measured is not None
    manager.restored_snapshot_measurement = _replace_measurement(
        measured, compatibility_field, incompatible_value
    )

    with pytest.raises(RecoveryError):
        manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert not manager.completed
    assert not _published_manifests(recovery_root)


def test_checkpoint_capacity_claim_is_derived_from_observed_available_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager, run, _, recovery_root = _manager_fixture(
        tmp_path, "insufficient-capacity", monkeypatch
    )
    manager.recovery_available_bytes = 1

    with pytest.raises(RecoveryError) as captured:
        manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert "capacity" in _error_subject(captured.value) or "space" in _error_subject(captured.value)
    assert not manager.completed
    assert not _published_manifests(recovery_root)


@settings(
    derandomize=True,
    max_examples=5,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(unmanifested_content=st.binary(min_size=1, max_size=64))
def test_restore_rejects_bytes_absent_from_the_closed_artifact_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    unmanifested_content: bytes,
) -> None:
    label = f"unmanifested-content-{_digest(unmanifested_content)[:12]}"
    case_root = tmp_path / f"case-{len(tuple(tmp_path.iterdir()))}"
    manager, run, _, recovery_root = _manager_fixture(case_root, label, monkeypatch)
    manifest = manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    checkpoint_root = recovery_root / "checkpoints" / cast(str, manifest["checkpoint_id"])
    unmanifested_digest = _digest(unmanifested_content)
    unmanifested = (
        checkpoint_root
        / "content"
        / "artifacts"
        / "objects"
        / unmanifested_digest[:2]
        / unmanifested_digest
    )
    unmanifested.parent.mkdir(parents=True, exist_ok=True)
    unmanifested.write_bytes(unmanifested_content)
    completion_count = len(manager.completed)

    with pytest.raises(RecoveryError):
        _restore_checkpoint(
            manager,
            recovery_root,
            case_root / label / "replacement" / "artifacts",
            _matching_graph_observer(manager),
            monkeypatch,
        )

    assert len(manager.completed) == completion_count


def _replace_deletion_catalog_and_add_prohibited_artifact(
    recovery_root: Path,
    manifest: JsonObject,
    prohibited_content: bytes,
) -> None:
    checkpoint_root = recovery_root / "checkpoints" / cast(str, manifest["checkpoint_id"])
    objects_root = checkpoint_root / "content" / "artifacts" / "objects"
    artifact_root = cast(JsonObject, manifest["artifact_root"])
    artifacts = cast(list[JsonObject], artifact_root["artifacts"])
    copy_verification = cast(JsonObject, manifest["copy_verification"])
    copy_proofs = cast(list[JsonObject], copy_verification["artifacts"])
    deletion_artifact = next(
        artifact for artifact in artifacts if artifact["artifact_type"] == "deletion_catalog"
    )
    deletion_proof = next(
        proof for proof in copy_proofs if proof["object_id"] == deletion_artifact["artifact_id"]
    )
    old_catalog_digest = cast(str, deletion_artifact["digest"])
    old_catalog_path = objects_root / old_catalog_digest[:2] / old_catalog_digest
    prohibited_digest = _digest(prohibited_content)
    catalog_bytes = _canonical_bytes(
        {"prohibited_digests": [prohibited_digest], "schema_version": "1.0.0"}
    )
    catalog_digest = _digest(catalog_bytes)
    catalog_path = objects_root / catalog_digest[:2] / catalog_digest
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_path.write_bytes(catalog_bytes)
    old_catalog_path.unlink()
    deletion_artifact.update({"digest": catalog_digest, "size_bytes": len(catalog_bytes)})
    deletion_proof.update(
        {
            "expected_digest": catalog_digest,
            "read_back_digest": catalog_digest,
            "expected_size_bytes": len(catalog_bytes),
            "read_back_size_bytes": len(catalog_bytes),
        }
    )
    deletion_control = cast(JsonObject, manifest["deletion_control"])
    deletion_control["deletion_catalog_digest"] = catalog_digest

    prohibited_id = _stable_id("manifested-prohibited:artifact")
    prohibited_artifact: JsonObject = {
        "artifact_id": prohibited_id,
        "artifact_type": "document",
        "digest_algorithm": "sha256",
        "digest": prohibited_digest,
        "size_bytes": len(prohibited_content),
        "sequence": len(artifacts),
    }
    artifacts.append(prohibited_artifact)
    prohibited_path = objects_root / prohibited_digest[:2] / prohibited_digest
    prohibited_path.parent.mkdir(parents=True, exist_ok=True)
    prohibited_path.write_bytes(prohibited_content)
    copy_proofs.append(
        {
            "object_id": prohibited_id,
            "expected_digest": prohibited_digest,
            "read_back_digest": prohibited_digest,
            "expected_size_bytes": len(prohibited_content),
            "read_back_size_bytes": len(prohibited_content),
            "result": "match",
        }
    )
    artifact_root["artifact_count"] = len(artifacts)
    artifact_root["required_artifact_ids"] = [artifact["artifact_id"] for artifact in artifacts]
    artifact_root["total_size_bytes"] = sum(
        cast(int, artifact["size_bytes"]) for artifact in artifacts
    )
    root_digest = _digest(_canonical_bytes(artifacts))
    artifact_root["root_digest"] = root_digest
    root_proof = cast(JsonObject, copy_verification["artifact_root"])
    root_proof.update(
        {
            "expected_digest": root_digest,
            "read_back_digest": root_digest,
            "expected_size_bytes": artifact_root["total_size_bytes"],
            "read_back_size_bytes": artifact_root["total_size_bytes"],
        }
    )
    _refresh_manifest_digest(manifest)
    (checkpoint_root / "manifest.json").write_bytes(_canonical_bytes(manifest))


def test_restore_rejects_manifested_bytes_named_by_the_deletion_catalog(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager, run, _, recovery_root = _manager_fixture(tmp_path, "prohibited-content", monkeypatch)
    manifest = manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    _replace_deletion_catalog_and_add_prohibited_artifact(
        recovery_root,
        manifest,
        b"content whose digest was governed out of retained evidence",
    )
    completion_count = len(manager.completed)

    with pytest.raises(RecoveryError):
        _restore_checkpoint(
            manager,
            recovery_root,
            tmp_path / "prohibited-content" / "replacement" / "artifacts",
            _matching_graph_observer(manager),
            monkeypatch,
        )

    assert len(manager.completed) == completion_count


def test_restore_expectations_remain_bound_to_the_archived_snapshot_not_later_live_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager, run, _, recovery_root = _manager_fixture(
        tmp_path, "archive-snapshot-binding", monkeypatch
    )
    manifest = manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    assert manager.primary_measurement_calls
    assert manager.archive_measurement_calls
    assert manager.restored_measurement_calls
    archived = manager.archive_snapshot_measurement
    assert archived is not None
    manager.primary_snapshot_measurement = replace(
        archived,
        outbox_high_water_mark=archived.outbox_high_water_mark + 50,
        fact_evidence_digest=_digest(b"later-live-fact-evidence"),
        graph_semantic_digest=_digest(b"later-live-graph"),
    )
    live_measurement_count = len(manager.primary_measurement_calls)

    restored = _restore_checkpoint(
        manager,
        recovery_root,
        tmp_path / "archive-snapshot-binding" / "replacement" / "artifacts",
        _matching_graph_observer(manager),
        monkeypatch,
    )

    assert restored["checkpoint_id"] == manifest["checkpoint_id"]
    assert len(manager.primary_measurement_calls) == live_measurement_count


def test_restore_completion_occurs_only_after_destination_event_zero_graph_equality(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager, run, _, recovery_root = _manager_fixture(tmp_path, "completion-order", monkeypatch)
    manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    completion_count = len(manager.completed)
    expected = manager.archive_snapshot_measurement
    assert expected is not None

    def observe_graph(start_event_id: int, through_event_id: int) -> GraphRecoveryMeasurement:
        assert len(manager.completed) == completion_count
        manager.lifecycle.append("graph-equality-observed")
        return GraphRecoveryMeasurement(
            start_event_id=start_event_id,
            through_event_id=through_event_id,
            semantic_digest=expected.graph_semantic_digest,
        )

    _restore_checkpoint(
        manager,
        recovery_root,
        tmp_path / "completion-order" / "replacement" / "artifacts",
        observe_graph,
        monkeypatch,
    )

    assert manager.lifecycle[-3:] == [
        "archive-restored",
        "graph-equality-observed",
        "completed",
    ]
    assert len(manager.completed) == completion_count + 1


def test_verification_cleanup_failure_does_not_mask_the_primary_snapshot_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager, run, _, recovery_root = _manager_fixture(tmp_path, "cleanup-precedence", monkeypatch)
    measured = manager.restored_snapshot_measurement
    assert measured is not None
    manager.restored_snapshot_measurement = replace(measured, outbox_high_water_mark=18)
    manager.verification_cleanup_error = OSError("injected cleanup failure")

    with pytest.raises(RecoveryError) as captured:
        manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    subject = _error_subject(captured.value)
    assert "outbox" in subject, subject
    assert any(event.startswith("cleanup:") for event in manager.lifecycle)
    assert not manager.completed
    assert not _published_manifests(recovery_root)


def test_restore_probes_a_replacement_primary_not_the_lost_historical_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checkpoint_manager, run, historical_primary, recovery_root = _manager_fixture(
        tmp_path,
        "replacement-primary",
        monkeypatch,
    )
    manifest = checkpoint_manager.create_checkpoint(
        cast(str, run["run_id"]),
        cast(str, run["config_hash"]),
    )
    manifest_path = (
        recovery_root / "checkpoints" / cast(str, manifest["checkpoint_id"]) / "manifest.json"
    )
    manifest_bytes = manifest_path.read_bytes()
    manager = _PreflightOverrideHarness(historical_primary, recovery_root, run)
    replacement_mount = tmp_path / "replacement-primary-disk"
    destination = replacement_mount / "restored-artifacts"
    replacement_mount.mkdir()
    probed: list[Path] = []

    def probe(path: Path) -> _ObservedMedium:
        resolved = path.resolve()
        probed.append(resolved)
        if resolved == historical_primary.resolve():
            raise AssertionError("a lost historical primary cannot be host-probed during restore")
        if resolved == recovery_root.resolve() or resolved.is_relative_to(recovery_root.resolve()):
            return _ObservedMedium("observed-encrypted-recovery-disk", True)
        if resolved == replacement_mount.resolve() or resolved.is_relative_to(
            replacement_mount.resolve()
        ):
            return _ObservedMedium("replacement-physical-store", False)
        raise AssertionError(f"unexpected recovery host probe: {resolved}")

    monkeypatch.setattr(_recovery_module(), "_probe_medium", probe)

    try:
        restored = manager.restore_latest(
            "postgresql://replacement.invalid/nodetrust",
            destination,
            _matching_graph_observer(manager),
        )
    except RecoveryError as error:
        pytest.fail(
            "restore required the failed historical primary instead of probing the replacement: "
            f"{error.code}"
        )

    assert restored["checkpoint_id"] == manifest["checkpoint_id"]
    assert manager.preflight_override_calls == 0
    assert historical_primary.resolve() not in probed
    assert recovery_root.resolve() in probed
    assert any(
        path == replacement_mount.resolve() or path.is_relative_to(replacement_mount.resolve())
        for path in probed
    )
    assert manager.archive_measurement_calls
    assert manager.restored_measurement_calls == ["postgresql://replacement.invalid/nodetrust"]
    assert manager.completed == [
        (cast(str, manifest["checkpoint_id"]), "postgresql://replacement.invalid/nodetrust")
    ]
    assert manifest_path.read_bytes() == manifest_bytes


@pytest.mark.parametrize(
    ("fault_point", "completion_marker"),
    (
        ("during_archive_creation", Path("content/.archive-complete")),
        ("during_second_medium_copy", Path("content/artifacts/.copy-complete")),
    ),
)
def test_named_phase_fault_interrupts_before_that_output_is_complete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault_point: str,
    completion_marker: Path,
) -> None:
    observations: list[tuple[bool, bool]] = []
    recovery_root = tmp_path / fault_point / "encrypted-recovery-medium"

    def interrupt(stage: str) -> None:
        if stage != fault_point:
            return
        staging_roots = tuple((recovery_root / ".staging").glob("*/content"))
        assert len(staging_roots) == 1
        content_root = staging_roots[0]
        observations.append(
            (content_root.is_dir(), (content_root.parent / completion_marker).exists())
        )
        raise _InjectedFault(stage)

    manager, run, _, actual_recovery_root = _manager_fixture(
        tmp_path,
        fault_point,
        monkeypatch,
        fault_injector=interrupt,
    )
    assert actual_recovery_root == recovery_root

    with pytest.raises(RecoveryError) as captured:
        manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert captured.value.code == "CHECKPOINT_INTERRUPTED"
    assert observations == [(True, False)], (
        f"{fault_point} must fire inside its phase, before the phase produces complete output"
    )
    assert not _published_manifests(recovery_root)
    assert not manager.completed


def test_public_recovery_api_rejects_caller_attested_medium_or_encryption_claims(
    tmp_path: Path,
) -> None:
    forbidden = {
        "encryption_verified",
        "medium_attestation",
        "medium_probe",
        "physical_store_id",
        "primary_store_id",
        "recovery_store_id",
    }
    operations: Mapping[str, Callable[..., object]] = {
        "constructor": cast(Callable[..., object], RecoveryManager),
        "create_checkpoint": cast(Callable[..., object], RecoveryManager.create_checkpoint),
        "restore_latest": cast(Callable[..., object], RecoveryManager.restore_latest),
    }
    for operation, callable_ in operations.items():
        parameters = inspect.signature(callable_).parameters
        assert not forbidden.intersection(parameters), operation
        assert all(
            parameter.kind is not inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
        ), operation

    with pytest.raises(TypeError):
        cast(Callable[..., object], RecoveryManager)(
            "postgresql://unused.invalid/nodetrust",
            tmp_path / "primary",
            tmp_path / "recovery",
            medium_attestation={
                "physical_store_id": "caller-claimed",
                "encryption_verified": True,
            },
        )

    manager = RecoveryManager(
        "postgresql://unused.invalid/nodetrust",
        tmp_path / "primary",
        tmp_path / "recovery",
    )
    with pytest.raises(TypeError):
        cast(Callable[..., object], manager.restore_latest)(
            "postgresql://unused.invalid/restored",
            tmp_path / "destination",
            lambda _start, _through: True,
            destination_physical_store_id="caller-claimed",
            encryption_verified=True,
        )
