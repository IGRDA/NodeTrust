"""Offline OPS-007 contract tests for RecoveryManager's GCS-primary path."""

from __future__ import annotations

import copy
import hashlib
import shutil
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid5

import pytest
from nodetrust_storage import (
    GraphRecoveryMeasurement,
    RecoveryError,
    RecoveryManager,
    SnapshotMeasurement,
)

JsonObject = dict[str, Any]
_NAMESPACE = UUID("51df2e47-53fd-5bd4-8831-e0a1b2bfb42e")


def _id(label: str) -> str:
    return str(uuid5(_NAMESPACE, label))


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _run(content: bytes) -> JsonObject:
    return {
        "schema_version": "1.0.0",
        "run_id": _id("run"),
        "config_hash": _digest(b"config"),
        "state": {
            "state": "checkpointing",
            "checkpoint_id": _id("checkpoint"),
            "verification_state": "pending",
        },
        "execution": {"mode": "synthetic"},
        "source_snapshot": {
            "snapshot_id": "ops-007-snapshot",
            "digest_algorithm": "sha256",
            "digest": _digest(b"snapshot"),
        },
        "artifacts": [
            {
                "artifact_id": _id("document"),
                "artifact_type": "document",
                "digest_algorithm": "sha256",
                "digest": _digest(content),
                "size_bytes": len(content),
            }
        ],
    }


def _write_artifact(root: Path, content: bytes) -> None:
    digest = _digest(content)
    target = root / "objects" / digest[:2] / digest
    target.parent.mkdir(parents=True)
    target.write_bytes(content)


class _FakeGcsPrimaryRecoveryStore:
    """An injected GCS-store double with no SDK, credential, or network capability."""

    def __init__(
        self,
        root: Path,
        *,
        fail_publish: bool = False,
        omit_closed_manifest: bool = False,
        corrupt_restore: bool = False,
    ) -> None:
        self._root = root
        self._fail_publish = fail_publish
        self._omit_closed_manifest = omit_closed_manifest
        self._corrupt_restore = corrupt_restore
        self.publish_calls: list[tuple[Path, str]] = []
        self.restore_calls: list[tuple[str, Path]] = []

    def publish(self, checkpoint_root: Path, *, checkpoint_id: str) -> object:
        self.publish_calls.append((checkpoint_root, checkpoint_id))
        if self._fail_publish:
            raise OSError("injected GCS target unavailable")
        manifest = checkpoint_root / "manifest.json"
        if self._omit_closed_manifest or not manifest.is_file():
            raise ValueError("closed GCS manifest is unavailable")
        remote = self._root / checkpoint_id
        shutil.copytree(checkpoint_root, remote)
        return {"checkpoint_id": checkpoint_id, "manifest_object_name": f"{checkpoint_id}/manifest"}

    def restore(self, checkpoint_id: str, destination_root: Path) -> Path:
        self.restore_calls.append((checkpoint_id, destination_root))
        source = self._root / checkpoint_id
        if not (source / "manifest.json").is_file():
            raise ValueError("closed GCS manifest is unavailable")
        shutil.copytree(source, destination_root)
        if self._corrupt_restore:
            (destination_root / "content" / "database.dump").write_bytes(b"corrupt")
        return destination_root


