"""OPS-007 T021: the restore truth chain holds with GCS as the sole recovery medium.

`test_ops_006_recovery_truth.py` proves database/artifact/deletion-control/event-zero-graph
verification for the local encrypted-medium path. `RecoveryManager`'s truth checks
(`_verify_published_manifest` and the database/artifact/deletion-catalog/graph verification that
follows it) are medium-agnostic by construction: they operate on whatever `checkpoint_root`
names, whether that is a persistent local `recovery_root` or the ephemeral directory
`restore_latest`'s `gcs_recovery_store.restore(...)` branch just materialized GCS content into.
This file proves that medium-agnosticism holds for real — offline, using the same
`_VersionedObjectStore` GCS double `test_ops_007_gcs_publisher_versioned_restore.py` already
established, never a live Google Cloud call.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import ModuleType
from typing import Any, cast
from uuid import UUID, uuid5

import pytest
from nodetrust_storage import (
    GcsBucketMetadata,
    GcsRecoveryPublisher,
    GraphRecoveryMeasurement,
    RecoveryError,
    RecoveryManager,
    SnapshotMeasurement,
)

JsonObject = dict[str, Any]
_FIXTURE_NAMESPACE = UUID("2f6e1a3c-7c3d-5e9a-9c2b-6a6f1d1a9b21")


def _stable_id(label: str) -> str:
    return str(uuid5(_FIXTURE_NAMESPACE, label))


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")


@dataclass
class _VersionedObjectStore:
    """An in-memory GCS object/version double; it cannot access credentials or a network."""

    metadata: GcsBucketMetadata = field(
        default_factory=lambda: GcsBucketMetadata(
            name="nodetrust-recovery-test-eu",
            location="EU",
            public_access_prevention=True,
            uniform_bucket_level_access=True,
            versioning_enabled=True,
        )
    )
    versions: dict[str, dict[int, bytes]] = field(default_factory=dict)
    _next_generation: int = 1

    def bucket_metadata(self) -> GcsBucketMetadata:
        return self.metadata

    def create_if_absent(self, object_name: str, content: bytes) -> int:
        if object_name in self.versions:
            raise FileExistsError(object_name)
        generation = self._next_generation
        self._next_generation += 1
        self.versions[object_name] = {generation: content}
        return generation

    def read_bytes(self, object_name: str, *, generation: int | None = None) -> bytes:
        object_versions = self.versions[object_name]
        if generation is None:
            generation = max(object_versions)
        return object_versions[generation]

    def add_unexpected_generation(self, object_name: str, content: bytes) -> int:
        generation = self._next_generation
        self._next_generation += 1
        self.versions.setdefault(object_name, {})[generation] = content
        return generation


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


@dataclass(frozen=True, slots=True)
class _ObservedMedium:
    physical_store_id: str
    encrypted: bool
    available_bytes: int = 1_073_741_824


class _GcsRecoveryHarness(RecoveryManager):
    """Same deterministic hooks as `test_ops_006_recovery_truth.py`'s `_RecoveryHarness`,
    configured GCS-primary (no `recovery_root` at all) instead of local-medium.
    """

    def __init__(
        self, artifact_root: Path, run: JsonObject, *, object_store: _VersionedObjectStore
    ) -> None:
        super().__init__(
            "postgresql://unused.invalid/nodetrust",
            artifact_root,
            None,
            gcs_recovery_store=GcsRecoveryPublisher(object_store),
            gcs_target={
                "project_id": "test-project",
                "bucket_name": object_store.metadata.name,
            },
        )
        self.run = copy.deepcopy(run)
        self.completed: list[tuple[str, str | None]] = []
        self.restored_archives: list[tuple[Path, str]] = []
        self.lifecycle: list[str] = []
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
        self.archive_graph_measurement: GraphRecoveryMeasurement | None = (
            GraphRecoveryMeasurement(
                start_event_id=0, through_event_id=17, semantic_digest=measurement.graph_semantic_digest
            )
        )

    def _load_run(self, run_id: str) -> JsonObject:
        assert run_id == self.run["run_id"]
        return copy.deepcopy(self.run)

    def _create_archive(self, destination: Path) -> int:
        destination.write_bytes(b"mechanically-restorable-postgresql-archive")
        (destination.parent / ".archive-complete").write_text("complete", encoding="utf-8")
        return 17

    def _copy_artifacts(
        self, run: JsonObject, destination: Path, checkpoint_id: str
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
        return self.primary_snapshot_measurement

    def _measure_archive_snapshot(self, archive: Path) -> SnapshotMeasurement | None:
        return self.archive_snapshot_measurement

    def _measure_restored_snapshot(self, database_url: str) -> SnapshotMeasurement | None:
        return self.restored_snapshot_measurement

    def _measure_archive_graph(self, archive: Path) -> GraphRecoveryMeasurement | None:
        assert archive.is_file()
        return self.archive_graph_measurement

    def _cleanup_restore_verification(self, database_url: str) -> None:
        self.lifecycle.append(f"cleanup:{database_url}")


def _recovery_module() -> ModuleType:
    module = sys.modules.get(RecoveryManager.__module__)
    assert isinstance(module, ModuleType)
    return module


def _manager_fixture(
    tmp_path: Path, label: str, monkeypatch: pytest.MonkeyPatch
) -> tuple[_GcsRecoveryHarness, JsonObject, _VersionedObjectStore]:
    artifact_root = tmp_path / label / "primary-artifacts"
    content = f"retained evidence for {label}".encode()
    run = _run_fixture(label, content)
    _write_primary_artifact(artifact_root, content)
    object_store = _VersionedObjectStore()
    manager = _GcsRecoveryHarness(artifact_root, run, object_store=object_store)

    primary_resolved = artifact_root.resolve()

    def probe(path: Path) -> _ObservedMedium:
        resolved = path.resolve()
        if resolved == primary_resolved or resolved.is_relative_to(primary_resolved):
            return _ObservedMedium("observed-primary-disk", False)
        raise AssertionError(f"unexpected checkpoint host probe: {resolved}")

    monkeypatch.setattr(_recovery_module(), "_probe_medium", probe)
    return manager, run, object_store


def _restore_gcs_checkpoint(
    manager: _GcsRecoveryHarness,
    destination_root: Path,
    graph_observer: Callable[[int, int], object],
    monkeypatch: pytest.MonkeyPatch,
) -> JsonObject:
    replacement_mount = destination_root.parent
    replacement_mount.mkdir(parents=True, exist_ok=True)
    replacement_resolved = replacement_mount.resolve()

    def probe(path: Path) -> _ObservedMedium:
        resolved = path.resolve()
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


def _matching_graph_observer(manager: _GcsRecoveryHarness) -> Callable[[int, int], object]:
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


def _closure_manifest_name(checkpoint_id: str) -> str:
    """GCS's own object-listing closure manifest — distinct from the domain
    `RecoveryManager` manifest, which is itself one of the listed content objects
    (`checkpoints/{id}/content/manifest.json`, since it sits at `checkpoint_root`'s own top
    level, which `checkpoint_root/content/artifacts/...` and `checkpoint_root/content/
    database.dump` sit one level below — hence "content/content/artifacts/...").
    """

    return f"checkpoints/{checkpoint_id}/manifest.json"


def _push_tampered_content_object(
    store: _VersionedObjectStore,
    checkpoint_id: str,
    *,
    content_relative_path: str,
    content: bytes,
) -> None:
    """Publish one new generation of a content object, and record it in a new generation of
    GCS's own closure manifest — real GCS is append-only/create-only, so a tampered checkpoint
    always looks like a *new* generation of both, never an edited one.
    """

    object_name = f"checkpoints/{checkpoint_id}/content/{content_relative_path}"
    store.add_unexpected_generation(object_name, content)

    closure_name = _closure_manifest_name(checkpoint_id)
    closure = cast(JsonObject, json.loads(store.read_bytes(closure_name)))
    contents = cast(list[JsonObject], closure["contents"])
    entry = next((item for item in contents if item["object_name"] == object_name), None)
    new_entry = {
        "object_name": object_name,
        "generation": max(store.versions[object_name]),
        "sha256": _digest(content),
        "size_bytes": len(content),
    }
    if entry is None:
        contents.append(new_entry)
    else:
        entry.update(new_entry)
    store.add_unexpected_generation(closure_name, _canonical_bytes(closure))


def test_gcs_primary_checkpoint_and_restore_verify_database_artifact_deletion_and_graph_truth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, run, _store = _manager_fixture(tmp_path, "gcs-truth-chain", monkeypatch)
    manifest = manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    assert manifest["publication"]["method"] == "conditional_create"

    restored = _restore_gcs_checkpoint(
        manager,
        tmp_path / "gcs-truth-chain" / "replacement" / "artifacts",
        _matching_graph_observer(manager),
        monkeypatch,
    )

    verification = cast(JsonObject, restored["restore_verification"])
    assert verification["archive_restore_verified"] is True
    assert verification["artifact_restore_verified"] is True
    assert verification["deletion_catalog_verified"] is True
    assert verification["outbox_position_verified"] is True
    assert verification["fact_evidence_digests_verified"] is True
    assert cast(JsonObject, verification["graph_rebuild"])["semantic_equality_verified"] is True
    assert manager.lifecycle[-3:] == ["archive-restored", "graph-equality-observed", "completed"]
    # One completion from `create_checkpoint` itself, one from the successful restore.
    assert len(manager.completed) == 2


def test_gcs_primary_restore_rejects_a_database_snapshot_that_differs_from_the_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, run, _store = _manager_fixture(tmp_path, "gcs-db-mismatch", monkeypatch)
    manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    completion_count = len(manager.completed)
    measured = manager.restored_snapshot_measurement
    assert measured is not None
    manager.restored_snapshot_measurement = replace(measured, outbox_high_water_mark=18)

    with pytest.raises(RecoveryError) as captured:
        _restore_gcs_checkpoint(
            manager,
            tmp_path / "gcs-db-mismatch" / "replacement" / "artifacts",
            _matching_graph_observer(manager),
            monkeypatch,
        )

    assert "outbox" in _error_subject(captured.value)
    assert len(manager.completed) == completion_count


def test_gcs_primary_restore_rejects_manifested_bytes_named_by_the_deletion_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, run, store = _manager_fixture(tmp_path, "gcs-deletion-catalog", monkeypatch)
    manifest = manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    checkpoint_id = cast(str, manifest["checkpoint_id"])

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
    prohibited_content = b"content whose digest was governed out of retained evidence"
    prohibited_digest = _digest(prohibited_content)
    catalog_bytes = _canonical_bytes(
        {"prohibited_digests": [prohibited_digest], "schema_version": "1.0.0"}
    )
    catalog_digest = _digest(catalog_bytes)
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

    prohibited_id = _stable_id("gcs-manifested-prohibited:artifact")
    prohibited_artifact: JsonObject = {
        "artifact_id": prohibited_id,
        "artifact_type": "document",
        "digest_algorithm": "sha256",
        "digest": prohibited_digest,
        "size_bytes": len(prohibited_content),
        "sequence": len(artifacts),
    }
    artifacts.append(prohibited_artifact)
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
    artifact_root["total_size_bytes"] = sum(cast(int, artifact["size_bytes"]) for artifact in artifacts)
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
    projection = copy.deepcopy(manifest)
    projected_publication = cast(JsonObject, projection["publication"])
    projected_publication["manifest_digest"] = "0" * 64
    publication = cast(JsonObject, manifest["publication"])
    publication["manifest_digest"] = _digest(_canonical_bytes(projection))

    # checkpoint_root's own layout has `manifest.json` at its top level and `content/artifacts/
    # objects/...` one level below, so GCS content-object names are `content/manifest.json` and
    # `content/content/artifacts/objects/...` respectively (see `_closure_manifest_name`).
    completion_count = len(manager.completed)
    _push_tampered_content_object(
        store,
        checkpoint_id,
        content_relative_path=f"content/artifacts/objects/{catalog_digest[:2]}/{catalog_digest}",
        content=catalog_bytes,
    )
    _push_tampered_content_object(
        store,
        checkpoint_id,
        content_relative_path=(
            f"content/artifacts/objects/{prohibited_digest[:2]}/{prohibited_digest}"
        ),
        content=prohibited_content,
    )
    _push_tampered_content_object(
        store,
        checkpoint_id,
        content_relative_path="manifest.json",
        content=_canonical_bytes(manifest),
    )

    with pytest.raises(RecoveryError):
        _restore_gcs_checkpoint(
            manager,
            tmp_path / "gcs-deletion-catalog" / "replacement" / "artifacts",
            _matching_graph_observer(manager),
            monkeypatch,
        )

    assert len(manager.completed) == completion_count


def test_gcs_primary_restore_rejects_graph_semantics_that_differ_from_the_archive_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, run, _store = _manager_fixture(tmp_path, "gcs-graph-mismatch", monkeypatch)
    manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    completion_count = len(manager.completed)

    def mismatched_observer(start_event_id: int, through_event_id: int) -> GraphRecoveryMeasurement:
        return GraphRecoveryMeasurement(
            start_event_id=start_event_id,
            through_event_id=through_event_id,
            semantic_digest="0" * 64,
        )

    with pytest.raises(RecoveryError):
        _restore_gcs_checkpoint(
            manager,
            tmp_path / "gcs-graph-mismatch" / "replacement" / "artifacts",
            mismatched_observer,
            monkeypatch,
        )

    assert len(manager.completed) == completion_count


def test_gcs_primary_checkpoint_never_leaves_a_persistent_local_recovery_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, run, _store = _manager_fixture(tmp_path, "gcs-no-persistent-root", monkeypatch)

    manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert manager._recovery_root is None  # noqa: SLF001 -- proving the ephemeral workspace was discarded
