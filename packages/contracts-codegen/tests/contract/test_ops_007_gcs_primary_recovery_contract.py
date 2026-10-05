"""OPS-007 schema contract for GCS-primary completed-run recovery evidence."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, cast

import pytest
from jsonschema import Draft202012Validator, FormatChecker

JsonObject = dict[str, Any]
_ROOT = Path(__file__).resolve().parents[4]
_RECOVERY_SCHEMA = _ROOT / "contracts/schema/recovery_checkpoint.schema.json"
_RUN_SCHEMA = _ROOT / "contracts/schema/run_envelope.schema.json"
_SHA_A = "a" * 64
_SHA_B = "b" * 64
_SHA_C = "c" * 64
_SHA_D = "d" * 64
_CHECKPOINT_ID = "10000000-0000-4000-8000-000000000007"
_RUN_ID = "20000000-0000-4000-8000-000000000007"
_MANIFEST_ARTIFACT_ID = "30000000-0000-4000-8000-000000000007"
_ARCHIVE_ID = "40000000-0000-4000-8000-000000000007"
_ARTIFACT_ID = "50000000-0000-4000-8000-000000000007"
_ARTIFACT_ROOT_ID = "60000000-0000-4000-8000-000000000007"
_DELETION_MANIFEST_ID = "70000000-0000-4000-8000-000000000007"
_DELETION_CATALOG_ID = "80000000-0000-4000-8000-000000000007"


def _schema(path: Path) -> JsonObject:
    loaded: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return cast(JsonObject, loaded)


def _errors(schema: JsonObject, value: object) -> list[object]:
    return list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(value))


def _assert_valid(schema: JsonObject, value: object) -> None:
    assert not _errors(schema, value), "valid GCS recovery proof was rejected"


def _assert_invalid(schema: JsonObject, value: object) -> None:
    assert _errors(schema, value), "incomplete or legacy-only recovery proof was accepted"


def _proof(object_id: str, digest: str, size_bytes: int) -> JsonObject:
    return {
        "object_id": object_id,
        "expected_digest": digest,
        "read_back_digest": digest,
        "expected_size_bytes": size_bytes,
        "read_back_size_bytes": size_bytes,
        "result": "match",
    }


def _checkpoint(*, gcs: bool) -> JsonObject:
    artifact: JsonObject = {
        "sequence": 0,
        "artifact_type": "document",
        "artifact_id": _ARTIFACT_ID,
        "digest_algorithm": "sha256",
        "digest": _SHA_C,
        "size_bytes": 2,
    }
    checkpoint: JsonObject = {
        "schema_version": "1.0.0",
        "checkpoint_id": _CHECKPOINT_ID,
        "recovery_manifest_artifact_id": _MANIFEST_ARTIFACT_ID,
        "run_id": _RUN_ID,
        "config_hash": _SHA_A,
        "run_envelope_schema_version": "1.0.0",
        "database_schema_version": "1.0.0",
        "migration": {
            "migration_set_id": "m1-knowledge-0002",
            "head_revision": "0002_m1_knowledge",
            "digest_algorithm": "sha256",
            "digest": _SHA_B,
        },
        "world_clock": {
            "world_clock_id": "90000000-0000-4000-8000-000000000007",
            "mode": "replay",
            "digest_algorithm": "sha256",
            "digest": _SHA_C,
            "as_of": "2026-09-10T10:00:00Z",
        },
        "source_snapshot": {
            "source_snapshot_id": "snapshot-ops-007",
            "digest_algorithm": "sha256",
            "digest": _SHA_D,
        },
        "archive": {
            "archive_id": _ARCHIVE_ID,
            "format": "postgresql_custom",
            "media_type": "application/x-postgresql-custom-dump",
            "postgresql_version": "17.6",
            "digest_algorithm": "sha256",
            "digest": _SHA_B,
            "size_bytes": 8,
            "created_at": "2026-09-10T10:00:01Z",
            "included_run_id": _RUN_ID,
            "included_run_state": "checkpointing",
            "included_outbox_high_water_mark": 7,
        },
        "artifact_root": {
            "artifact_root_id": _ARTIFACT_ROOT_ID,
            "storage_semantics": "immutable_content_addressed",
            "digest_algorithm": "sha256",
            "root_digest": _SHA_C,
            "artifact_count": 1,
            "total_size_bytes": 2,
            "required_artifact_ids": [_ARTIFACT_ID],
            "artifacts": [artifact],
            "closed_at": "2026-09-10T10:00:02Z",
        },
        "outbox_high_water_mark": 7,
        "deletion_control": {
            "deletion_manifest_id": _DELETION_MANIFEST_ID,
            "deletion_manifest_digest": _SHA_A,
            "deletion_catalog_id": _DELETION_CATALOG_ID,
            "deletion_catalog_digest": _SHA_B,
            "catalog_schema_version": "1.0.0",
        },
        "copy_verification": {
            "status": "verified",
            "copy_started_at": "2026-09-10T10:00:03Z",
            "copy_completed_at": "2026-09-10T10:00:04Z",
            "read_back_verified_at": "2026-09-10T10:00:05Z",
            "archive": _proof(_ARCHIVE_ID, _SHA_B, 8),
            "artifact_root": _proof(_ARTIFACT_ROOT_ID, _SHA_C, 2),
            "artifacts": [_proof(_ARTIFACT_ID, _SHA_C, 2)],
        },
        "compatibility_verification": {
            "status": "verified",
            "verified_at": "2026-09-10T10:00:06Z",
            "contract_schema_compatible": True,
            "database_schema_compatible": True,
            "migration_set_compatible": True,
            "run_config_compatible": True,
            "postgresql_version_compatible": True,
        },
        "restore_verification": {
            "status": "verified",
            "verified_at": "2026-09-10T10:00:07Z",
            "archive_restore_verified": True,
            "artifact_restore_verified": True,
            "deletion_catalog_verified": True,
            "outbox_position_verified": True,
            "fact_evidence_digests_verified": True,
            "graph_rebuild": {
                "start_event_id": 0,
                "through_event_id": 7,
                "semantic_equality_verified": True,
            },
        },
        "publication": {
            "status": "published",
            "method": "conditional_create" if gcs else "atomic_rename",
            "manifest_digest_algorithm": "sha256",
            "manifest_digest": _SHA_D,
            "manifest_staged_at": "2026-09-10T10:00:03Z",
            "manifest_closed_at": "2026-09-10T10:00:08Z",
            "content_directory_synced_at": "2026-09-10T10:00:08Z",
            "manifest_published_at": "2026-09-10T10:00:09Z",
            "manifest_directory_synced_at": "2026-09-10T10:00:09Z",
            "content_publication_sequence": 1,
            "manifest_publication_sequence": 2,
            "manifest_published_last": True,
        },
        "verification": {
            "status": "verified",
            "verified_at": "2026-09-10T10:00:10Z",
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
        "created_at": "2026-09-10T10:00:11Z",
    }
    if not gcs:
        checkpoint["failure_domain"] = {
            "covered_failures": [
                "process_or_container_failure",
                "postgresql_or_colima_volume_loss",
                "primary_host_disk_loss",
            ],
            "primary_store": {
                "physical_store_id": "primary-device",
                "identity_basis": "os_physical_store_id",
                "medium_kind": "internal_disk",
            },
            "recovery_store": {
                "physical_store_id": "external-device",
                "identity_basis": "hardware_device_id",
                "medium_kind": "external_local_medium",
                "encryption": {
                    "status": "verified",
                    "scheme": "apfs_encrypted",
                    "encryption_id": "encrypted-volume",
                },
            },
            "preflight": {
                "status": "verified",
                "checked_at": "2026-09-10T10:00:00Z",
                "physical_store_identity_verified": True,
                "encryption_verified": True,
                "capacity_sufficient": True,
            },
        }
        return checkpoint

    checkpoint["failure_domain"] = {
        "kind": "gcs_primary_recovery",
        "covered_failures": [
            "process_or_container_failure",
            "postgresql_or_colima_volume_loss",
            "primary_host_disk_loss",
        ],
        "gcs_target": {
            "project_id": "nodetrust-recovery-20260910",
            "bucket_name": "nodetrust-recovery-test-eu",
            "location": "EU",
            "public_access_prevention": True,
            "uniform_bucket_level_access": True,
            "versioning_enabled": True,
            "encryption_scheme": "google_managed",
        },
    }
    checkpoint["cloud_publication"] = {
        "content_objects": [
            {
                "object_name": "checkpoints/ops-007/content/database.dump",
                "generation": 1,
                "sha256": _SHA_B,
                "size_bytes": 8,
                "read_back_verified": True,
            },
            {
                "object_name": "checkpoints/ops-007/content/artifacts/document",
                "generation": 2,
                "sha256": _SHA_C,
                "size_bytes": 2,
                "read_back_verified": True,
            },
        ],
        "manifest_object_name": "checkpoints/ops-007/manifest.json",
        "manifest_generation": 3,
        "manifest_published_last": True,
    }
    return checkpoint


def _gcs_checkpoint_verification() -> JsonObject:
    return {
        "checkpoint_id": _CHECKPOINT_ID,
        "recovery_manifest_artifact_id": _MANIFEST_ARTIFACT_ID,
        "verified_at": "2026-09-10T10:00:10Z",
        "failure_domain": "gcs_primary_recovery",
        "transaction_high_water_durable": True,
        "artifact_digests_verified": True,
        "postgres_archive_verified": True,
        "closed_manifest_verified": True,
        "target_verified": True,
        "object_generations_verified": True,
        "cloud_read_back_verified": True,
        "manifest_published_last": True,
    }


def _checkpoint_verification_schema() -> JsonObject:
    run_schema = _schema(_RUN_SCHEMA)
    definitions = run_schema["$defs"]
    assert isinstance(definitions, dict)
    return {"$ref": "#/$defs/checkpointVerification", "$defs": definitions}


def test_ops_007_accepts_gcs_checkpoint_without_local_medium_fields() -> None:
    checkpoint = _checkpoint(gcs=True)
    failure_domain = cast(JsonObject, checkpoint["failure_domain"])
    assert not {"primary_store", "recovery_store", "preflight"} & set(failure_domain)

    _assert_valid(_schema(_RECOVERY_SCHEMA), checkpoint)


def test_ops_007_rejects_legacy_local_only_checkpoint_proof_after_migration() -> None:
    _assert_invalid(_schema(_RECOVERY_SCHEMA), _checkpoint(gcs=False))


@pytest.mark.parametrize(
    "path",
    [
        "failure_domain.gcs_target.location",
        "failure_domain.gcs_target.public_access_prevention",
        "failure_domain.gcs_target.uniform_bucket_level_access",
        "failure_domain.gcs_target.versioning_enabled",
        "cloud_publication.content_objects.0.generation",
        "cloud_publication.content_objects.0.read_back_verified",
        "cloud_publication.manifest_generation",
        "cloud_publication.manifest_published_last",
    ],
)
def test_ops_007_rejects_every_missing_or_false_required_gcs_proof(
    path: str,
) -> None:
    schema = _schema(_RECOVERY_SCHEMA)
    checkpoint = _checkpoint(gcs=True)
    _assert_valid(schema, checkpoint)
    parent: object = checkpoint
    segments = path.split(".")
    for segment in segments[:-1]:
        parent = cast(list[object], parent)[int(segment)] if segment.isdecimal() else cast(dict[str, object], parent)[segment]
    assert isinstance(parent, dict)
    if segments[-1] in {"public_access_prevention", "uniform_bucket_level_access", "versioning_enabled", "read_back_verified", "manifest_published_last"}:
        parent[segments[-1]] = False
    else:
        parent.pop(segments[-1])
    _assert_invalid(schema, checkpoint)


def test_ops_007_run_envelope_accepts_matching_gcs_completion_proof() -> None:
    _assert_valid(_checkpoint_verification_schema(), _gcs_checkpoint_verification())


def test_ops_007_run_envelope_rejects_local_completion_fields() -> None:
    local = copy.deepcopy(_gcs_checkpoint_verification())
    local["failure_domain"] = "physically_distinct_encrypted_local_medium"
    local.pop("target_verified")
    local.pop("object_generations_verified")
    local.pop("cloud_read_back_verified")
    local["encryption_verified"] = True
    local["distinct_medium_verified"] = True
    local["second_medium_read_back_verified"] = True
    local["directory_synced"] = True
    _assert_invalid(_checkpoint_verification_schema(), local)
