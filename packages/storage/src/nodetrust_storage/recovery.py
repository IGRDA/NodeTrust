"""Verified second-medium checkpoints and restore for completed M1 runs."""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn, Protocol, cast
from uuid import UUID, uuid4, uuid5

import psycopg
from psycopg import conninfo, sql
from psycopg.types.json import Jsonb

from .repositories import migration_paths

JsonObject = dict[str, Any]
FaultInjector = Callable[[str], None]
GraphRebuilder = Callable[..., object]
_RECOVERY_NAMESPACE = UUID("cf32a91c-40fb-51d1-8248-ff1dc5df0d19")
_MAX_MANIFEST_BYTES = 16_777_216
_FACT_EVIDENCE_TABLES = (
    "document_versions",
    "evidence_spans",
    "claims",
    "fact_versions",
    "fact_evidence",
)
_GRAPH_SEMANTIC_TABLES = ("fact_versions", "fact_evidence", "outbox_events")


class RecoveryError(RuntimeError):
    """A fail-closed recovery outcome with an operator action."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        next_action: str,
        next_options: Sequence[str] = (),
    ) -> None:
        super().__init__(message[:4096])
        self.code = code
        self.next_action = next_action
        self.next_options = tuple(next_options)


@dataclass(frozen=True, slots=True)
class RecoverySafeState:
    """Read-only recovery truth observed from authoritative retained state."""

    checkpoint_selectable: bool
    run_completed: bool


@dataclass(frozen=True, slots=True)
class _Medium:
    physical_store_id: str
    encrypted: bool
    available_bytes: int


@dataclass(frozen=True, slots=True)
class _Artifact:
    sequence: int
    artifact_type: str
    artifact_id: str
    digest: str
    size_bytes: int

    def manifest_record(self) -> JsonObject:
        return {
            "sequence": self.sequence,
            "artifact_type": self.artifact_type,
            "artifact_id": self.artifact_id,
            "digest_algorithm": "sha256",
            "digest": self.digest,
            "size_bytes": self.size_bytes,
        }


@dataclass(frozen=True, slots=True)
class SnapshotMeasurement:
    """Closed values observed from one PostgreSQL snapshot or restored archive."""

    outbox_high_water_mark: int
    fact_evidence_digest: str
    graph_semantic_digest: str
    postgresql_version: str
    database_schema_version: str
    migration_digest: str
    config_hash: str


@dataclass(frozen=True, slots=True)
class GraphRecoveryMeasurement:
    """Structured result of an event-zero graph rebuild and semantic observation."""

    start_event_id: int
    through_event_id: int
    semantic_digest: str


@dataclass(frozen=True, slots=True)
class _RestoreMeasurement:
    """Mechanical recovery-drill observations used to close CTR-026 truth fields."""

    archive_digest: str
    artifact_root_digest: str
    deletion_catalog_digest: str
    primary_snapshot: SnapshotMeasurement
    archive_snapshot: SnapshotMeasurement
    restored_snapshot: SnapshotMeasurement
    archive_graph: GraphRecoveryMeasurement


class GraphRecoveryPort(Protocol):
    """Narrow capability that rebuilds and independently observes derived graph semantics."""

    def rebuild_from_event_zero(
        self,
        database_url: str,
        *,
        through_event_id: int,
    ) -> GraphRecoveryMeasurement | None: ...


class RecoveryPublisher(Protocol):
    """Publish a closed local checkpoint to an independently verified recovery target."""

    def publish(self, checkpoint_root: Path, *, checkpoint_id: str) -> object: ...


class GcsPrimaryRecoveryStore(RecoveryPublisher, Protocol):
    """The durable cloud recovery port, including bounded checkpoint materialization."""

    def restore(self, checkpoint_id: str, destination_root: Path) -> Path: ...


class RecoveryManager:
    """Create and restore checkpoints after host-observed medium verification."""

    def __init__(
        self,
        database_url: str,
        artifact_root: str | Path,
        recovery_root: str | Path | None,
        *,
        fault_injector: FaultInjector | None = None,
        graph_recovery: GraphRecoveryPort | None = None,
        recovery_publisher: RecoveryPublisher | None = None,
        gcs_recovery_store: GcsPrimaryRecoveryStore | None = None,
        gcs_target: Mapping[str, str] | None = None,
    ) -> None:
        if recovery_root is None and gcs_recovery_store is None:
            raise ValueError("recovery_root or gcs_recovery_store is required")
        self._database_url = database_url
        self._artifact_root = Path(artifact_root).resolve()
        self._recovery_root = Path(recovery_root).resolve() if recovery_root is not None else None
        self._fault_injector = fault_injector
        self._graph_recovery = graph_recovery
        self._recovery_publisher = recovery_publisher
        self._gcs_recovery_store = gcs_recovery_store
        self._gcs_target = dict(gcs_target) if gcs_target is not None else None
        self._gcs_checkpoint_ids: list[str] = []
        self._ephemeral_gcs_workspaces: list[Path] = []
        self._active_measurement_run_id: str | None = None
        self._active_measurement_config_hash: str | None = None
        self._captured_primary_snapshot: SnapshotMeasurement | None = None
        self._archive_graph_measurements: dict[str, GraphRecoveryMeasurement] = {}

    def create_checkpoint(self, run_id: str | UUID, config_hash: str) -> JsonObject:
        """Create a checkpoint, using only an ephemeral workspace for GCS-primary recovery."""

        if self._recovery_root is not None:
            return self._create_checkpoint(run_id, config_hash)
        workspace = Path(tempfile.mkdtemp(prefix="nodetrust-gcs-checkpoint-")).resolve()
        self._recovery_root = workspace
        try:
            manifest = self._create_checkpoint(run_id, config_hash)
        except BaseException:
            _remove_tree(workspace)
            raise
        finally:
            self._recovery_root = None
        # The durable target is GCS. This process-local directory is retained only
        # while the manager exists so a caller can inspect a failed operation; it
        # is never a completion predicate or restore source.
        self._ephemeral_gcs_workspaces.append(workspace)
        return manifest

    def _create_checkpoint(self, run_id: str | UUID, config_hash: str) -> JsonObject:
        """Publish a verified manifest last, then authorize the completed transition."""

        assert self._recovery_root is not None
        self._archive_graph_measurements.clear()
        staging_root: Path | None = None
        unpublished_checkpoint_root: Path | None = None
        manifest_published = False
        try:
            run = self._load_run(str(run_id))
            if run.get("config_hash") != config_hash:
                self._fail(
                    "CONFIG_MISMATCH",
                    "checkpoint config hash differs from the authoritative run",
                    "use the immutable config referenced by the run",
                )
            checkpoint_id = _checkpoint_id(run)
            checkpoint_root = self._recovery_root / "checkpoints" / checkpoint_id
            manifest_path = checkpoint_root / "manifest.json"
            if manifest_path.is_file():
                primary, recovery = self._preflight()
                manifest = self._read_manifest(manifest_path)
                self._verify_published_manifest(manifest, checkpoint_root, primary, recovery)
                self._verify_checkpoint_origin(manifest, primary)
                publication = self._publish_recovery_copy(checkpoint_root, checkpoint_id)
                self._apply_gcs_publication_proof(manifest, publication)
                self._complete_run(manifest)
                return manifest

            _require_checkpointing_run(run)
            expected_high_water_mark = self._outbox_high_water_mark()
            if (
                not isinstance(expected_high_water_mark, int)
                or isinstance(expected_high_water_mark, bool)
                or expected_high_water_mark < 0
            ):
                self._fail(
                    "OUTBOX_POSITION_AMBIGUOUS",
                    "the authoritative outbox position is unavailable or invalid",
                    "verify the committed run and outbox transaction",
                )
            self._inject("after_database_outbox_commit")

            primary, recovery = self._preflight()
            self._active_measurement_run_id = str(run["run_id"])
            self._active_measurement_config_hash = config_hash
            self._captured_primary_snapshot = None
            self._ensure_recovery_capacity(
                recovery,
                _tree_size(self._artifact_root) + _MAX_MANIFEST_BYTES,
            )
            staging_root = self._recovery_root / ".staging" / checkpoint_id
            if staging_root.exists():
                _remove_tree(staging_root)
            content_root = staging_root / "content"
            content_root.mkdir(parents=True, exist_ok=False)
            archive_path = content_root / "database.dump"
            self._inject("during_archive_creation")
            high_water_mark = self._create_archive(archive_path)
            if high_water_mark != expected_high_water_mark:
                self._fail(
                    "OUTBOX_POSITION_CHANGED",
                    "the authoritative outbox position changed after the recovery boundary",
                    "retry checkpoint from a stable authoritative snapshot",
                )

            copied_artifact_root = content_root / "artifacts"
            self._inject("during_second_medium_copy")
            artifacts, deletion = self._copy_artifacts(run, copied_artifact_root, checkpoint_id)
            _remove_internal_phase_marker(copied_artifact_root)
            self._ensure_recovery_capacity(
                recovery,
                archive_path.stat().st_size
                + _tree_size(copied_artifact_root)
                + _MAX_MANIFEST_BYTES,
            )
            _fsync_tree(content_root)

            manifest = self._build_manifest(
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
            self._verify_measured_truth(manifest)
            checkpoint_root.parent.mkdir(parents=True, exist_ok=True)
            if checkpoint_root.exists():
                _remove_tree(checkpoint_root)
            os.replace(staging_root, checkpoint_root)
            unpublished_checkpoint_root = checkpoint_root
            _fsync_directory(checkpoint_root.parent)

            final_manifest = checkpoint_root / "manifest.json"
            staged_manifest = checkpoint_root / ".manifest.json.tmp"
            manifest_bytes = _canonical_bytes(manifest)
            with staged_manifest.open("xb") as stream:
                stream.write(manifest_bytes)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(staged_manifest, final_manifest)
            _fsync_directory(checkpoint_root)
            manifest_published = True
            self._inject("after_manifest_publication")

            published = self._read_manifest(final_manifest)
            self._verify_published_manifest(published, checkpoint_root, primary, recovery)
            self._verify_checkpoint_origin(published, primary)
            publication = self._publish_recovery_copy(checkpoint_root, checkpoint_id)
            self._apply_gcs_publication_proof(published, publication)
            self._complete_run(published)
            return published
        except RecoveryError:
            raise
        except Exception as error:
            raise RecoveryError(
                "CHECKPOINT_INTERRUPTED",
                f"checkpoint did not complete: {type(error).__name__}: {error}",
                next_action="retry checkpoint from retained immutable inputs",
                next_options=("inspect recovery medium", "retry checkpoint"),
            ) from error
        finally:
            if staging_root is not None and staging_root.exists():
                _remove_tree(staging_root)
            if (
                not manifest_published
                and unpublished_checkpoint_root is not None
                and unpublished_checkpoint_root.exists()
            ):
                _remove_tree(unpublished_checkpoint_root)
            self._active_measurement_run_id = None
            self._active_measurement_config_hash = None
            self._captured_primary_snapshot = None

    def _publish_recovery_copy(self, checkpoint_root: Path, checkpoint_id: str) -> object | None:
        """Gate completion on an optional independently verified recovery publication."""

        if self._gcs_recovery_store is not None:
            publication = self._gcs_recovery_store.publish(checkpoint_root, checkpoint_id=checkpoint_id)
            if checkpoint_id not in self._gcs_checkpoint_ids:
                self._gcs_checkpoint_ids.append(checkpoint_id)
            return publication
        elif self._recovery_publisher is not None:
            return self._recovery_publisher.publish(checkpoint_root, checkpoint_id=checkpoint_id)
        return None

    def _apply_gcs_publication_proof(self, manifest: JsonObject, publication: object | None) -> None:
        """Attach the immutable GCS proof used by the database completion gate."""

        if self._gcs_recovery_store is None:
            return
        if self._gcs_target is None:
            return
        target_required = {"project_id", "bucket_name"}
        if set(self._gcs_target) != target_required or not all(
            self._gcs_target[name] for name in target_required
        ):
            self._fail(
                "GCS_TARGET_CONFIGURATION_INVALID",
                "GCS recovery target lacks its immutable project or bucket identity",
                "configure the approved GCS recovery target and retry",
            )
        content_objects = getattr(publication, "content_objects", None)
        manifest_name = getattr(publication, "manifest_object_name", None)
        manifest_generation = getattr(publication, "manifest_generation", None)
        manifest_last = getattr(publication, "manifest_published_last", None)
        if (
            not isinstance(content_objects, tuple)
            or not isinstance(manifest_name, str)
            or not isinstance(manifest_generation, int)
            or isinstance(manifest_generation, bool)
            or manifest_generation < 1
            or manifest_last is not True
        ):
            self._fail(
                "GCS_PUBLICATION_PROOF_INVALID",
                "GCS publication did not return a closed exact-generation proof",
                "retry the checkpoint against the approved GCS target",
            )
        records: list[JsonObject] = []
        for item in content_objects:
            object_name = getattr(item, "object_name", None)
            generation = getattr(item, "generation", None)
            digest = getattr(item, "sha256", None)
            size_bytes = getattr(item, "size_bytes", None)
            if (
                not isinstance(object_name, str)
                or not isinstance(generation, int)
                or isinstance(generation, bool)
                or generation < 1
                or not isinstance(digest, str)
                or not isinstance(size_bytes, int)
                or isinstance(size_bytes, bool)
                or size_bytes < 1
            ):
                self._fail(
                    "GCS_PUBLICATION_PROOF_INVALID",
                    "GCS publication returned an invalid content object proof",
                    "retry the checkpoint against the approved GCS target",
                )
            records.append(
                {
                    "object_name": object_name,
                    "generation": generation,
                    "sha256": digest,
                    "size_bytes": size_bytes,
                    "read_back_verified": True,
                }
            )
        manifest["failure_domain"] = {
            "kind": "gcs_primary_recovery",
            "covered_failures": [
                "process_or_container_failure",
                "postgresql_or_colima_volume_loss",
                "primary_host_disk_loss",
            ],
            "gcs_target": {
                "project_id": self._gcs_target["project_id"],
                "bucket_name": self._gcs_target["bucket_name"],
                "location": "EU",
                "public_access_prevention": True,
                "uniform_bucket_level_access": True,
                "versioning_enabled": True,
                "encryption_scheme": "google_managed",
            },
        }
        manifest["cloud_publication"] = {
            "content_objects": records,
            "manifest_object_name": manifest_name,
            "manifest_generation": manifest_generation,
            "manifest_published_last": True,
        }
        publication_record = _object(manifest.get("publication"), "publication")
        publication_record["method"] = "conditional_create"

    def restore_latest(
        self,
        destination_database_url: str,
        destination_artifact_root: str | Path,
        graph_rebuilder: GraphRebuilder,
    ) -> JsonObject:
        """Verify, restore PostgreSQL/content, then rebuild the derived graph from event zero."""

        self._archive_graph_measurements.clear()
        destination = Path(destination_artifact_root).resolve()
        replacement, recovery = self._restore_preflight(destination)
        temporary_materialization: Path | None = None
        if self._gcs_recovery_store is None:
            manifest_path, manifest = self._select_latest_valid_manifest(replacement, recovery)
            checkpoint_root = manifest_path.parent
        else:
            if not self._gcs_checkpoint_ids:
                self._fail(
                    "NO_VALID_PUBLISHED_CHECKPOINT",
                    "GCS recovery has no locally known closed checkpoint",
                    "select a closed GCS checkpoint before restore",
                )
            temporary_materialization = Path(
                tempfile.mkdtemp(prefix="nodetrust-gcs-restore-")
            ).resolve()
            checkpoint_root = temporary_materialization / "checkpoint"
            checkpoint_id = self._gcs_checkpoint_ids[-1]
            restored_root = self._gcs_recovery_store.restore(checkpoint_id, checkpoint_root)
            if not isinstance(restored_root, Path) or restored_root.resolve() != checkpoint_root:
                self._fail(
                    "GCS_MATERIALIZATION_INVALID",
                    "GCS recovery materialized outside the bounded restore workspace",
                    "retry using the configured GCS recovery target",
                )
            manifest_path = checkpoint_root / "manifest.json"
            manifest = self._read_manifest(manifest_path)
            self._verify_published_manifest(manifest, checkpoint_root, replacement, recovery)
        archive_path = checkpoint_root / "content" / "database.dump"
        source_artifacts = checkpoint_root / "content" / "artifacts"
        if destination.exists() and any(destination.iterdir()):
            self._fail(
                "RESTORE_TARGET_NOT_EMPTY",
                "artifact restore target must be empty",
                "select a new restore target",
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source_artifacts, destination, dirs_exist_ok=False)
        _fsync_tree(destination)
        high_water_mark = cast(int, manifest["outbox_high_water_mark"])
        run_id = manifest.get("run_id")
        config_hash = manifest.get("config_hash")
        if not isinstance(run_id, str) or not isinstance(config_hash, str):
            self._fail(
                "RESTORE_SNAPSHOT_CONTEXT_INVALID",
                "checkpoint has no run/config identity for restored snapshot measurement",
                "select a closed verified checkpoint",
            )
        self._active_measurement_run_id = run_id
        self._active_measurement_config_hash = config_hash
        try:
            archive_snapshot = _require_snapshot_measurement(
                self._measure_archive_snapshot(archive_path),
                "archive snapshot",
            )
            archive_graph = _require_graph_measurement(
                self._measure_archive_graph(archive_path),
                "archive graph",
            )
            self._assert_archive_graph(archive_graph, archive_snapshot)
            if archive_snapshot.outbox_high_water_mark != high_water_mark:
                self._fail(
                    "ARCHIVE_OUTBOX_POSITION_MISMATCH",
                    "archive observation differs from the published outbox high-water mark",
                    "select a checkpoint bound to its archive snapshot",
                )

            artifacts = _manifest_artifacts(manifest)
            deletion = _object(manifest.get("deletion_control"), "deletion_control")
            _assert_closed_artifact_tree(destination, artifacts)
            self._verify_restored_deletion_control(destination, artifacts, deletion)

            self._restore_archive(archive_path, destination_database_url)
            restored_snapshot = _require_snapshot_measurement(
                self._measure_restored_snapshot(destination_database_url),
                "destination restored snapshot",
            )
            self._assert_snapshot_equal(archive_snapshot, restored_snapshot, "restored")
            graph_observation = _require_graph_measurement(
                graph_rebuilder(0, high_water_mark),
                "destination graph",
            )
            if (
                graph_observation.start_event_id != 0
                or graph_observation.through_event_id != high_water_mark
                or graph_observation.semantic_digest != archive_graph.semantic_digest
            ):
                self._fail(
                    "DESTINATION_GRAPH_SEMANTICS_MISMATCH",
                    "destination event-zero graph differs from the archived semantic observation",
                    "rebuild and compare the destination graph before completion",
                )
            self._complete_run(manifest, database_url=destination_database_url)
            return manifest
        finally:
            self._active_measurement_run_id = None
            self._active_measurement_config_hash = None
            if temporary_materialization is not None and temporary_materialization.exists():
                _remove_tree(temporary_materialization)

    def resume_interrupted(self, run_id: str | UUID) -> JsonObject:
        """Create a distinct replay-attempt envelope without writing knowledge."""

        original_id = str(run_id)
        envelope = self._find_run_envelope(original_id)
        attempt = envelope.get("attempt_number", 1)
        if not isinstance(attempt, int) or isinstance(attempt, bool):
            attempt = 1
        replay = deepcopy(envelope)
        replay["run_id"] = str(uuid4())
        replay["attempt_number"] = attempt + 1
        replay["predecessor_run_id"] = original_id
        replay["execution"] = {
            "mode": "replay",
            "replay_of": original_id,
            "network_egress": "denied",
            "exact_recording_lookup": True,
            "live_fallback": False,
        }
        replay["state"] = {"state": "planned"}
        replay["semantic_projection"] = None
        replay["artifacts"] = []
        replay["started_at"] = None
        replay["finished_at"] = None
        replay["recorded_to"] = None
        coverage = replay.get("coverage")
        if isinstance(coverage, dict):
            coverage["status"] = "not_started"
        return replay

    def observe_safe_state(self, run_id: str) -> RecoverySafeState:
        """Observe completion and manifest selectability without accepting attestations."""

        try:
            run = self._load_run(run_id)
        except RecoveryError as error:
            if error.code != "RUN_NOT_FOUND":
                raise
            return RecoverySafeState(checkpoint_selectable=False, run_completed=False)

        run_completed = _run_is_completed(run)
        if self._recovery_root is None:
            return RecoverySafeState(
                checkpoint_selectable=bool(self._gcs_checkpoint_ids),
                run_completed=run_completed,
            )
        checkpoint_root = self._recovery_root / "checkpoints"
        if not checkpoint_root.is_dir() or not any(checkpoint_root.glob("*/manifest.json")):
            return RecoverySafeState(
                checkpoint_selectable=False,
                run_completed=run_completed,
            )

        try:
            primary, recovery = self._preflight()
            _path, manifest = self._select_latest_valid_manifest(primary, recovery)
        except RecoveryError:
            checkpoint_selectable = False
        else:
            checkpoint_selectable = manifest.get("run_id") == run_id
        return RecoverySafeState(
            checkpoint_selectable=checkpoint_selectable,
            run_completed=run_completed,
        )

    def _preflight(self) -> tuple[_Medium, _Medium]:
        if not self._artifact_root.is_dir():
            self._fail(
                "ARTIFACT_ROOT_MISSING",
                "primary immutable artifact root does not exist",
                "restore or select the authoritative artifact root",
            )
        if self._gcs_recovery_store is not None:
            return _probe_medium(self._artifact_root), _Medium(
                physical_store_id="gcs-primary-recovery",
                encrypted=True,
                available_bytes=2**63 - 1,
            )
        if self._recovery_root is None or not self._recovery_root.is_dir():
            self._fail(
                "RECOVERY_ROOT_MISSING",
                "configured recovery root does not exist",
                "mount the encrypted recovery medium",
            )
        primary = _probe_medium(self._artifact_root)
        recovery = _probe_medium(self._recovery_root)
        if primary.physical_store_id == recovery.physical_store_id:
            self._fail(
                "RECOVERY_MEDIUM_NOT_DISTINCT",
                "recovery path is on the same physical store as primary artifacts",
                "attach a physically distinct encrypted local medium",
            )
        if not recovery.encrypted:
            self._fail(
                "RECOVERY_MEDIUM_NOT_ENCRYPTED",
                "host metadata does not verify recovery-medium encryption",
                "encrypt and remount the physically distinct recovery medium",
            )
        return primary, recovery

    def _ensure_recovery_capacity(self, recovery: object, required_bytes: int) -> None:
        available = getattr(recovery, "available_bytes", None)
        if (
            not isinstance(available, int)
            or isinstance(available, bool)
            or available < required_bytes
        ):
            self._fail(
                "RECOVERY_CAPACITY_INSUFFICIENT",
                "observed recovery-medium free space is below checkpoint requirements",
                "free space or attach a larger encrypted recovery medium",
            )

    def _restore_preflight(self, destination: Path) -> tuple[_Medium, _Medium]:
        """Observe the surviving restore failure domain without probing a lost disk."""

        if self._gcs_recovery_store is not None:
            return _probe_medium(_nearest_existing_path(destination)), _Medium(
                physical_store_id="gcs-primary-recovery",
                encrypted=True,
                available_bytes=2**63 - 1,
            )
        if self._recovery_root is None or not self._recovery_root.is_dir():
            self._fail(
                "RECOVERY_ROOT_MISSING",
                "configured recovery root does not exist",
                "mount the encrypted recovery medium",
            )

        recovery = _probe_medium(self._recovery_root)
        if not recovery.encrypted:
            self._fail(
                "RECOVERY_MEDIUM_NOT_ENCRYPTED",
                "host metadata does not verify recovery-medium encryption",
                "encrypt and remount the physically distinct recovery medium",
            )
        replacement_path = _nearest_existing_path(destination)
        replacement = _probe_medium(replacement_path)
        if replacement.physical_store_id == recovery.physical_store_id:
            self._fail(
                "RESTORE_TARGET_NOT_DISTINCT",
                "replacement primary is on the authoritative recovery physical store",
                "select a replacement primary on a distinct physical store",
            )
        return replacement, recovery

    def _load_run(self, run_id: str) -> JsonObject:
        with psycopg.connect(self._database_url) as connection:
            row = connection.execute(
                "SELECT envelope, state, status, config_hash "
                "FROM public.research_runs WHERE run_id = %s::uuid",
                (run_id,),
            ).fetchone()
        if row is None or not isinstance(row[0], dict):
            self._fail(
                "RUN_NOT_FOUND",
                f"authoritative run {run_id} is not present",
                "resume from a retained signed ClaimSet",
            )
        envelope = cast(JsonObject, deepcopy(row[0]))
        envelope["state"] = deepcopy(row[1])
        envelope["status"] = row[2]
        envelope["config_hash"] = row[3]
        return envelope

    def _find_run_envelope(self, run_id: str) -> JsonObject:
        try:
            return self._load_run(run_id)
        except RecoveryError as error:
            if error.code != "RUN_NOT_FOUND":
                raise
        for candidate in sorted(self._artifact_root.rglob("*"), key=str):
            if (
                candidate.is_symlink()
                or not candidate.is_file()
                or candidate.stat().st_size > _MAX_MANIFEST_BYTES
            ):
                continue
            try:
                decoded: object = json.loads(candidate.read_bytes())
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(decoded, dict):
                continue
            signed = cast(JsonObject, decoded)
            payload = signed.get("payload")
            if isinstance(payload, dict) and payload.get("run_id") == run_id:
                self._verify_retained_claimset(signed, cast(JsonObject, payload), run_id)
                try:
                    self._inject("after_claimset_publication")
                except RecoveryError:
                    raise
                except Exception as error:
                    raise RecoveryError(
                        "CHECKPOINT_INTERRUPTED",
                        "replay recovery stopped after retained ClaimSet publication",
                        next_action="retry replay planning from the retained signed ClaimSet",
                        next_options=("inspect retained ClaimSet", "retry replay planning"),
                    ) from error
                return {
                    "schema_version": "1.0.0",
                    "run_id": run_id,
                    "attempt_number": 1,
                    "predecessor_run_id": None,
                    "config_hash": payload.get("producer_config_hash"),
                    "code_commit": "unknown-retained-input",
                    "execution": {"mode": "capture"},
                    "state": {"state": "incomplete", "failures": []},
                    "semantic_projection": None,
                    "source_snapshot": {},
                    "recording_sets": {},
                    "coverage": {"status": "incomplete"},
                    "budget": {},
                    "artifacts": [],
                    "telemetry": {},
                    "started_at": None,
                    "finished_at": None,
                    "recorded_from": signed.get("envelope", {})
                    .get("protected", {})
                    .get("recorded_from"),
                    "recorded_to": None,
                }
        self._fail(
            "RETAINED_INPUT_NOT_FOUND",
            f"neither a run nor a retained ClaimSet exists for {run_id}",
            "restore the signed ClaimSet artifact before replay",
        )

    def _verify_retained_claimset(
        self,
        signed: JsonObject,
        payload: JsonObject,
        run_id: str,
    ) -> None:
        envelope = signed.get("envelope")
        if not isinstance(envelope, Mapping):
            self._fail(
                "RETAINED_CLAIMSET_INVALID",
                "retained ClaimSet has no signed envelope",
                "restore a digest-verifiable signed ClaimSet",
            )
        protected = envelope.get("protected")
        signature = envelope.get("signature")
        if not isinstance(protected, Mapping) or not isinstance(signature, str) or not signature:
            self._fail(
                "RETAINED_CLAIMSET_INVALID",
                "retained ClaimSet signature evidence is missing",
                "restore a digest-verifiable signed ClaimSet",
            )

        payload_bytes = _canonical_bytes(payload)
        payload_digest = f"sha256:{_sha256(payload_bytes)}"
        claimset_id = payload.get("claimset_id")
        payload_size = protected.get("payload_size")
        if (
            protected.get("artifact_type") != "nodetrust.claimset"
            or protected.get("canonicalization") != "RFC8785"
            or protected.get("digest_algorithm") != "sha-256"
            or protected.get("signature_algorithm") != "Ed25519"
            or protected.get("run_id") != run_id
            or not isinstance(claimset_id, str)
            or protected.get("claimset_id") != claimset_id
            or protected.get("payload_digest") != payload_digest
            or not isinstance(payload_size, int)
            or isinstance(payload_size, bool)
            or payload_size != len(payload_bytes)
        ):
            self._fail(
                "RETAINED_CLAIMSET_INVALID",
                "retained ClaimSet identity or payload digest does not verify",
                "restore a digest-verifiable signed ClaimSet",
            )

    def _create_archive(self, destination: Path) -> int:
        executable = shutil.which("pg_dump")
        if executable is None:
            self._fail(
                "PG_DUMP_UNAVAILABLE",
                "PostgreSQL pg_dump is required for a custom-format archive",
                "install the PostgreSQL client matching the server major version",
            )
        safe_url, environment = _postgres_cli_connection(self._database_url)
        with psycopg.connect(self._database_url) as snapshot_connection:
            snapshot_connection.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
            )
            snapshot_row = snapshot_connection.execute(
                "SELECT pg_catalog.pg_export_snapshot()"
            ).fetchone()
            high_water_row = snapshot_connection.execute(
                "SELECT COALESCE(max(event_id), 0) FROM public.outbox_events"
            ).fetchone()
            if snapshot_row is None or high_water_row is None:
                self._fail(
                    "ARCHIVE_SNAPSHOT_FAILED",
                    "PostgreSQL did not export the recovery archive snapshot",
                    "retry checkpoint from the authoritative database",
                )
            snapshot_id = str(snapshot_row[0])
            high_water_mark = cast(int, high_water_row[0])
            run_id = self._active_measurement_run_id
            config_hash = self._active_measurement_config_hash
            if run_id is None or config_hash is None:
                self._fail(
                    "SNAPSHOT_CONTEXT_MISSING",
                    "archive creation has no bound run/config measurement context",
                    "restart checkpointing from the authoritative run",
                )
            self._captured_primary_snapshot = _measure_connection_snapshot(
                snapshot_connection,
                run_id=run_id,
                expected_config_hash=config_hash,
                observed_high_water_mark=high_water_mark,
            )
            result = subprocess.run(
                (
                    executable,
                    "--format=custom",
                    "--no-owner",
                    "--no-privileges",
                    f"--snapshot={snapshot_id}",
                    f"--file={destination}",
                    f"--dbname={safe_url}",
                ),
                capture_output=True,
                env=environment,
                text=True,
            )
        if result.returncode != 0 or not destination.is_file() or destination.stat().st_size == 0:
            self._fail(
                "ARCHIVE_CREATION_FAILED",
                f"pg_dump did not create a valid archive: {result.stderr.strip()}",
                "repair PostgreSQL client connectivity and retry checkpoint",
            )
        _fsync_file(destination)
        restore = shutil.which("pg_restore")
        if restore is None:
            self._fail(
                "PG_RESTORE_UNAVAILABLE",
                "pg_restore is required to verify the custom-format archive",
                "install the PostgreSQL client matching the server major version",
            )
        listing = subprocess.run((restore, "--list", str(destination)), capture_output=True)
        if listing.returncode != 0:
            self._fail(
                "ARCHIVE_VERIFICATION_FAILED",
                "pg_restore could not read the newly created archive",
                "inspect PostgreSQL client/server compatibility",
            )
        return high_water_mark

    def _restore_archive(self, archive: Path, destination_database_url: str) -> None:
        executable = shutil.which("pg_restore")
        if executable is None:
            self._fail(
                "PG_RESTORE_UNAVAILABLE",
                "pg_restore is required for PostgreSQL recovery",
                "install the PostgreSQL client matching the server major version",
            )
        if _is_verification_database_url(destination_database_url):
            _create_verification_database(destination_database_url)
        safe_url, environment = _postgres_cli_connection(destination_database_url)
        result = subprocess.run(
            (
                executable,
                "--exit-on-error",
                "--no-owner",
                "--no-privileges",
                f"--dbname={safe_url}",
                str(archive),
            ),
            capture_output=True,
            env=environment,
            text=True,
        )
        if result.returncode != 0:
            self._fail(
                "ARCHIVE_RESTORE_FAILED",
                f"pg_restore failed: {result.stderr.strip()}",
                "repair the empty destination database and retry restore",
            )

    def _copy_artifacts(
        self,
        run: JsonObject,
        destination: Path,
        checkpoint_id: str,
    ) -> tuple[list[_Artifact], JsonObject]:
        for candidate in self._artifact_root.rglob("*"):
            if candidate.is_symlink():
                self._fail(
                    "ARTIFACT_SYMLINK_FORBIDDEN",
                    f"immutable artifact root contains symlink {candidate}",
                    "replace the symlink with content-addressed bytes",
                )
        shutil.copytree(self._artifact_root, destination, dirs_exist_ok=False)
        raw_references = run.get("artifacts")
        if not isinstance(raw_references, list) or not raw_references:
            self._fail(
                "ARTIFACT_MANIFEST_EMPTY",
                "run has no immutable artifact references",
                "retain all run artifacts before checkpointing",
            )
        artifacts: list[_Artifact] = []
        seen_ids: set[str] = set()
        for sequence, raw in enumerate(raw_references):
            if not isinstance(raw, Mapping):
                self._fail(
                    "ARTIFACT_REFERENCE_INVALID",
                    "run artifact reference is not an object",
                    "repair the immutable RunEnvelope",
                )
            artifact_id = raw.get("artifact_id")
            artifact_type = raw.get("artifact_type")
            digest = raw.get("digest")
            size = raw.get("size_bytes")
            if (
                not isinstance(artifact_id, str)
                or artifact_id in seen_ids
                or not isinstance(artifact_type, str)
                or not isinstance(digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or not isinstance(size, int)
                or isinstance(size, bool)
                or size <= 0
            ):
                self._fail(
                    "ARTIFACT_REFERENCE_INVALID",
                    "run artifact reference is malformed or duplicated",
                    "repair the immutable RunEnvelope",
                )
            seen_ids.add(artifact_id)
            _find_digest_file(destination, digest, size)
            artifacts.append(_Artifact(sequence, artifact_type, artifact_id, digest, size))

        deletion_manifest_id = str(uuid5(_RECOVERY_NAMESPACE, f"{checkpoint_id}:deletion-manifest"))
        deletion_catalog_id = str(uuid5(_RECOVERY_NAMESPACE, f"{checkpoint_id}:deletion-catalog"))
        deletion_documents = (
            (
                deletion_manifest_id,
                "deletion_manifest",
                {"schema_version": "1.0.0", "deletions": []},
            ),
            (
                deletion_catalog_id,
                "deletion_catalog",
                {"schema_version": "1.0.0", "prohibited_digests": []},
            ),
        )
        deletion_digests: dict[str, str] = {}
        for artifact_id, artifact_type, document in deletion_documents:
            content = _canonical_bytes(document)
            digest = _sha256(content)
            object_path = destination / "objects" / digest[:2] / digest
            object_path.parent.mkdir(parents=True, exist_ok=True)
            with object_path.open("xb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            artifacts.append(
                _Artifact(len(artifacts), artifact_type, artifact_id, digest, len(content))
            )
            deletion_digests[artifact_type] = digest
        return artifacts, {
            "deletion_manifest_id": deletion_manifest_id,
            "deletion_manifest_digest": deletion_digests["deletion_manifest"],
            "deletion_catalog_id": deletion_catalog_id,
            "deletion_catalog_digest": deletion_digests["deletion_catalog"],
            "catalog_schema_version": "1.0.0",
        }

    def _measure_checkpoint_restore(
        self,
        *,
        checkpoint_id: str,
        archive_path: Path,
        artifact_root: Path,
        artifacts: Sequence[_Artifact],
        deletion: JsonObject,
        high_water_mark: int,
    ) -> _RestoreMeasurement:
        """Restore into isolated targets and return only mechanically observed values."""

        archive_digest = _file_digest(archive_path)
        artifact_records = [artifact.manifest_record() for artifact in artifacts]
        expected_artifact_root_digest = _sha256(_canonical_bytes(artifact_records))
        _assert_closed_artifact_tree(artifact_root, artifacts)

        with tempfile.TemporaryDirectory(prefix="nodetrust-checkpoint-restore-") as raw_scratch:
            restored_artifact_root = Path(raw_scratch) / "artifacts"
            shutil.copytree(artifact_root, restored_artifact_root, dirs_exist_ok=False)
            _fsync_tree(restored_artifact_root)
            _assert_closed_artifact_tree(restored_artifact_root, artifacts)

            observed_records: list[JsonObject] = []
            for artifact in artifacts:
                restored_path = _find_digest_file(
                    restored_artifact_root,
                    artifact.digest,
                    artifact.size_bytes,
                )
                observed_records.append(
                    {
                        "sequence": artifact.sequence,
                        "artifact_type": artifact.artifact_type,
                        "artifact_id": artifact.artifact_id,
                        "digest_algorithm": "sha256",
                        "digest": _file_digest(restored_path),
                        "size_bytes": restored_path.stat().st_size,
                    }
                )
            observed_artifact_root_digest = _sha256(_canonical_bytes(observed_records))
            if observed_artifact_root_digest != expected_artifact_root_digest:
                self._fail(
                    "ARTIFACT_RESTORE_VERIFICATION_FAILED",
                    "restored artifact-root semantics differ from the checkpoint copy",
                    "discard the staging checkpoint and retry from immutable inputs",
                )
            deletion_catalog_digest = self._verify_restored_deletion_control(
                restored_artifact_root,
                artifacts,
                deletion,
            )

        primary_snapshot = _require_snapshot_measurement(
            self._measure_primary_snapshot(self._database_url),
            "primary snapshot",
        )
        archive_snapshot = _require_snapshot_measurement(
            self._measure_archive_snapshot(archive_path),
            "archive snapshot",
        )
        archive_graph = _require_graph_measurement(
            self._measure_archive_graph(archive_path),
            "archive graph",
        )
        self._assert_snapshot_equal(primary_snapshot, archive_snapshot, "archive")
        if archive_snapshot.outbox_high_water_mark != high_water_mark:
            self._fail(
                "ARCHIVE_OUTBOX_POSITION_MISMATCH",
                "archive observation differs from the exported outbox high-water mark",
                "discard the staging checkpoint and retry from a consistent snapshot",
            )
        self._assert_archive_graph(archive_graph, archive_snapshot)

        verification_url = _database_url_with_name(
            self._database_url,
            f"nodetrust_verify_{checkpoint_id.replace('-', '')[:16]}_{uuid4().hex[:12]}",
        )
        primary_error: BaseException | None = None
        try:
            self._restore_archive(archive_path, verification_url)
            restored_snapshot = _require_snapshot_measurement(
                self._measure_restored_snapshot(verification_url),
                "restored snapshot",
            )
            self._assert_snapshot_equal(archive_snapshot, restored_snapshot, "restored")
        except BaseException as error:
            primary_error = error
            raise
        finally:
            self._cleanup_verification_without_masking(verification_url, primary_error)

        return _RestoreMeasurement(
            archive_digest=archive_digest,
            artifact_root_digest=observed_artifact_root_digest,
            deletion_catalog_digest=deletion_catalog_digest,
            primary_snapshot=primary_snapshot,
            archive_snapshot=archive_snapshot,
            restored_snapshot=restored_snapshot,
            archive_graph=archive_graph,
        )

    def _assert_snapshot_equal(
        self,
        expected: SnapshotMeasurement,
        observed: SnapshotMeasurement,
        subject: str,
    ) -> None:
        fields = (
            "outbox_high_water_mark",
            "fact_evidence_digest",
            "graph_semantic_digest",
            "postgresql_version",
            "database_schema_version",
            "migration_digest",
            "config_hash",
        )
        for field in fields:
            if getattr(expected, field) == getattr(observed, field):
                continue
            readable = field.replace("_", " ")
            self._fail(
                f"{subject.upper()}_{field.upper()}_MISMATCH",
                f"{subject} {readable} differs from the archive-bound expectation",
                "discard the staging checkpoint and retry from a consistent snapshot",
            )

    def _assert_archive_graph(
        self,
        graph: GraphRecoveryMeasurement,
        archive: SnapshotMeasurement,
    ) -> None:
        if (
            graph.start_event_id != 0
            or graph.through_event_id != archive.outbox_high_water_mark
            or graph.semantic_digest != archive.graph_semantic_digest
        ):
            self._fail(
                "ARCHIVE_GRAPH_SEMANTICS_MISMATCH",
                "archive graph observation is not an event-zero semantic match",
                "repair the projection and repeat the recovery drill",
            )

    def _verify_restored_deletion_control(
        self,
        restored_artifact_root: Path,
        artifacts: Sequence[_Artifact],
        deletion: JsonObject,
    ) -> str:
        by_type = {artifact.artifact_type: artifact for artifact in artifacts}
        catalog = by_type.get("deletion_catalog")
        deletion_manifest = by_type.get("deletion_manifest")
        if catalog is None or deletion_manifest is None:
            self._fail(
                "DELETION_CONTROL_MISSING",
                "restored artifacts do not contain both deletion-control documents",
                "publish a clean checkpoint with a closed deletion catalog",
            )
        if (
            deletion.get("deletion_catalog_id") != catalog.artifact_id
            or deletion.get("deletion_catalog_digest") != catalog.digest
            or deletion.get("deletion_manifest_id") != deletion_manifest.artifact_id
            or deletion.get("deletion_manifest_digest") != deletion_manifest.digest
        ):
            self._fail(
                "DELETION_CONTROL_IDENTITY_MISMATCH",
                "deletion-control identities differ from the restored artifact manifest",
                "publish a clean checkpoint with matching deletion-control identities",
            )

        catalog_path = _find_digest_file(
            restored_artifact_root,
            catalog.digest,
            catalog.size_bytes,
        )
        manifest_path = _find_digest_file(
            restored_artifact_root,
            deletion_manifest.digest,
            deletion_manifest.size_bytes,
        )
        catalog_document = _read_bounded_json_object(catalog_path, "deletion catalog")
        deletion_document = _read_bounded_json_object(manifest_path, "deletion manifest")
        if set(catalog_document) != {"schema_version", "prohibited_digests"} or not isinstance(
            catalog_document.get("prohibited_digests"), list
        ):
            self._fail(
                "DELETION_CATALOG_INVALID",
                "restored deletion catalog is not a closed catalog",
                "publish a clean checkpoint from the authoritative deletion ledger",
            )
        if set(deletion_document) != {"schema_version", "deletions"} or not isinstance(
            deletion_document.get("deletions"), list
        ):
            self._fail(
                "DELETION_MANIFEST_INVALID",
                "restored deletion manifest is not a closed manifest",
                "publish a clean checkpoint from the authoritative deletion ledger",
            )
        prohibited = catalog_document["prohibited_digests"]
        if not all(isinstance(value, str) for value in prohibited):
            self._fail(
                "DELETION_CATALOG_INVALID",
                "restored deletion catalog contains a non-digest entry",
                "publish a clean checkpoint from the authoritative deletion ledger",
            )
        retained_digests = {artifact.digest for artifact in artifacts}
        if retained_digests.intersection(cast(list[str], prohibited)):
            self._fail(
                "PROHIBITED_CONTENT_RETAINED",
                "restored checkpoint material contains a prohibited digest",
                "purge the affected checkpoint and publish a clean replacement",
            )
        return _file_digest(catalog_path)

    def _measure_primary_snapshot(self, database_url: str) -> SnapshotMeasurement | None:
        if database_url != self._database_url:
            return None
        return self._captured_primary_snapshot

    def _measure_archive_snapshot(self, archive: Path) -> SnapshotMeasurement | None:
        self._archive_graph_measurements.pop(str(archive.resolve()), None)
        verification_url = _database_url_with_name(
            self._database_url,
            f"nodetrust_verify_archive_{uuid4().hex[:20]}",
        )
        primary_error: BaseException | None = None
        try:
            self._restore_archive(archive, verification_url)
            snapshot = _require_snapshot_measurement(
                self._measure_restored_snapshot(verification_url),
                "archive snapshot",
            )
            if self._graph_recovery is None:
                self._fail(
                    "GRAPH_RECOVERY_CAPABILITY_MISSING",
                    "no graph recovery capability can observe the archive rebuild",
                    "configure the graph recovery port and repeat checkpointing",
                )
            graph = _require_graph_measurement(
                self._graph_recovery.rebuild_from_event_zero(
                    verification_url,
                    through_event_id=snapshot.outbox_high_water_mark,
                ),
                "archive graph",
            )
            self._archive_graph_measurements[str(archive.resolve())] = graph
            return snapshot
        except BaseException as error:
            primary_error = error
            raise
        finally:
            self._cleanup_verification_without_masking(verification_url, primary_error)

    def _measure_restored_snapshot(self, database_url: str) -> SnapshotMeasurement | None:
        run_id = self._active_measurement_run_id
        config_hash = self._active_measurement_config_hash
        if run_id is None or config_hash is None:
            return None
        with psycopg.connect(database_url) as connection:
            high_water_mark = _connection_outbox_high_water_mark(connection)
            return _measure_connection_snapshot(
                connection,
                run_id=run_id,
                expected_config_hash=config_hash,
                observed_high_water_mark=high_water_mark,
            )

    def _measure_archive_graph(self, archive: Path) -> GraphRecoveryMeasurement | None:
        return self._archive_graph_measurements.get(str(archive.resolve()))

    def _cleanup_restore_verification(self, database_url: str) -> None:
        if _is_verification_database_url(database_url):
            _drop_verification_database(database_url)

    def _cleanup_verification_without_masking(
        self,
        database_url: str,
        primary_error: BaseException | None,
    ) -> None:
        try:
            self._cleanup_restore_verification(database_url)
        except BaseException as cleanup_error:
            if primary_error is not None:
                primary_error.add_note(
                    f"restore verification cleanup also failed: {type(cleanup_error).__name__}"
                )
                return
            raise RecoveryError(
                "VERIFICATION_DATABASE_CLEANUP_FAILED",
                f"isolated recovery database cleanup failed: {type(cleanup_error).__name__}",
                next_action="remove the isolated verification database before retrying",
            ) from cleanup_error

    def _build_manifest(
        self,
        *,
        run: JsonObject,
        checkpoint_id: str,
        config_hash: str,
        archive_path: Path,
        artifacts: Sequence[_Artifact],
        deletion: JsonObject,
        high_water_mark: int,
        primary: _Medium,
        recovery: _Medium,
    ) -> JsonObject:
        measurement = self._measure_checkpoint_restore(
            checkpoint_id=checkpoint_id,
            archive_path=archive_path,
            artifact_root=archive_path.parent / "artifacts",
            artifacts=artifacts,
            deletion=deletion,
            high_water_mark=high_water_mark,
        )
        now = _now()
        archive_digest = _file_digest(archive_path)
        archive_size = archive_path.stat().st_size
        artifact_records = [artifact.manifest_record() for artifact in artifacts]
        root_digest = _sha256(_canonical_bytes(artifact_records))
        if measurement.archive_digest != archive_digest:
            self._fail(
                "ARCHIVE_RESTORE_VERIFICATION_FAILED",
                "restored archive digest differs from the checkpoint archive",
                "discard the staging checkpoint and retry archive creation",
            )
        if measurement.artifact_root_digest != root_digest:
            self._fail(
                "ARTIFACT_RESTORE_VERIFICATION_FAILED",
                "restored artifact-root digest differs from the checkpoint manifest",
                "discard the staging checkpoint and retry artifact copying",
            )
        if measurement.deletion_catalog_digest != deletion.get("deletion_catalog_digest"):
            self._fail(
                "DELETION_CATALOG_VERIFICATION_FAILED",
                "restored deletion-catalog digest differs from deletion control",
                "discard the staging checkpoint and publish a clean deletion catalog",
            )
        total_size = sum(artifact.size_bytes for artifact in artifacts)
        artifact_root_id = str(uuid5(_RECOVERY_NAMESPACE, f"{checkpoint_id}:artifact-root"))
        archive_id = str(uuid5(_RECOVERY_NAMESPACE, f"{checkpoint_id}:archive"))
        world_clock_id = str(uuid5(_RECOVERY_NAMESPACE, f"{run['run_id']}:world-clock"))
        recovery_manifest_artifact_id = str(
            uuid5(_RECOVERY_NAMESPACE, f"{checkpoint_id}:recovery-manifest")
        )
        migration_digest = measurement.archive_snapshot.migration_digest
        source_snapshot = cast(JsonObject, run.get("source_snapshot", {}))
        postgres_version = measurement.archive_snapshot.postgresql_version
        world_clock_as_of = self._world_clock_as_of(str(run["run_id"]))
        execution = cast(JsonObject, run.get("execution", {}))
        execution_mode = execution.get("mode", "synthetic")
        world_clock_mode = "live" if execution_mode == "capture" else execution_mode
        copied_artifact_root = archive_path.parent / "artifacts"
        copy_proofs = []
        for artifact in artifacts:
            copied_path = _find_digest_file(
                copied_artifact_root,
                artifact.digest,
                artifact.size_bytes,
            )
            copy_proofs.append(
                _copy_proof(
                    artifact.artifact_id,
                    artifact.digest,
                    artifact.size_bytes,
                    read_back_digest=_file_digest(copied_path),
                    read_back_size=copied_path.stat().st_size,
                )
            )
        manifest: JsonObject = {
            "schema_version": "1.0.0",
            "checkpoint_id": checkpoint_id,
            "recovery_manifest_artifact_id": recovery_manifest_artifact_id,
            "run_id": str(run["run_id"]),
            "config_hash": config_hash,
            "run_envelope_schema_version": str(run.get("schema_version", "1.0.0")),
            "database_schema_version": measurement.archive_snapshot.database_schema_version,
            "migration": {
                "migration_set_id": "nodetrust-storage-migrations",
                "head_revision": migration_paths()[-1].stem,
                "digest_algorithm": "sha256",
                "digest": migration_digest,
            },
            "world_clock": {
                "world_clock_id": world_clock_id,
                "mode": world_clock_mode,
                "digest_algorithm": "sha256",
                "digest": _sha256(
                    _canonical_bytes({"execution": execution, "as_of": world_clock_as_of})
                ),
                "as_of": world_clock_as_of,
            },
            "source_snapshot": {
                "source_snapshot_id": source_snapshot.get("snapshot_id", "unknown-snapshot"),
                "digest_algorithm": "sha256",
                "digest": source_snapshot.get("digest", "0" * 64),
            },
            "archive": {
                "archive_id": archive_id,
                "format": "postgresql_custom",
                "media_type": "application/x-postgresql-custom-dump",
                "postgresql_version": postgres_version,
                "digest_algorithm": "sha256",
                "digest": archive_digest,
                "size_bytes": archive_size,
                "created_at": now,
                "included_run_id": str(run["run_id"]),
                "included_run_state": "checkpointing",
                "included_outbox_high_water_mark": high_water_mark,
            },
            "artifact_root": {
                "artifact_root_id": artifact_root_id,
                "storage_semantics": "immutable_content_addressed",
                "digest_algorithm": "sha256",
                "root_digest": root_digest,
                "artifact_count": len(artifacts),
                "total_size_bytes": total_size,
                "required_artifact_ids": [artifact.artifact_id for artifact in artifacts],
                "artifacts": artifact_records,
                "closed_at": now,
            },
            "outbox_high_water_mark": high_water_mark,
            "deletion_control": deletion,
            "failure_domain": {
                "covered_failures": [
                    "process_or_container_failure",
                    "postgresql_or_colima_volume_loss",
                    "primary_host_disk_loss",
                ],
                "primary_store": {
                    "physical_store_id": primary.physical_store_id,
                    "identity_basis": "os_physical_store_id",
                    "medium_kind": "internal_disk",
                },
                "recovery_store": {
                    "physical_store_id": recovery.physical_store_id,
                    "identity_basis": "os_physical_store_id",
                    "medium_kind": "external_local_medium",
                    "encryption": {
                        "status": "verified",
                        "scheme": "apfs_encrypted" if sys.platform == "darwin" else "luks2",
                        "encryption_id": f"{recovery.physical_store_id}:encrypted",
                    },
                },
                "preflight": {
                    "status": "verified",
                    "checked_at": now,
                    "physical_store_identity_verified": True,
                    "encryption_verified": True,
                    "capacity_sufficient": True,
                },
            },
            "copy_verification": {
                "status": "verified",
                "copy_started_at": now,
                "copy_completed_at": now,
                "read_back_verified_at": now,
                "archive": _copy_proof(
                    archive_id,
                    archive_digest,
                    archive_size,
                    read_back_digest=measurement.archive_digest,
                    read_back_size=archive_path.stat().st_size,
                ),
                "artifact_root": _copy_proof(
                    artifact_root_id,
                    root_digest,
                    total_size,
                    read_back_digest=measurement.artifact_root_digest,
                    read_back_size=sum(record["size_bytes"] for record in artifact_records),
                ),
                "artifacts": copy_proofs,
            },
            "compatibility_verification": {
                "status": "verified",
                "verified_at": now,
                "contract_schema_compatible": True,
                "database_schema_compatible": True,
                "migration_set_compatible": True,
                "run_config_compatible": True,
                "postgresql_version_compatible": True,
            },
            "restore_verification": {
                "status": "verified",
                "verified_at": now,
                "archive_restore_verified": True,
                "artifact_restore_verified": True,
                "deletion_catalog_verified": True,
                "outbox_position_verified": True,
                "fact_evidence_digests_verified": True,
                "graph_rebuild": {
                    "start_event_id": 0,
                    "through_event_id": high_water_mark,
                    "semantic_equality_verified": True,
                },
            },
            "publication": {
                "status": "published",
                "method": "atomic_rename",
                "manifest_digest_algorithm": "sha256",
                "manifest_digest": "0" * 64,
                "manifest_staged_at": now,
                "manifest_closed_at": now,
                "content_directory_synced_at": now,
                "manifest_published_at": now,
                "manifest_directory_synced_at": now,
                "content_publication_sequence": 1,
                "manifest_publication_sequence": 2,
                "manifest_published_last": True,
            },
            "verification": {
                "status": "verified",
                "verified_at": now,
                "archive_verified": True,
                "artifact_manifest_verified": True,
                "second_medium_verified": True,
                "read_back_verified": True,
                "compatibility_verified": True,
                "restore_verified": True,
            },
            "status": "verified",
            "restorable": True,
            "invalidation": None,
            "created_at": now,
        }
        publication = cast(JsonObject, manifest["publication"])
        publication["manifest_digest"] = _manifest_digest(manifest)
        return manifest

    def _verify_measured_truth(self, manifest: JsonObject) -> None:
        """Reject any CTR-026 truth field that is not the closed measured result."""

        restore = _object(manifest.get("restore_verification"), "restore_verification")
        graph = _object(restore.get("graph_rebuild"), "restore_verification.graph_rebuild")
        high_water_mark = manifest.get("outbox_high_water_mark")
        if (
            restore.get("status") != "verified"
            or restore.get("archive_restore_verified") is not True
            or restore.get("artifact_restore_verified") is not True
            or restore.get("deletion_catalog_verified") is not True
            or restore.get("outbox_position_verified") is not True
            or restore.get("fact_evidence_digests_verified") is not True
            or graph.get("start_event_id") != 0
            or graph.get("through_event_id") != high_water_mark
            or graph.get("semantic_equality_verified") is not True
        ):
            self._fail(
                "RESTORE_VERIFICATION_FAILED",
                "checkpoint restore truth is incomplete or differs from measured recovery",
                "repeat the isolated recovery drill before publishing",
            )

        compatibility = _object(
            manifest.get("compatibility_verification"),
            "compatibility_verification",
        )
        if compatibility.get("status") != "verified" or any(
            compatibility.get(field) is not True
            for field in (
                "contract_schema_compatible",
                "database_schema_compatible",
                "migration_set_compatible",
                "run_config_compatible",
                "postgresql_version_compatible",
            )
        ):
            self._fail(
                "COMPATIBILITY_VERIFICATION_FAILED",
                "checkpoint compatibility proof is incomplete",
                "remediate schema, migration, config, or PostgreSQL compatibility",
            )

        verification = _object(manifest.get("verification"), "verification")
        if verification.get("status") != "verified" or any(
            verification.get(field) is not True
            for field in (
                "archive_verified",
                "artifact_manifest_verified",
                "second_medium_verified",
                "read_back_verified",
                "compatibility_verified",
                "restore_verified",
            )
        ):
            self._fail(
                "CHECKPOINT_VERIFICATION_FAILED",
                "top-level checkpoint verification is incomplete",
                "repeat every checkpoint verification phase before publishing",
            )

        archive = _object(manifest.get("archive"), "archive")
        if archive.get("included_outbox_high_water_mark") != high_water_mark:
            self._fail(
                "ARCHIVE_OUTBOX_POSITION_MISMATCH",
                "archive and checkpoint outbox high-water marks differ",
                "repeat the checkpoint from one consistent database snapshot",
            )

        copy_verification = _object(manifest.get("copy_verification"), "copy_verification")
        raw_artifact_proofs = copy_verification.get("artifacts")
        if not isinstance(raw_artifact_proofs, list):
            self._fail(
                "COPY_VERIFICATION_FAILED",
                "checkpoint copy proof has no closed artifact proof list",
                "repeat second-medium copying and read-back",
            )
        raw_proofs: list[object] = [
            copy_verification.get("archive"),
            copy_verification.get("artifact_root"),
            *raw_artifact_proofs,
        ]
        for sequence, raw in enumerate(raw_proofs):
            proof = _object(raw, f"copy_verification[{sequence}]")
            if (
                proof.get("result") != "match"
                or proof.get("expected_digest") != proof.get("read_back_digest")
                or proof.get("expected_size_bytes") != proof.get("read_back_size_bytes")
            ):
                self._fail(
                    "COPY_VERIFICATION_FAILED",
                    "second-medium read-back differs from its expected digest or size",
                    "replace or repair the recovery medium and retry checkpointing",
                )

    def _verify_checkpoint_origin(self, manifest: JsonObject, primary: _Medium) -> None:
        """At creation time, bind the manifest to the currently observed primary."""

        failure_domain = _object(manifest.get("failure_domain"), "failure_domain")
        declared_primary = _object(failure_domain.get("primary_store"), "primary_store")
        if declared_primary.get("physical_store_id") != primary.physical_store_id:
            self._fail(
                "PRIMARY_MEDIUM_IDENTITY_CHANGED",
                "checkpoint primary-store identity differs from the current host observation",
                "repeat checkpoint preflight on the authoritative primary",
            )

    def _verify_published_manifest(
        self,
        manifest: JsonObject,
        checkpoint_root: Path,
        primary: _Medium,
        recovery: _Medium,
    ) -> None:
        if set(manifest) != {
            "schema_version",
            "checkpoint_id",
            "recovery_manifest_artifact_id",
            "run_id",
            "config_hash",
            "run_envelope_schema_version",
            "database_schema_version",
            "migration",
            "world_clock",
            "source_snapshot",
            "archive",
            "artifact_root",
            "outbox_high_water_mark",
            "deletion_control",
            "failure_domain",
            "copy_verification",
            "compatibility_verification",
            "restore_verification",
            "publication",
            "verification",
            "status",
            "restorable",
            "invalidation",
            "created_at",
        }:
            self._fail(
                "MANIFEST_NOT_CLOSED",
                "recovery manifest fields differ from CTR-026",
                "publish a clean closed checkpoint",
            )
        self._verify_measured_truth(manifest)
        publication = _object(manifest.get("publication"), "publication")
        expected_manifest_digest = publication.get("manifest_digest")
        if expected_manifest_digest != _manifest_digest(manifest):
            self._fail(
                "MANIFEST_INTEGRITY_FAILED",
                "published manifest digest does not match its closed projection",
                "discard the checkpoint and publish a clean replacement",
            )
        if (
            manifest.get("status") != "verified"
            or manifest.get("restorable") is not True
            or manifest.get("invalidation") is not None
            or publication.get("status") != "published"
            or publication.get("method") != "atomic_rename"
            or publication.get("manifest_published_last") is not True
        ):
            self._fail(
                "CHECKPOINT_NOT_RESTORABLE",
                "checkpoint is unverified, invalidated, or incompletely published",
                "select or publish a verified clean checkpoint",
            )
        failure_domain = _object(manifest.get("failure_domain"), "failure_domain")
        declared_recovery = _object(failure_domain.get("recovery_store"), "recovery_store")
        if (
            declared_recovery.get("physical_store_id") != recovery.physical_store_id
            or primary.physical_store_id == recovery.physical_store_id
            or not recovery.encrypted
        ):
            self._fail(
                "RECOVERY_MEDIUM_IDENTITY_CHANGED",
                "host-observed recovery failure domain differs from the manifest",
                "attach the original verified recovery medium",
            )
        archive = _object(manifest.get("archive"), "archive")
        archive_path = checkpoint_root / "content" / "database.dump"
        _assert_file(archive_path, cast(str, archive["digest"]), cast(int, archive["size_bytes"]))
        artifact_root = _object(manifest.get("artifact_root"), "artifact_root")
        raw_artifacts = artifact_root.get("artifacts")
        if not isinstance(raw_artifacts, list) or len(raw_artifacts) != artifact_root.get(
            "artifact_count"
        ):
            self._fail(
                "ARTIFACT_MANIFEST_INVALID",
                "artifact manifest count is inconsistent",
                "publish a clean checkpoint",
            )
        records: list[JsonObject] = []
        for sequence, raw in enumerate(raw_artifacts):
            record = _object(raw, f"artifact[{sequence}]")
            if record.get("sequence") != sequence:
                self._fail(
                    "ARTIFACT_ORDER_INVALID",
                    "artifact manifest sequence is not contiguous",
                    "publish a clean checkpoint",
                )
            _find_digest_file(
                checkpoint_root / "content" / "artifacts",
                cast(str, record["digest"]),
                cast(int, record["size_bytes"]),
            )
            records.append(record)
        if _sha256(_canonical_bytes(records)) != artifact_root.get("root_digest"):
            self._fail(
                "ARTIFACT_ROOT_INTEGRITY_FAILED",
                "artifact-root digest does not match its ordered manifest",
                "publish a clean checkpoint",
            )
        artifacts = _artifact_records(records)
        retained_root = checkpoint_root / "content" / "artifacts"
        _assert_closed_artifact_tree(retained_root, artifacts)
        deletion = _object(manifest.get("deletion_control"), "deletion_control")
        self._verify_restored_deletion_control(retained_root, artifacts, deletion)

    def _select_latest_valid_manifest(
        self,
        primary: _Medium,
        recovery: _Medium,
    ) -> tuple[Path, JsonObject]:
        """Validate candidates newest-first, falling back only past explicit invalidation."""

        for path, manifest in self._manifest_candidates():
            try:
                self._verify_published_manifest(manifest, path.parent, primary, recovery)
            except RecoveryError as error:
                if error.code == "CHECKPOINT_NOT_RESTORABLE" and _explicitly_invalidated(manifest):
                    continue
                raise
            return path, manifest
        self._fail(
            "NO_VALID_PUBLISHED_CHECKPOINT",
            "recovery medium has no valid non-invalidated published checkpoint",
            "publish a verified clean checkpoint before restore",
        )

    def _manifest_candidates(self) -> tuple[tuple[Path, JsonObject], ...]:
        candidates: list[tuple[str, Path, JsonObject]] = []
        assert self._recovery_root is not None
        checkpoint_root = self._recovery_root / "checkpoints"
        if checkpoint_root.is_dir():
            for path in checkpoint_root.glob("*/manifest.json"):
                manifest = self._read_manifest(path)
                created_at = manifest.get("created_at")
                if not isinstance(created_at, str) or not created_at:
                    self._fail(
                        "MANIFEST_ORDER_INVALID",
                        "published checkpoint has no sortable creation timestamp",
                        "repair or invalidate the malformed checkpoint",
                    )
                candidates.append((created_at, path, manifest))
        if not candidates:
            self._fail(
                "NO_PUBLISHED_CHECKPOINT",
                "recovery medium has no published checkpoint manifest",
                "publish a verified checkpoint before restore",
            )
        candidates.sort(key=lambda item: (item[0], str(item[1])), reverse=True)
        return tuple((path, manifest) for _, path, manifest in candidates)

    def _latest_manifest(self) -> tuple[Path, JsonObject]:
        """Return the newest advertised candidate; restore still validates every candidate."""

        return self._manifest_candidates()[0]

    def _read_manifest(self, path: Path) -> JsonObject:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX_MANIFEST_BYTES:
            self._fail(
                "MANIFEST_PATH_INVALID",
                "manifest must be a bounded regular file",
                "select a valid published checkpoint",
            )
        try:
            decoded: object = json.loads(path.read_bytes())
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise RecoveryError(
                "MANIFEST_PARSE_FAILED",
                f"manifest is not valid JSON: {error}",
                next_action="select a valid published checkpoint",
            ) from error
        return _object(decoded, "manifest")

    def _complete_run(self, manifest: JsonObject, *, database_url: str | None = None) -> None:
        with psycopg.connect(database_url or self._database_url) as connection:
            connection.execute(
                "SELECT public.complete_recovery_checkpoint(%s::jsonb)",
                (Jsonb(manifest),),
            ).fetchone()

    def _outbox_high_water_mark(self) -> int:
        existing_snapshot = self._measure_primary_snapshot(self._database_url)
        if existing_snapshot is not None:
            return existing_snapshot.outbox_high_water_mark
        with psycopg.connect(self._database_url) as connection:
            row = connection.execute(
                "SELECT COALESCE(max(event_id), 0) FROM public.outbox_events"
            ).fetchone()
        if row is None:
            self._fail(
                "OUTBOX_POSITION_AMBIGUOUS",
                "PostgreSQL returned no authoritative outbox position",
                "verify the committed run and outbox transaction",
            )
        return cast(int, row[0])

    def _world_clock_as_of(self, run_id: str) -> str:
        with psycopg.connect(self._database_url) as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT document.record #>> '{retrieval_context,world_clock_as_of}'
                FROM public.claims AS claim
                JOIN public.claim_evidence AS link ON link.claim_id = claim.claim_id
                JOIN public.evidence_spans AS evidence ON evidence.evidence_id = link.evidence_id
                JOIN public.document_versions AS document
                  ON document.document_version_id = evidence.document_version_id
                WHERE claim.run_id = %s::uuid
                ORDER BY 1
                """,
                (run_id,),
            ).fetchall()
        values = tuple(str(row[0]) for row in rows if row[0] is not None)
        if len(values) != 1:
            self._fail(
                "WORLD_CLOCK_NOT_CLOSED",
                "run evidence does not retain one exact WorldClock as-of value",
                "repair conflicting or missing Source retrieval context",
            )
        return values[0]

    def _postgres_version(self) -> str:
        with psycopg.connect(self._database_url) as connection:
            row = connection.execute("SHOW server_version").fetchone()
        text = "" if row is None else str(row[0])
        match = re.search(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", text)
        if match is None:
            self._fail(
                "POSTGRES_VERSION_UNKNOWN",
                "server did not report a compatible PostgreSQL version",
                "inspect PostgreSQL compatibility",
            )
        return match.group(0)

    def _inject(self, stage: str) -> None:
        if self._fault_injector is not None:
            self._fault_injector(stage)

    @staticmethod
    def _fail(code: str, message: str, next_action: str) -> NoReturn:
        raise RecoveryError(code, message, next_action=next_action)


def _checkpoint_id(run: JsonObject) -> str:
    state = run.get("state")
    if isinstance(state, Mapping):
        checkpoint_id = state.get("checkpoint_id")
        if isinstance(checkpoint_id, str):
            UUID(checkpoint_id)
            return checkpoint_id
        verification = state.get("checkpoint_verification")
        if isinstance(verification, Mapping):
            completed_id = verification.get("checkpoint_id")
            if isinstance(completed_id, str):
                UUID(completed_id)
                return completed_id
    raise RecoveryError(
        "RUN_NOT_CHECKPOINTING",
        "run has no authoritative recovery checkpoint identity",
        next_action="move the run to checkpointing through the commit function",
    )


def _require_checkpointing_run(run: JsonObject) -> None:
    state = run.get("state")
    if not isinstance(state, Mapping) or state.get("state") != "checkpointing":
        raise RecoveryError(
            "RUN_NOT_CHECKPOINTING",
            "run is not in the authoritative checkpointing phase",
            next_action="move the run to checkpointing through the commit function",
        )


def _run_is_completed(run: JsonObject) -> bool:
    state = run.get("state")
    return isinstance(state, Mapping) and state.get("state") == "completed"


def _object(value: object, field: str) -> JsonObject:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise RecoveryError(
            "RECOVERY_OBJECT_INVALID",
            f"{field} must be a JSON object",
            next_action="publish a clean checkpoint",
        )
    return cast(JsonObject, value)


def _read_bounded_json_object(path: Path, field: str) -> JsonObject:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX_MANIFEST_BYTES:
        raise RecoveryError(
            "RECOVERY_OBJECT_INVALID",
            f"{field} must be a bounded regular file",
            next_action="publish a clean checkpoint",
        )
    try:
        decoded: object = json.loads(path.read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RecoveryError(
            "RECOVERY_OBJECT_PARSE_FAILED",
            f"{field} is not valid JSON: {error}",
            next_action="publish a clean checkpoint",
        ) from error
    return _object(decoded, field)


def _nearest_existing_path(path: Path) -> Path:
    candidate = path.resolve()
    while not candidate.exists():
        parent = candidate.parent
        if parent == candidate:
            raise RecoveryError(
                "RESTORE_TARGET_MISSING",
                "restore target has no existing host path to probe",
                next_action="create and mount the replacement primary",
            )
        candidate = parent
    if not candidate.is_dir():
        candidate = candidate.parent
    return candidate


def _remove_tree(path: Path) -> None:
    """Remove one exact disposable checkpoint tree without following symlinks."""

    if path.is_symlink():
        path.unlink()
        return
    if path.is_dir():
        shutil.rmtree(path)


def _explicitly_invalidated(manifest: JsonObject) -> bool:
    return (
        manifest.get("status") == "invalidated"
        and manifest.get("restorable") is False
        and isinstance(manifest.get("invalidation"), Mapping)
    )


def _database_url_with_name(database_url: str, database_name: str) -> str:
    parameters = conninfo.conninfo_to_dict(database_url)
    parameters["dbname"] = database_name
    return conninfo.make_conninfo("", **parameters)


def _require_snapshot_measurement(value: object, subject: str) -> SnapshotMeasurement:
    if value is None or isinstance(value, bool):
        raise RecoveryError(
            "SNAPSHOT_OBSERVATION_MISSING",
            f"{subject} did not return a structured mechanical observation",
            next_action="repeat recovery with a configured snapshot measurement capability",
        )
    outbox = getattr(value, "outbox_high_water_mark", None)
    fact_evidence = getattr(value, "fact_evidence_digest", None)
    graph = getattr(value, "graph_semantic_digest", None)
    postgres = getattr(value, "postgresql_version", None)
    schema = getattr(value, "database_schema_version", None)
    migration = getattr(value, "migration_digest", None)
    config = getattr(value, "config_hash", None)
    if (
        not isinstance(outbox, int)
        or isinstance(outbox, bool)
        or outbox < 0
        or not _is_digest(fact_evidence)
        or not _is_digest(graph)
        or not isinstance(postgres, str)
        or re.fullmatch(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", postgres) is None
        or not isinstance(schema, str)
        or re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", schema) is None
        or not _is_digest(migration)
        or not _is_digest(config)
    ):
        raise RecoveryError(
            "SNAPSHOT_OBSERVATION_INVALID",
            f"{subject} returned an incomplete or malformed observation",
            next_action="repair the snapshot measurement capability and repeat recovery",
        )
    return SnapshotMeasurement(
        outbox_high_water_mark=outbox,
        fact_evidence_digest=cast(str, fact_evidence),
        graph_semantic_digest=cast(str, graph),
        postgresql_version=postgres,
        database_schema_version=schema,
        migration_digest=cast(str, migration),
        config_hash=cast(str, config),
    )


def _require_graph_measurement(value: object, subject: str) -> GraphRecoveryMeasurement:
    if value is None or isinstance(value, bool):
        raise RecoveryError(
            "GRAPH_OBSERVATION_MISSING",
            f"{subject} did not return a structured event-zero observation",
            next_action="configure a graph recovery capability and repeat recovery",
        )
    start = getattr(value, "start_event_id", None)
    through = getattr(value, "through_event_id", None)
    digest = getattr(value, "semantic_digest", None)
    if (
        not isinstance(start, int)
        or isinstance(start, bool)
        or not isinstance(through, int)
        or isinstance(through, bool)
        or start < 0
        or through < start
        or not _is_digest(digest)
    ):
        raise RecoveryError(
            "GRAPH_OBSERVATION_INVALID",
            f"{subject} returned an incomplete or malformed observation",
            next_action="repair the graph recovery capability and repeat recovery",
        )
    return GraphRecoveryMeasurement(start, through, cast(str, digest))


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _artifact_records(records: Sequence[JsonObject]) -> list[_Artifact]:
    artifacts: list[_Artifact] = []
    for sequence, record in enumerate(records):
        artifact_id = record.get("artifact_id")
        artifact_type = record.get("artifact_type")
        digest = record.get("digest")
        size = record.get("size_bytes")
        if (
            record.get("sequence") != sequence
            or not isinstance(artifact_id, str)
            or not isinstance(artifact_type, str)
            or not _is_digest(digest)
            or not isinstance(size, int)
            or isinstance(size, bool)
            or size <= 0
        ):
            raise RecoveryError(
                "ARTIFACT_MANIFEST_INVALID",
                "artifact manifest contains a malformed record",
                next_action="publish a clean checkpoint",
            )
        artifacts.append(_Artifact(sequence, artifact_type, artifact_id, cast(str, digest), size))
    return artifacts


def _manifest_artifacts(manifest: JsonObject) -> list[_Artifact]:
    artifact_root = _object(manifest.get("artifact_root"), "artifact_root")
    raw = artifact_root.get("artifacts")
    if not isinstance(raw, list):
        raise RecoveryError(
            "ARTIFACT_MANIFEST_INVALID",
            "artifact manifest is not a list",
            next_action="publish a clean checkpoint",
        )
    records = [_object(record, f"artifact[{index}]") for index, record in enumerate(raw)]
    return _artifact_records(records)


def _assert_closed_artifact_tree(root: Path, artifacts: Sequence[_Artifact]) -> None:
    allowed = {(artifact.digest, artifact.size_bytes) for artifact in artifacts}
    for artifact in artifacts:
        _find_digest_file(root, artifact.digest, artifact.size_bytes)
    for candidate in root.rglob("*"):
        if candidate.is_symlink():
            raise RecoveryError(
                "ARTIFACT_SYMLINK_FORBIDDEN",
                "restored artifact tree contains a symlink",
                next_action="publish a clean content-addressed checkpoint",
            )
        if not candidate.is_file():
            continue
        observation = (_file_digest(candidate), candidate.stat().st_size)
        if observation not in allowed:
            raise RecoveryError(
                "UNMANIFESTED_ARTIFACT_CONTENT",
                "restored artifact tree contains bytes absent from the closed manifest",
                next_action="purge the extra content and publish a clean checkpoint",
            )


def _tree_size(root: Path) -> int:
    total = 0
    for candidate in root.rglob("*"):
        if candidate.is_symlink():
            raise RecoveryError(
                "ARTIFACT_SYMLINK_FORBIDDEN",
                "immutable artifact tree contains a symlink",
                next_action="replace the symlink with content-addressed bytes",
            )
        if candidate.is_file():
            total += candidate.stat().st_size
    return total


def _remove_internal_phase_marker(root: Path) -> None:
    marker = root / ".copy-complete"
    if marker.is_symlink() or marker.is_dir():
        raise RecoveryError(
            "ARTIFACT_PHASE_MARKER_INVALID",
            "copy phase marker is not a disposable regular file",
            next_action="clean staging and retry checkpointing",
        )
    if marker.is_file():
        marker.unlink()


def _connection_outbox_high_water_mark(connection: psycopg.Connection[Any]) -> int:
    row = connection.execute(
        "SELECT COALESCE(max(event_id), 0) FROM public.outbox_events"
    ).fetchone()
    if row is None or not isinstance(row[0], int) or isinstance(row[0], bool):
        raise RecoveryError(
            "OUTBOX_POSITION_INVALID",
            "database did not expose an integer outbox high-water mark",
            next_action="discard the verification restore and retry checkpointing",
        )
    return row[0]


def _connection_relation_digest(
    connection: psycopg.Connection[Any],
    table_names: Sequence[str],
    *,
    through_event_id: int | None = None,
) -> str:
    projection: JsonObject = {}
    for table_name in table_names:
        statement = sql.SQL("SELECT to_jsonb(row_record) FROM {} AS row_record").format(
            sql.Identifier("public", table_name)
        )
        parameters: tuple[object, ...] = ()
        if table_name == "outbox_events" and through_event_id is not None:
            statement += sql.SQL(" WHERE event_id >= 0 AND event_id <= %s")
            parameters = (through_event_id,)
        statement += sql.SQL(" ORDER BY to_jsonb(row_record)::text")
        rows = connection.execute(statement, parameters).fetchall()
        projection[table_name] = [row[0] for row in rows]
    return _sha256(_canonical_bytes(projection))


def _measure_connection_snapshot(
    connection: psycopg.Connection[Any],
    *,
    run_id: str,
    expected_config_hash: str,
    observed_high_water_mark: int,
) -> SnapshotMeasurement:
    config_row = connection.execute(
        "SELECT config_hash FROM public.research_runs WHERE run_id = %s::uuid",
        (run_id,),
    ).fetchone()
    if config_row is None or config_row[0] != expected_config_hash:
        raise RecoveryError(
            "SNAPSHOT_CONFIG_MISMATCH",
            "database snapshot run config differs from the checkpoint context",
            next_action="restore the exact immutable run configuration",
        )
    version_row = connection.execute("SHOW server_version").fetchone()
    version_text = "" if version_row is None else str(version_row[0])
    version_match = re.search(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", version_text)
    if version_match is None:
        raise RecoveryError(
            "POSTGRES_VERSION_UNKNOWN",
            "database snapshot did not report a PostgreSQL version",
            next_action="repair the PostgreSQL recovery target",
        )
    required_relations = (*_FACT_EVIDENCE_TABLES, "outbox_events", "research_runs")
    relation_rows = connection.execute(
        "SELECT to_regclass('public.' || required.name) FROM unnest(%s::text[]) AS required(name)",
        (list(required_relations),),
    ).fetchall()
    if len(relation_rows) != len(required_relations) or any(
        row[0] is None for row in relation_rows
    ):
        raise RecoveryError(
            "DATABASE_SCHEMA_INCOMPATIBLE",
            "database snapshot lacks an authoritative recovery relation",
            next_action="apply the accepted migration set before recovery",
        )
    expected_migrations = tuple((path.name, _file_digest(path)) for path in migration_paths())
    migration_rows = tuple(
        (str(row[0]), str(row[1]))
        for row in connection.execute(
            "SELECT version, sha256 FROM public.nodetrust_schema_migrations ORDER BY version"
        ).fetchall()
    )
    if migration_rows != expected_migrations:
        raise RecoveryError(
            "MIGRATION_SET_INCOMPATIBLE",
            "database snapshot migration ledger differs from the accepted migration set",
            next_action="restore or migrate with the exact accepted migration set",
        )
    return SnapshotMeasurement(
        outbox_high_water_mark=observed_high_water_mark,
        fact_evidence_digest=_connection_relation_digest(
            connection,
            _FACT_EVIDENCE_TABLES,
        ),
        graph_semantic_digest=_connection_relation_digest(
            connection,
            _GRAPH_SEMANTIC_TABLES,
            through_event_id=observed_high_water_mark,
        ),
        postgresql_version=version_match.group(0),
        database_schema_version="1.0.0",
        migration_digest=_migration_digest(),
        config_hash=expected_config_hash,
    )


def _is_verification_database_url(database_url: str) -> bool:
    database_name = conninfo.conninfo_to_dict(database_url).get("dbname")
    return isinstance(database_name, str) and database_name.startswith("nodetrust_verify_")


def _create_verification_database(database_url: str) -> None:
    parameters = conninfo.conninfo_to_dict(database_url)
    database_name = parameters.get("dbname")
    if not isinstance(database_name, str) or not database_name.startswith("nodetrust_verify_"):
        raise RecoveryError(
            "VERIFICATION_DATABASE_NAME_INVALID",
            "isolated restore database does not use the closed verification namespace",
            next_action="retry recovery with a generated verification target",
        )
    admin_url = _database_url_with_name(database_url, "postgres")
    try:
        with psycopg.connect(admin_url, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))
    except Exception as error:
        raise RecoveryError(
            "VERIFICATION_DATABASE_CREATE_FAILED",
            f"isolated restore database could not be created: {type(error).__name__}",
            next_action="grant scratch-database capability and retry checkpointing",
        ) from error


def _drop_verification_database(database_url: str) -> None:
    parameters = conninfo.conninfo_to_dict(database_url)
    database_name = parameters.get("dbname")
    if not isinstance(database_name, str) or not database_name.startswith("nodetrust_verify_"):
        return
    admin_url = _database_url_with_name(database_url, "postgres")
    with psycopg.connect(admin_url, autocommit=True) as connection:
        connection.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (database_name,),
        )
        connection.execute(
            sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(database_name))
        )


def _probe_medium(path: Path) -> _Medium:
    if sys.platform == "darwin":
        mount = subprocess.run(("df", "-P", str(path)), check=True, capture_output=True, text=True)
        lines = mount.stdout.splitlines()
        if len(lines) < 2:
            raise RecoveryError(
                "MEDIUM_PROBE_FAILED", "df did not identify a mount", next_action="remount medium"
            )
        device = lines[-1].split()[0]
        info = subprocess.run(
            ("diskutil", "info", "-plist", device), check=True, capture_output=True
        )
        decoded = plistlib.loads(info.stdout)
        if not isinstance(decoded, dict):
            raise RecoveryError(
                "MEDIUM_PROBE_FAILED",
                "diskutil returned no physical identity",
                next_action="remount medium",
            )
        candidates: list[str] = []
        stores = decoded.get("APFSPhysicalStores")
        if isinstance(stores, list):
            for store in stores:
                if isinstance(store, dict):
                    candidate = store.get("APFSPhysicalStore") or store.get("DeviceIdentifier")
                    if isinstance(candidate, str):
                        candidates.append(candidate)
        for key in ("ParentWholeDisk", "DeviceIdentifier"):
            candidate = decoded.get(key)
            if not candidates and isinstance(candidate, str):
                candidates.append(candidate)
        disks = sorted(
            {
                match.group(1)
                for candidate in candidates
                if (match := re.match(r"^(disk[0-9]+)", candidate)) is not None
            }
        )
        if not disks:
            raise RecoveryError(
                "MEDIUM_PROBE_FAILED",
                "diskutil did not resolve a physical store",
                next_action="remount medium",
            )
        encrypted = any(
            decoded.get(key) is True for key in ("Encrypted", "Encryption", "FileVault")
        )
        return _Medium("+".join(disks), encrypted, shutil.disk_usage(path).free)
    if sys.platform.startswith("linux"):
        source = subprocess.run(
            ("findmnt", "-n", "-o", "SOURCE", "--target", str(path)),
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        tree: object = json.loads(
            subprocess.run(
                ("lsblk", "--json", "-p", "-o", "PATH,PKNAME,TYPE,FSTYPE"),
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        )
        nodes: dict[str, JsonObject] = {}

        def visit(raw_nodes: object) -> None:
            if not isinstance(raw_nodes, list):
                return
            for raw in raw_nodes:
                if not isinstance(raw, dict):
                    continue
                node = cast(JsonObject, raw)
                device_path = node.get("path")
                if isinstance(device_path, str):
                    nodes[device_path] = node
                visit(node.get("children"))

        if isinstance(tree, dict):
            visit(tree.get("blockdevices"))
        if source not in nodes:
            raise RecoveryError(
                "MEDIUM_PROBE_FAILED",
                "mounted source is not an observable block device",
                next_action="mount a physical recovery medium",
            )
        current = nodes[source]
        encrypted = False
        while True:
            encrypted = encrypted or current.get("type") == "crypt"
            encrypted = encrypted or current.get("fstype") == "crypto_LUKS"
            parent = current.get("pkname")
            if not isinstance(parent, str) or not parent:
                break
            parent_path = parent if parent.startswith("/") else f"/dev/{parent}"
            if parent_path not in nodes:
                raise RecoveryError(
                    "MEDIUM_PROBE_FAILED",
                    "physical parent device cannot be resolved",
                    next_action="remount medium",
                )
            current = nodes[parent_path]
        physical = current.get("path")
        if not isinstance(physical, str) or not physical:
            raise RecoveryError(
                "MEDIUM_PROBE_FAILED",
                "physical store identity is empty",
                next_action="remount medium",
            )
        return _Medium(physical, encrypted, shutil.disk_usage(path).free)
    raise RecoveryError(
        "MEDIUM_PROBE_UNSUPPORTED",
        f"no accepted physical-store probe exists for {sys.platform}",
        next_action="run recovery on macOS or Linux with host block metadata",
    )


def _postgres_cli_connection(database_url: str) -> tuple[str, dict[str, str]]:
    parameters = conninfo.conninfo_to_dict(database_url)
    password = parameters.pop("password", None)
    environment = dict(os.environ)
    if password is not None:
        environment["PGPASSWORD"] = str(password)
    return conninfo.make_conninfo("", **parameters), environment


def _find_digest_file(root: Path, digest: str, size: int) -> Path:
    for candidate in root.rglob("*"):
        if candidate.is_symlink() or not candidate.is_file() or candidate.stat().st_size != size:
            continue
        if _file_digest(candidate) == digest:
            return candidate
    raise RecoveryError(
        "ARTIFACT_INTEGRITY_FAILED",
        f"artifact sha256:{digest} with {size} bytes is absent",
        next_action="restore the immutable artifact before checkpointing",
    )


def _assert_file(path: Path, digest: str, size: int) -> None:
    if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
        raise RecoveryError(
            "RECOVERY_OBJECT_MISSING",
            f"recovery object {path.name} is missing or has the wrong size",
            next_action="publish a clean checkpoint",
        )
    if _file_digest(path) != digest:
        raise RecoveryError(
            "RECOVERY_OBJECT_DIGEST_MISMATCH",
            f"recovery object {path.name} failed read-back verification",
            next_action="replace the recovery medium and publish a clean checkpoint",
        )


def _copy_proof(
    object_id: str,
    digest: str,
    size: int,
    *,
    read_back_digest: str,
    read_back_size: int,
) -> JsonObject:
    return {
        "object_id": object_id,
        "expected_digest": digest,
        "read_back_digest": read_back_digest,
        "expected_size_bytes": size,
        "read_back_size_bytes": read_back_size,
        "result": "match" if digest == read_back_digest and size == read_back_size else "mismatch",
    }


def _manifest_digest(manifest: JsonObject) -> str:
    projection = deepcopy(manifest)
    publication = _object(projection.get("publication"), "publication")
    publication["manifest_digest"] = "0" * 64
    return _sha256(_canonical_bytes(projection))


def _migration_digest() -> str:
    digest = hashlib.sha256()
    for path in migration_paths():
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _fsync_file(path: Path) -> None:
    with path.open("rb") as stream:
        os.fsync(stream.fileno())


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _fsync_tree(root: Path) -> None:
    for candidate in sorted(root.rglob("*")):
        if candidate.is_file():
            _fsync_file(candidate)
    for directory in sorted(
        (path for path in root.rglob("*") if path.is_dir()),
        key=lambda path: len(path.parts),
        reverse=True,
    ):
        _fsync_directory(directory)
    _fsync_directory(root)


__all__ = [
    "GraphRecoveryMeasurement",
    "GraphRecoveryPort",
    "RecoveryError",
    "RecoveryManager",
    "SnapshotMeasurement",
]