class _GcsPrimaryHarness(RecoveryManager):
    """Deterministic database/graph seams around the public manager operations."""

    def __init__(self, artifact_root: Path, run: JsonObject, store: _FakeGcsPrimaryRecoveryStore) -> None:
        super().__init__(
            "postgresql://unused.invalid/nodetrust",
            artifact_root,
            recovery_root=None,
            gcs_recovery_store=store,
        )
        self.run = copy.deepcopy(run)
        self.completed: list[str] = []
        self.measurement = SnapshotMeasurement(
            outbox_high_water_mark=17,
            fact_evidence_digest=_digest(b"facts"),
            graph_semantic_digest=_digest(b"graph"),
            postgresql_version="17.6",
            database_schema_version="1.0.0",
            migration_digest=_digest(b"migration"),
            config_hash=cast(str, run["config_hash"]),
        )

    def _load_run(self, run_id: str) -> JsonObject:
        assert run_id == self.run["run_id"]
        return copy.deepcopy(self.run)

    def _create_archive(self, destination: Path) -> int:
        destination.write_bytes(b"postgres-custom-format")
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
        return "2026-09-10T00:00:00Z"

    def _measure_primary_snapshot(self, database_url: str) -> SnapshotMeasurement:
        del database_url
        return self.measurement

    def _measure_archive_snapshot(self, archive: Path) -> SnapshotMeasurement:
        assert archive.is_file()
        return self.measurement

    def _measure_archive_graph(self, archive: Path) -> GraphRecoveryMeasurement:
        assert archive.is_file()
        return GraphRecoveryMeasurement(0, 17, self.measurement.graph_semantic_digest)

    def _measure_restored_snapshot(self, database_url: str) -> SnapshotMeasurement:
        del database_url
        return self.measurement

    def _restore_archive(self, archive: Path, destination_database_url: str) -> None:
        assert archive.is_file()
        del destination_database_url

    def _cleanup_restore_verification(self, database_url: str) -> None:
        del database_url

    def _complete_run(self, manifest: JsonObject, *, database_url: str | None = None) -> None:
        del database_url
        self.completed.append(cast(str, manifest["checkpoint_id"]))


def _manager(
    tmp_path: Path,
    *,
    fail_publish: bool = False,
    omit_closed_manifest: bool = False,
    corrupt_restore: bool = False,
) -> tuple[_GcsPrimaryHarness, JsonObject, _FakeGcsPrimaryRecoveryStore]:
    content = b"retained evidence"
    artifact_root = tmp_path / "artifacts"
    _write_artifact(artifact_root, content)
    run = _run(content)
    store = _FakeGcsPrimaryRecoveryStore(
        tmp_path / "fake-gcs",
        fail_publish=fail_publish,
        omit_closed_manifest=omit_closed_manifest,
        corrupt_restore=corrupt_restore,
    )
    return _GcsPrimaryHarness(artifact_root, run, store), run, store


def test_gcs_primary_checkpoint_and_restore_need_no_local_recovery_root(tmp_path: Path) -> None:
    manager, run, store = _manager(tmp_path)

    manifest = manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    checkpoint_id = cast(str, manifest["checkpoint_id"])
    assert len(store.publish_calls) == 1
    published_root, published_id = store.publish_calls[0]
    assert published_id == checkpoint_id
    assert (published_root / "manifest.json").is_file()
    assert manager.completed == [checkpoint_id]

    destination = tmp_path / "restored-artifacts"
    restored = manager.restore_latest(
        "postgresql://replacement.invalid/nodetrust",
        destination,
        lambda start, through: GraphRecoveryMeasurement(
            start, through, manager.measurement.graph_semantic_digest
        ),
    )
    assert cast(str, restored["checkpoint_id"]) == checkpoint_id
    assert store.restore_calls and store.restore_calls[0][0] == checkpoint_id
    assert destination.is_dir()


@pytest.mark.parametrize(
    ("fail_publish", "omit_closed_manifest"),
    [(True, False), (False, True)],
    ids=("gcs-target-failure", "closed-manifest-missing"),
)
def test_gcs_primary_publish_failure_or_missing_closed_manifest_blocks_completion(
    tmp_path: Path, fail_publish: bool, omit_closed_manifest: bool
) -> None:
    manager, run, store = _manager(
        tmp_path,
        fail_publish=fail_publish,
        omit_closed_manifest=omit_closed_manifest,
    )

    with pytest.raises(RecoveryError):
        manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert len(store.publish_calls) == 1
    assert manager.completed == []


def test_gcs_restored_materialization_is_verified_before_restore_completes(tmp_path: Path) -> None:
    manager, run, store = _manager(tmp_path, corrupt_restore=True)
    manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))
    completed_before_restore = list(manager.completed)

    with pytest.raises(RecoveryError):
        manager.restore_latest(
            "postgresql://replacement.invalid/nodetrust",
            tmp_path / "restored-artifacts",
            lambda start, through: GraphRecoveryMeasurement(
                start, through, manager.measurement.graph_semantic_digest
            ),
        )

    assert store.restore_calls
    assert manager.completed == completed_before_restore
