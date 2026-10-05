"""OPS-006 contract: cloud publication gates RecoveryManager completion offline."""

from __future__ import annotations

import copy
import hashlib
import sys
from dataclasses import dataclass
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
_NAMESPACE = UUID("9f72a5b4-2da5-5f2e-a2ac-40d677bd0b82")


@dataclass(frozen=True)
class _ObservedMedium:
    physical_store_id: str
    encrypted: bool
    available_bytes: int = 1_073_741_824


def _id(label: str) -> str:
    return str(uuid5(_NAMESPACE, label))


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _run(label: str, content: bytes) -> JsonObject:
    return {
        "schema_version": "1.0.0",
        "run_id": _id(f"{label}:run"),
        "config_hash": _digest(f"{label}:config".encode()),
        "state": {
            "state": "checkpointing",
            "checkpoint_id": _id(f"{label}:checkpoint"),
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
                "artifact_id": _id(f"{label}:document"),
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


class _CheckpointHarness(RecoveryManager):
    """Public-manager harness with deterministic local recovery capabilities."""

    def __init__(
        self,
        artifact_root: Path,
        recovery_root: Path,
        run: JsonObject,
        *,
        recovery_publisher: Any | None = None,
        events: list[str] | None = None,
    ) -> None:
        if recovery_publisher is None:
            super().__init__(
                "postgresql://unused.invalid/nodetrust",
                artifact_root,
                recovery_root,
            )
        else:
            super().__init__(
                "postgresql://unused.invalid/nodetrust",
                artifact_root,
                recovery_root,
                recovery_publisher=recovery_publisher,
            )
        self.run = copy.deepcopy(run)
        self.events = events if events is not None else []
        measurement = SnapshotMeasurement(
            outbox_high_water_mark=17,
            fact_evidence_digest=_digest(b"fact-evidence"),
            graph_semantic_digest=_digest(b"graph"),
            postgresql_version="17.6",
            database_schema_version="1.0.0",
            migration_digest=_digest(b"migration"),
            config_hash=cast(str, run["config_hash"]),
        )
        self.snapshot = measurement

    def _load_run(self, run_id: str) -> JsonObject:
        assert run_id == self.run["run_id"]
        return copy.deepcopy(self.run)

    def _create_archive(self, destination: Path) -> int:
        destination.write_bytes(b"postgres-custom-format")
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
        return "2026-09-10T00:00:00Z"

    def _measure_primary_snapshot(self, database_url: str) -> SnapshotMeasurement:
        del database_url
        return self.snapshot

    def _measure_archive_snapshot(self, archive: Path) -> SnapshotMeasurement:
        assert archive.is_file()
        return self.snapshot

    def _measure_archive_graph(self, archive: Path) -> GraphRecoveryMeasurement:
        assert archive.is_file()
        return GraphRecoveryMeasurement(
            start_event_id=0,
            through_event_id=17,
            semantic_digest=self.snapshot.graph_semantic_digest,
        )

    def _restore_archive(self, archive: Path, destination_database_url: str) -> None:
        del archive, destination_database_url

    def _measure_restored_snapshot(self, database_url: str) -> SnapshotMeasurement:
        del database_url
        return self.snapshot

    def _cleanup_restore_verification(self, database_url: str) -> None:
        del database_url

    def _complete_run(self, manifest: JsonObject, *, database_url: str | None = None) -> None:
        del manifest, database_url
        self.events.append("completed")


class _FakeCloudPublisher:
    """Injected publisher: this test double has no Google SDK or network capability."""

    def __init__(self, events: list[str], *, failures_remaining: int = 0) -> None:
        self.events = events
        self.failures_remaining = failures_remaining
        self.calls: list[tuple[Path, str]] = []

    def publish(self, checkpoint_root: Path, *, checkpoint_id: str) -> None:
        self.events.append("cloud-published")
        self.calls.append((checkpoint_root, checkpoint_id))
        assert (checkpoint_root / "manifest.json").is_file(), (
            "the local CTR-026 manifest must be final before it is eligible for cloud publication"
        )
        if self.failures_remaining:
            self.failures_remaining -= 1
            raise OSError("injected cloud publication failure")


def _fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    publisher: object | None,
    events: list[str] | None = None,
) -> tuple[_CheckpointHarness, JsonObject, Path]:
    label = "gcs-checkpoint-gate"
    artifact_root = tmp_path / "primary-artifacts"
    recovery_root = tmp_path / "encrypted-recovery-medium"
    content = b"retained evidence"
    run = _run(label, content)
    _write_artifact(artifact_root, content)
    recovery_root.mkdir()
    manager = _CheckpointHarness(
        artifact_root,
        recovery_root,
        run,
        recovery_publisher=publisher,
        events=events,
    )

    primary = artifact_root.resolve()
    recovery = recovery_root.resolve()

    def probe(path: Path) -> _ObservedMedium:
        resolved = path.resolve()
        if resolved == primary or resolved.is_relative_to(primary):
            return _ObservedMedium("primary", False)
        if resolved == recovery or resolved.is_relative_to(recovery):
            return _ObservedMedium("encrypted-recovery", True)
        raise AssertionError(f"unexpected host probe: {resolved}")

    recovery_module = sys.modules[RecoveryManager.__module__]
    monkeypatch.setattr(recovery_module, "_probe_medium", probe)
    return manager, run, recovery_root


def test_configured_cloud_publisher_receives_final_local_checkpoint_before_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    publisher = _FakeCloudPublisher(events)
    manager, run, recovery_root = _fixture(
        tmp_path, monkeypatch, publisher=publisher, events=events
    )

    manifest = manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    checkpoint_id = cast(str, manifest["checkpoint_id"])
    assert publisher.calls == [
        (recovery_root / "checkpoints" / checkpoint_id, checkpoint_id)
    ]
    assert manager.events == ["cloud-published", "completed"]


def test_failed_cloud_publication_blocks_completion_and_retry_republishes_same_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    publisher = _FakeCloudPublisher(events, failures_remaining=1)
    manager, run, recovery_root = _fixture(
        tmp_path, monkeypatch, publisher=publisher, events=events
    )

    with pytest.raises(RecoveryError):
        manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    checkpoint_id = cast(str, cast(JsonObject, run["state"])["checkpoint_id"])
    expected_root = recovery_root / "checkpoints" / checkpoint_id
    assert publisher.calls == [(expected_root, checkpoint_id)]
    assert manager.events == ["cloud-published"]

    manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert publisher.calls == [(expected_root, checkpoint_id), (expected_root, checkpoint_id)]
    assert manager.events == ["cloud-published", "cloud-published", "completed"]


def test_no_configured_cloud_publisher_preserves_local_checkpoint_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, run, _ = _fixture(tmp_path, monkeypatch, publisher=None)

    manager.create_checkpoint(cast(str, run["run_id"]), cast(str, run["config_hash"]))

    assert manager.events == ["completed"]
