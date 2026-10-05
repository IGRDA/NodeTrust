"""CTR-026 contract tests for published recovery checkpoint manifests.

JSON Schema can close and type a manifest, but it cannot inspect block devices, read
copied bytes, compare two fields, observe atomic publication, transition PostgreSQL,
or rebuild Neo4j.  Those guarantees are named by machine-readable annotations and
exercised below by small, defensive contract oracles rather than being misrepresented
as native Draft 2020-12 behaviour.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from copy import deepcopy
from datetime import datetime
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast

import pytest

JsonObject = dict[str, Any]


class _ValidationFailure(Protocol):
    @property
    def absolute_path(self) -> Iterable[str | int]: ...

    @property
    def message(self) -> str: ...


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationFailure]: ...


class _ValidatorFactory(Protocol):
    def __call__(self, schema: object, *, format_checker: object) -> _SchemaValidator: ...

    def check_schema(self, schema: object) -> None: ...


class _FormatCheckerFactory(Protocol):
    def __call__(self) -> object: ...


_jsonschema = import_module("jsonschema")
Draft202012Validator = cast(_ValidatorFactory, getattr(_jsonschema, "Draft202012Validator"))
FormatChecker = cast(_FormatCheckerFactory, getattr(_jsonschema, "FormatChecker"))

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/recovery_checkpoint.schema.json"

CHECKPOINT_ID = "10000000-0000-4000-8000-000000000026"
RUN_ID = "20000000-0000-4000-8000-000000000024"
ARCHIVE_ID = "30000000-0000-4000-8000-000000000026"
ARTIFACT_ROOT_ID = "40000000-0000-4000-8000-000000000026"
RECOVERY_MANIFEST_ARTIFACT_ID = "45000000-0000-4000-8000-000000000026"
DELETION_MANIFEST_ID = "50000000-0000-4000-8000-000000000027"
DELETION_CATALOG_ID = "60000000-0000-4000-8000-000000000027"
WORLD_CLOCK_ID = "70000000-0000-4000-8000-000000000028"

SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64
SHA_D = "d" * 64
SHA_E = "e" * 64
SHA_F = "f" * 64

ARTIFACT_SPECS = (
    ("01000000-0000-4000-8000-000000000001", "run_config", SHA_A, 1024),
    ("01000000-0000-4000-8000-000000000002", "world_clock", SHA_B, 512),
    ("01000000-0000-4000-8000-000000000003", "source_snapshot", SHA_C, 2048),
    ("01000000-0000-4000-8000-000000000004", "document", SHA_D, 4096),
    ("01000000-0000-4000-8000-000000000005", "evidence", SHA_E, 768),
    ("01000000-0000-4000-8000-000000000006", "claimset", SHA_F, 1536),
    ("01000000-0000-4000-8000-000000000007", "response_recording", SHA_A, 3072),
    ("01000000-0000-4000-8000-000000000008", "trace_summary", SHA_B, 640),
    ("01000000-0000-4000-8000-000000000009", "semantic_artifact", SHA_C, 896),
    (
        DELETION_MANIFEST_ID,
        "deletion_manifest",
        SHA_D,
        384,
    ),
    (
        DELETION_CATALOG_ID,
        "deletion_catalog",
        SHA_E,
        448,
    ),
)

EXPECTED_RUNTIME_CONSTRAINTS: list[JsonObject] = [
    {
        "operation": "physical_store_not_equal",
        "left": "failure_domain.primary_store.physical_store_id",
        "right": "failure_domain.recovery_store.physical_store_id",
        "identity_basis": "physical_store",
    },
    {
        "operation": "encryption_preflight_verified",
        "medium": "failure_domain.recovery_store",
        "proof": "failure_domain.preflight",
    },
    {
        "operation": "complete_artifact_manifest",
        "expected_ids": "artifact_root.required_artifact_ids",
        "entries": "artifact_root.artifacts",
        "declared_count": "artifact_root.artifact_count",
        "order": "sequence_ascending_contiguous",
        "closure_over": "all_run_referenced_artifacts",
    },
    {
        "operation": "read_back_digest_and_size_equal",
        "archive": "archive",
        "artifact_root": "artifact_root",
        "proof": "copy_verification",
    },
    {
        "operation": "equal",
        "left": "archive.included_outbox_high_water_mark",
        "right": "outbox_high_water_mark",
    },
    {
        "operation": "manifest_published_last_atomically",
        "publication": "publication",
        "method": "atomic_rename",
        "directory_sync_required": True,
    },
    {
        "operation": "restore_compatibility_verified",
        "compatibility": "compatibility_verification",
        "restore": "restore_verification",
    },
    {
        "operation": "deletion_manifest_invalidates_checkpoint",
        "checkpoint_status": "status",
        "invalidation": "invalidation",
        "deletion_control": "deletion_control",
    },
    {
        "operation": "graph_rebuild_from_event_zero",
        "start_event": "restore_verification.graph_rebuild.start_event_id",
        "high_water_mark": "outbox_high_water_mark",
        "proof": "restore_verification.graph_rebuild.semantic_equality_verified",
    },
]

EXPECTED_DATABASE_CONSTRAINTS: list[JsonObject] = [
    {
        "operation": "completed_run_requires_verified_published_checkpoint",
        "run_id": "run_id",
        "checkpoint_id": "checkpoint_id",
        "checkpoint_status": "status",
        "publication_status": "publication.status",
        "verification_status": "verification.status",
        "transition": "checkpointing_to_completed",
        "enforced_by": "security_definer_state_transition",
    }
]


def _parse_rfc3339(value: object) -> datetime | None:
    """Parse an aware RFC 3339-like timestamp, returning None for all bad input."""
    if not isinstance(value, str) or not value or value != value.strip():
        return None
    normalized = f"{value[:-1]}+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _as_object(value: object) -> JsonObject | None:
    if not isinstance(value, dict):
        return None
    return cast(JsonObject, value)


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _non_negative_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _non_blank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _artifact_manifest_is_complete_and_ordered(value: object) -> bool:
    root = _as_object(value)
    if root is None:
        return False
    required = root.get("required_artifact_ids")
    artifacts = root.get("artifacts")
    declared_count = root.get("artifact_count")
    declared_size = root.get("total_size_bytes")
    if (
        not isinstance(required, list)
        or not required
        or not isinstance(artifacts, list)
        or not artifacts
        or not _positive_int(declared_count)
        or not _positive_int(declared_size)
    ):
        return False
    if declared_count != len(required) or declared_count != len(artifacts):
        return False
    if not all(_non_blank(item) for item in required):
        return False

    artifact_ids: list[str] = []
    total_size = 0
    for expected_sequence, raw_artifact in enumerate(artifacts):
        artifact = _as_object(raw_artifact)
        if artifact is None:
            return False
        artifact_id = artifact.get("artifact_id")
        sequence = artifact.get("sequence")
        size_bytes = artifact.get("size_bytes")
        if (
            not _non_blank(artifact_id)
            or not _non_negative_int(sequence)
            or sequence != expected_sequence
            or not _positive_int(size_bytes)
        ):
            return False
        artifact_ids.append(cast(str, artifact_id))
        total_size += cast(int, size_bytes)

    required_ids = cast(list[str], required)
    return (
        len(required_ids) == len(set(required_ids))
        and len(artifact_ids) == len(set(artifact_ids))
        and artifact_ids == required_ids
        and total_size == declared_size
    )


def _physical_stores_are_distinct_and_encrypted(value: object) -> bool:
    domain = _as_object(value)
    if domain is None:
        return False
    primary = _as_object(domain.get("primary_store"))
    recovery = _as_object(domain.get("recovery_store"))
    preflight = _as_object(domain.get("preflight"))
    if primary is None or recovery is None or preflight is None:
        return False
    primary_id = primary.get("physical_store_id")
    recovery_id = recovery.get("physical_store_id")
    encryption = _as_object(recovery.get("encryption"))
    if encryption is None:
        return False
    encryption_id = encryption.get("encryption_id")
    forbidden_ids = {"0", "00000000", "none", "unknown", "unencrypted"}
    return (
        _non_blank(primary_id)
        and _non_blank(recovery_id)
        and primary_id != recovery_id
        and primary.get("identity_basis") in {"os_physical_store_id", "hardware_device_id"}
        and recovery.get("identity_basis") in {"os_physical_store_id", "hardware_device_id"}
        and "path" not in primary
        and "path" not in recovery
        and encryption.get("status") == "verified"
        and _non_blank(encryption_id)
        and cast(str, encryption_id).lower() not in forbidden_ids
        and preflight.get("status") == "verified"
        and preflight.get("physical_store_identity_verified") is True
        and preflight.get("encryption_verified") is True
        and preflight.get("capacity_sufficient") is True
    )


def _copy_proof_matches(
    raw_proof: object,
    *,
    object_id: object,
    digest: object,
    size_bytes: object,
) -> bool:
    proof = _as_object(raw_proof)
    if proof is None:
        return False
    return (
        proof.get("object_id") == object_id
        and proof.get("expected_digest") == digest
        and proof.get("read_back_digest") == digest
        and proof.get("expected_size_bytes") == size_bytes
        and proof.get("read_back_size_bytes") == size_bytes
        and proof.get("result") == "match"
    )


def _read_back_is_complete_and_matching(value: object) -> bool:
    checkpoint = _as_object(value)
    if checkpoint is None:
        return False
    archive = _as_object(checkpoint.get("archive"))
    artifact_root = _as_object(checkpoint.get("artifact_root"))
    verification = _as_object(checkpoint.get("copy_verification"))
    if archive is None or artifact_root is None or verification is None:
        return False
    if not _artifact_manifest_is_complete_and_ordered(artifact_root):
        return False
    if verification.get("status") != "verified":
        return False
    if not _copy_proof_matches(
        verification.get("archive"),
        object_id=archive.get("archive_id"),
        digest=archive.get("digest"),
        size_bytes=archive.get("size_bytes"),
    ):
        return False
    if not _copy_proof_matches(
        verification.get("artifact_root"),
        object_id=artifact_root.get("artifact_root_id"),
        digest=artifact_root.get("root_digest"),
        size_bytes=artifact_root.get("total_size_bytes"),
    ):
        return False

    artifacts = artifact_root.get("artifacts")
    proofs = verification.get("artifacts")
    if not isinstance(artifacts, list) or not isinstance(proofs, list):
        return False
    if len(artifacts) != len(proofs):
        return False
    for raw_artifact, raw_proof in zip(artifacts, proofs, strict=True):
        artifact = _as_object(raw_artifact)
        if artifact is None or not _copy_proof_matches(
            raw_proof,
            object_id=artifact.get("artifact_id"),
            digest=artifact.get("digest"),
            size_bytes=artifact.get("size_bytes"),
        ):
            return False
    return True


def _publication_is_manifest_last(value: object) -> bool:
    publication = _as_object(value)
    if publication is None:
        return False
    manifest_closed = _parse_rfc3339(publication.get("manifest_closed_at"))
    content_synced = _parse_rfc3339(publication.get("content_directory_synced_at"))
    manifest_published = _parse_rfc3339(publication.get("manifest_published_at"))
    directory_synced = _parse_rfc3339(publication.get("manifest_directory_synced_at"))
    content_sequence = publication.get("content_publication_sequence")
    manifest_sequence = publication.get("manifest_publication_sequence")
    if None in {
        manifest_closed,
        content_synced,
        manifest_published,
        directory_synced,
    }:
        return False
    if not _positive_int(content_sequence) or not _positive_int(manifest_sequence):
        return False
    assert manifest_closed is not None
    assert content_synced is not None
    assert manifest_published is not None
    assert directory_synced is not None
    return (
        publication.get("status") == "published"
        and publication.get("method") == "atomic_rename"
        and publication.get("manifest_published_last") is True
        and manifest_closed <= content_synced <= manifest_published <= directory_synced
        and cast(int, manifest_sequence) > cast(int, content_sequence)
    )


def _protocol_timestamps_are_ordered(value: object) -> bool:
    checkpoint = _as_object(value)
    if checkpoint is None:
        return False
    artifact_root = _as_object(checkpoint.get("artifact_root"))
    archive = _as_object(checkpoint.get("archive"))
    copy = _as_object(checkpoint.get("copy_verification"))
    compatibility = _as_object(checkpoint.get("compatibility_verification"))
    restore = _as_object(checkpoint.get("restore_verification"))
    publication = _as_object(checkpoint.get("publication"))
    verification = _as_object(checkpoint.get("verification"))
    if any(
        item is None
        for item in (
            artifact_root,
            archive,
            copy,
            compatibility,
            restore,
            publication,
            verification,
        )
    ):
        return False
    assert artifact_root is not None
    assert archive is not None
    assert copy is not None
    assert compatibility is not None
    assert restore is not None
    assert publication is not None
    assert verification is not None
    timestamps = [
        _parse_rfc3339(artifact_root.get("closed_at")),
        _parse_rfc3339(archive.get("created_at")),
        _parse_rfc3339(publication.get("manifest_staged_at")),
        _parse_rfc3339(copy.get("copy_started_at")),
        _parse_rfc3339(copy.get("copy_completed_at")),
        _parse_rfc3339(copy.get("read_back_verified_at")),
        _parse_rfc3339(compatibility.get("verified_at")),
        _parse_rfc3339(restore.get("verified_at")),
        _parse_rfc3339(verification.get("verified_at")),
        _parse_rfc3339(publication.get("manifest_closed_at")),
        _parse_rfc3339(publication.get("content_directory_synced_at")),
        _parse_rfc3339(publication.get("manifest_published_at")),
        _parse_rfc3339(publication.get("manifest_directory_synced_at")),
        _parse_rfc3339(checkpoint.get("created_at")),
    ]
    if any(timestamp is None for timestamp in timestamps):
        return False
    ordered = cast(list[datetime], timestamps)
    return all(left <= right for left, right in zip(ordered, ordered[1:]))


def _restore_rebuild_is_coherent(value: object) -> bool:
    checkpoint = _as_object(value)
    if checkpoint is None:
        return False
    high_water_mark = checkpoint.get("outbox_high_water_mark")
    run_id = checkpoint.get("run_id")
    archive = _as_object(checkpoint.get("archive"))
    restore = _as_object(checkpoint.get("restore_verification"))
    if (
        archive is None
        or restore is None
        or not _non_blank(run_id)
        or not _non_negative_int(high_water_mark)
    ):
        return False
    graph = _as_object(restore.get("graph_rebuild"))
    if graph is None:
        return False
    return (
        restore.get("status") == "verified"
        and archive.get("included_run_id") == run_id
        and archive.get("included_run_state") == "checkpointing"
        and archive.get("included_outbox_high_water_mark") == high_water_mark
        and restore.get("archive_restore_verified") is True
        and restore.get("artifact_restore_verified") is True
        and restore.get("deletion_catalog_verified") is True
        and restore.get("outbox_position_verified") is True
        and restore.get("fact_evidence_digests_verified") is True
        and graph.get("start_event_id") == 0
        and graph.get("through_event_id") == high_water_mark
        and graph.get("semantic_equality_verified") is True
    )


def _checkpoint_can_back_completed_run(value: object) -> bool:
    checkpoint = _as_object(value)
    if checkpoint is None:
        return False
    verification = _as_object(checkpoint.get("verification"))
    compatibility = _as_object(checkpoint.get("compatibility_verification"))
    if verification is None or compatibility is None:
        return False
    return (
        checkpoint.get("status") == "verified"
        and checkpoint.get("restorable") is True
        and checkpoint.get("invalidation") is None
        and verification.get("status") == "verified"
        and all(
            verification.get(field) is True
            for field in (
                "archive_verified",
                "artifact_manifest_verified",
                "second_medium_verified",
                "read_back_verified",
                "compatibility_verified",
                "restore_verified",
            )
        )
        and compatibility.get("status") == "verified"
        and all(
            compatibility.get(field) is True
            for field in (
                "contract_schema_compatible",
                "database_schema_compatible",
                "migration_set_compatible",
                "run_config_compatible",
                "postgresql_version_compatible",
            )
        )
        and _physical_stores_are_distinct_and_encrypted(checkpoint.get("failure_domain"))
        and _publication_is_manifest_last(checkpoint.get("publication"))
        and _read_back_is_complete_and_matching(checkpoint)
        and _restore_rebuild_is_coherent(checkpoint)
        and _protocol_timestamps_are_ordered(checkpoint)
    )


def _invalidation_is_coherent(value: object) -> bool:
    checkpoint = _as_object(value)
    if checkpoint is None:
        return False
    status = checkpoint.get("status")
    invalidation = checkpoint.get("invalidation")
    if status == "verified":
        return checkpoint.get("restorable") is True and invalidation is None
    if status != "invalidated" or checkpoint.get("restorable") is not False:
        return False
    reason = _as_object(invalidation)
    deletion_control = _as_object(checkpoint.get("deletion_control"))
    if reason is None or deletion_control is None:
        return False
    options = reason.get("next_options")
    if (
        not _non_blank(reason.get("code"))
        or not _non_blank(reason.get("detail"))
        or not isinstance(options, list)
        or not options
        or any(_as_object(option) is None for option in options)
    ):
        return False
    if reason.get("category") == "governed_deletion":
        return reason.get("deletion_manifest_id") == deletion_control.get("deletion_manifest_id")
    return True


def _artifacts() -> list[JsonObject]:
    return [
        {
            "sequence": sequence,
            "artifact_type": artifact_type,
            "artifact_id": artifact_id,
            "digest_algorithm": "sha256",
            "digest": digest,
            "size_bytes": size_bytes,
        }
        for sequence, (artifact_id, artifact_type, digest, size_bytes) in enumerate(ARTIFACT_SPECS)
    ]


def _copy_proof(object_id: str, digest: str, size_bytes: int) -> JsonObject:
    return {
        "object_id": object_id,
        "expected_digest": digest,
        "read_back_digest": digest,
        "expected_size_bytes": size_bytes,
        "read_back_size_bytes": size_bytes,
        "result": "match",
    }


def _typed_invalidation() -> JsonObject:
    return {
        "category": "governed_deletion",
        "code": "EVIDENCE_DELETION_INVALIDATED_CHECKPOINT",
        "detail": "Publish a clean replacement checkpoint before selecting recovery data.",
        "invalidated_at": "2026-09-08T10:13:00Z",
        "deletion_manifest_id": DELETION_MANIFEST_ID,
        "authority_reference": "deletion-audit:60000000-0000-4000-8000-000000000027",
        "next_options": [
            {
                "action": "publish_clean_checkpoint",
                "description": "Create and verify a replacement without prohibited content.",
                "requires_authorization": False,
            }
        ],
    }


def _checkpoint(*, status: str = "verified") -> JsonObject:
    artifacts = _artifacts()
    total_size = sum(cast(int, artifact["size_bytes"]) for artifact in artifacts)
    artifact_root: JsonObject = {
        "artifact_root_id": ARTIFACT_ROOT_ID,
        "storage_semantics": "immutable_content_addressed",
        "digest_algorithm": "sha256",
        "root_digest": SHA_C,
        "artifact_count": len(artifacts),
        "total_size_bytes": total_size,
        "required_artifact_ids": [artifact["artifact_id"] for artifact in artifacts],
        "artifacts": artifacts,
        "closed_at": "2026-09-08T10:01:00Z",
    }
    archive: JsonObject = {
        "archive_id": ARCHIVE_ID,
        "format": "postgresql_custom",
        "media_type": "application/x-postgresql-custom-dump",
        "postgresql_version": "17.6",
        "digest_algorithm": "sha256",
        "digest": SHA_B,
        "size_bytes": 32768,
        "created_at": "2026-09-08T10:02:00Z",
        "included_run_id": RUN_ID,
        "included_run_state": "checkpointing",
        "included_outbox_high_water_mark": 984,
    }
    checkpoint: JsonObject = {
        "schema_version": "1.0.0",
        "checkpoint_id": CHECKPOINT_ID,
        "recovery_manifest_artifact_id": RECOVERY_MANIFEST_ARTIFACT_ID,
        "run_id": RUN_ID,
        "config_hash": SHA_A,
        "run_envelope_schema_version": "1.0.0",
        "database_schema_version": "1.0.0",
        "migration": {
            "migration_set_id": "m1-knowledge-0002",
            "head_revision": "0002_m1_knowledge",
            "digest_algorithm": "sha256",
            "digest": SHA_D,
        },
        "world_clock": {
            "world_clock_id": WORLD_CLOCK_ID,
            "mode": "replay",
            "digest_algorithm": "sha256",
            "digest": SHA_E,
            "as_of": "2026-09-07T23:59:59Z",
        },
        "source_snapshot": {
            "source_snapshot_id": "source-snapshot-2026-09-08",
            "digest_algorithm": "sha256",
            "digest": SHA_F,
        },
        "archive": archive,
        "artifact_root": artifact_root,
        "outbox_high_water_mark": 984,
        "deletion_control": {
            "deletion_manifest_id": DELETION_MANIFEST_ID,
            "deletion_manifest_digest": SHA_D,
            "deletion_catalog_id": DELETION_CATALOG_ID,
            "deletion_catalog_digest": SHA_E,
            "catalog_schema_version": "1.0.0",
        },
        "failure_domain": {
            "covered_failures": [
                "process_or_container_failure",
                "postgresql_or_colima_volume_loss",
                "primary_host_disk_loss",
            ],
            "primary_store": {
                "physical_store_id": "physical-store-primary-nvme-001",
                "identity_basis": "os_physical_store_id",
                "medium_kind": "internal_disk",
            },
            "recovery_store": {
                "physical_store_id": "physical-store-external-usb-009",
                "identity_basis": "hardware_device_id",
                "medium_kind": "external_local_medium",
                "encryption": {
                    "status": "verified",
                    "scheme": "apfs_encrypted",
                    "encryption_id": "encrypted-volume-7F4A9C21",
                },
            },
            "preflight": {
                "status": "verified",
                "checked_at": "2026-09-08T10:00:00Z",
                "physical_store_identity_verified": True,
                "encryption_verified": True,
                "capacity_sufficient": True,
            },
        },
        "copy_verification": {
            "status": "verified",
            "copy_started_at": "2026-09-08T10:04:00Z",
            "copy_completed_at": "2026-09-08T10:05:00Z",
            "read_back_verified_at": "2026-09-08T10:06:00Z",
            "archive": _copy_proof(ARCHIVE_ID, SHA_B, 32768),
            "artifact_root": _copy_proof(ARTIFACT_ROOT_ID, SHA_C, total_size),
            "artifacts": [
                _copy_proof(
                    cast(str, artifact["artifact_id"]),
                    cast(str, artifact["digest"]),
                    cast(int, artifact["size_bytes"]),
                )
                for artifact in artifacts
            ],
        },
        "compatibility_verification": {
            "status": "verified",
            "verified_at": "2026-09-08T10:07:00Z",
            "contract_schema_compatible": True,
            "database_schema_compatible": True,
            "migration_set_compatible": True,
            "run_config_compatible": True,
            "postgresql_version_compatible": True,
        },
        "restore_verification": {
            "status": "verified",
            "verified_at": "2026-09-08T10:08:00Z",
            "archive_restore_verified": True,
            "artifact_restore_verified": True,
            "deletion_catalog_verified": True,
            "outbox_position_verified": True,
            "fact_evidence_digests_verified": True,
            "graph_rebuild": {
                "start_event_id": 0,
                "through_event_id": 984,
                "semantic_equality_verified": True,
            },
        },
        "publication": {
            "status": "published",
            "method": "atomic_rename",
            "manifest_digest_algorithm": "sha256",
            "manifest_digest": SHA_F,
            "manifest_staged_at": "2026-09-08T10:03:00Z",
            "manifest_closed_at": "2026-09-08T10:09:00Z",
            "content_directory_synced_at": "2026-09-08T10:09:30Z",
            "manifest_published_at": "2026-09-08T10:10:00Z",
            "manifest_directory_synced_at": "2026-09-08T10:11:00Z",
            "content_publication_sequence": 1,
            "manifest_publication_sequence": 2,
            "manifest_published_last": True,
        },
        "verification": {
            "status": "verified",
            "verified_at": "2026-09-08T10:08:30Z",
            "archive_verified": True,
            "artifact_manifest_verified": True,
            "second_medium_verified": True,
            "read_back_verified": True,
            "compatibility_verified": True,
            "restore_verified": True,
        },
        "status": status,
        "restorable": status == "verified",
        "invalidation": None if status == "verified" else _typed_invalidation(),
        "created_at": "2026-09-08T10:12:00Z",
    }
    return checkpoint


def _load_schema() -> JsonObject:
    loaded: object = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    schema = _as_object(loaded)
    if schema is None:
        raise AssertionError("CTR-026 schema root must be a JSON object")
    return schema


@pytest.fixture(scope="module")
def schema() -> JsonObject:
    if not SCHEMA_PATH.is_file():
        pytest.skip("CTR-026 schema is not implemented yet")
    return _load_schema()


@pytest.fixture(scope="module")
def validator(schema: JsonObject) -> _SchemaValidator:
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _errors(validator: _SchemaValidator, instance: object) -> list[JsonObject]:
    return [
        {
            "path": list(error.absolute_path),
            "message": error.message,
        }
        for error in validator.iter_errors(instance)
    ]


def _assert_valid(validator: _SchemaValidator, instance: object) -> None:
    assert _errors(validator, instance) == []


def _assert_invalid(validator: _SchemaValidator, instance: object) -> None:
    assert _errors(validator, instance), "malformed CTR-026 payload was accepted"


def _at(payload: JsonObject, path: str) -> JsonObject:
    current: object = payload
    for segment in path.split("."):
        if segment.isdecimal():
            assert isinstance(current, list)
            current = current[int(segment)]
        else:
            assert isinstance(current, dict)
            current = current[segment]
    result = _as_object(current)
    assert result is not None
    return result


def _set(payload: JsonObject, path: str, value: object) -> None:
    segments = path.split(".")
    parent_path = ".".join(segments[:-1])
    parent = _at(payload, parent_path) if parent_path else payload
    parent[segments[-1]] = value


# These helper tests run even while the schema fixture is skipped.  They prevent a
# missing schema from hiding an exception or a permissive cross-field oracle.


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-09-08T10:00:00Z", True),
        ("2026-09-08T12:00:00+02:00", True),
        ("", False),
        ("Z", False),
        ("2026-09-08", False),
        ("2026-99-99T99:99:99Z", False),
        (" 2026-09-08T10:00:00Z", False),
        (None, False),
        (0, False),
        ([], False),
        ({}, False),
    ],
)
def test_ctr_026_rfc3339_helper_is_total(value: object, expected: bool) -> None:
    assert (_parse_rfc3339(value) is not None) is expected


@pytest.mark.parametrize("value", [True, False, 1.5, "1", None, [], {}])
def test_ctr_026_integer_helpers_reject_wrong_types(value: object) -> None:
    assert not _positive_int(value)
    assert not _non_negative_int(value)


def test_ctr_026_integer_helpers_cover_zero_and_positive_edges() -> None:
    assert not _positive_int(0)
    assert _positive_int(1)
    assert not _non_negative_int(-1)
    assert _non_negative_int(0)


@pytest.mark.parametrize("value", [None, 0, "manifest", [], {}, {"artifacts": []}])
def test_ctr_026_manifest_helper_rejects_empty_wrong_or_malformed_input(
    value: object,
) -> None:
    assert not _artifact_manifest_is_complete_and_ordered(value)


def test_ctr_026_manifest_helper_accepts_complete_ordered_manifest() -> None:
    assert _artifact_manifest_is_complete_and_ordered(_checkpoint()["artifact_root"])


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_required_id",
        "missing_artifact",
        "duplicate_required_id",
        "duplicate_artifact_id",
        "unordered_sequence",
        "wrong_declared_count",
        "wrong_total_size",
        "fractional_sequence",
        "boolean_size",
    ],
)
def test_ctr_026_manifest_helper_rejects_incomplete_duplicate_or_unordered_data(
    mutation: str,
) -> None:
    root = deepcopy(_checkpoint()["artifact_root"])
    assert isinstance(root, dict)
    required = root["required_artifact_ids"]
    artifacts = root["artifacts"]
    assert isinstance(required, list)
    assert isinstance(artifacts, list)
    if mutation == "missing_required_id":
        required.pop()
    elif mutation == "missing_artifact":
        artifacts.pop()
    elif mutation == "duplicate_required_id":
        required[-1] = required[0]
    elif mutation == "duplicate_artifact_id":
        assert isinstance(artifacts[-1], dict)
        assert isinstance(artifacts[0], dict)
        artifacts[-1]["artifact_id"] = artifacts[0]["artifact_id"]
    elif mutation == "unordered_sequence":
        assert isinstance(artifacts[1], dict)
        artifacts[1]["sequence"] = 9
    elif mutation == "wrong_declared_count":
        root["artifact_count"] = len(artifacts) + 1
    elif mutation == "wrong_total_size":
        root["total_size_bytes"] = cast(int, root["total_size_bytes"]) + 1
    elif mutation == "fractional_sequence":
        assert isinstance(artifacts[0], dict)
        artifacts[0]["sequence"] = 0.5
    else:
        assert isinstance(artifacts[0], dict)
        artifacts[0]["size_bytes"] = True
    assert not _artifact_manifest_is_complete_and_ordered(root)


@pytest.mark.parametrize("value", [None, 0, "medium", [], {}, {"primary_store": {}}])
def test_ctr_026_medium_helper_rejects_empty_wrong_or_malformed_input(
    value: object,
) -> None:
    assert not _physical_stores_are_distinct_and_encrypted(value)


def test_ctr_026_medium_helper_accepts_distinct_encrypted_physical_media() -> None:
    assert _physical_stores_are_distinct_and_encrypted(_checkpoint()["failure_domain"])


@pytest.mark.parametrize(
    "mutation",
    [
        "same_medium",
        "path_identity",
        "path_claim",
        "unencrypted",
        "sentinel_encryption_id",
        "failed_preflight",
    ],
)
def test_ctr_026_medium_helper_rejects_same_disk_path_only_or_unverified_claims(
    mutation: str,
) -> None:
    domain = deepcopy(_checkpoint()["failure_domain"])
    assert isinstance(domain, dict)
    primary = _as_object(domain["primary_store"])
    recovery = _as_object(domain["recovery_store"])
    preflight = _as_object(domain["preflight"])
    assert primary is not None and recovery is not None and preflight is not None
    encryption = _as_object(recovery["encryption"])
    assert encryption is not None
    if mutation == "same_medium":
        recovery["physical_store_id"] = primary["physical_store_id"]
    elif mutation == "path_identity":
        recovery["identity_basis"] = "filesystem_path"
    elif mutation == "path_claim":
        recovery["path"] = "/Volumes/backup"
    elif mutation == "unencrypted":
        encryption["status"] = "unverified"
    elif mutation == "sentinel_encryption_id":
        encryption["encryption_id"] = "00000000"
    else:
        preflight["physical_store_identity_verified"] = False
    assert not _physical_stores_are_distinct_and_encrypted(domain)


@pytest.mark.parametrize("value", [None, 0, "proof", [], {}, {"archive": {}}])
def test_ctr_026_read_back_helper_rejects_empty_wrong_or_malformed_input(
    value: object,
) -> None:
    assert not _read_back_is_complete_and_matching(value)


def test_ctr_026_read_back_helper_accepts_complete_matching_copy() -> None:
    assert _read_back_is_complete_and_matching(_checkpoint())


@pytest.mark.parametrize(
    "mutation",
    [
        "archive_digest",
        "archive_size",
        "root_digest",
        "missing_artifact",
        "artifact_digest",
        "artifact_size",
        "wrong_object_id",
    ],
)
def test_ctr_026_read_back_helper_rejects_mismatch_or_missing_proof(
    mutation: str,
) -> None:
    checkpoint = _checkpoint()
    copy = _as_object(checkpoint["copy_verification"])
    assert copy is not None
    archive = _as_object(copy["archive"])
    root = _as_object(copy["artifact_root"])
    proofs = copy["artifacts"]
    assert archive is not None and root is not None and isinstance(proofs, list)
    if mutation == "archive_digest":
        archive["read_back_digest"] = SHA_A
    elif mutation == "archive_size":
        archive["read_back_size_bytes"] = 1
    elif mutation == "root_digest":
        root["read_back_digest"] = SHA_A
    elif mutation == "missing_artifact":
        proofs.pop()
    else:
        proof = _as_object(proofs[0])
        assert proof is not None
        if mutation == "artifact_digest":
            proof["read_back_digest"] = SHA_F
        elif mutation == "artifact_size":
            proof["read_back_size_bytes"] = 0
        else:
            proof["object_id"] = ARCHIVE_ID
    assert not _read_back_is_complete_and_matching(checkpoint)


@pytest.mark.parametrize("value", [None, 0, "publication", [], {}, {"status": "published"}])
def test_ctr_026_publication_helper_rejects_empty_wrong_or_malformed_input(
    value: object,
) -> None:
    assert not _publication_is_manifest_last(value)


def test_ctr_026_publication_helper_accepts_atomic_manifest_last_order() -> None:
    assert _publication_is_manifest_last(_checkpoint()["publication"])


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("method", "copy"),
        ("manifest_published_last", False),
        ("manifest_publication_sequence", 1),
        ("manifest_publication_sequence", 0),
        ("manifest_publication_sequence", 1.5),
        ("manifest_published_at", "2026-09-08T10:08:00Z"),
        ("manifest_directory_synced_at", "2026-09-08T10:09:00Z"),
        ("manifest_closed_at", ""),
    ],
)
def test_ctr_026_publication_helper_rejects_non_atomic_or_unordered_proof(
    field: str, value: object
) -> None:
    publication = deepcopy(_checkpoint()["publication"])
    assert isinstance(publication, dict)
    publication[field] = value
    assert not _publication_is_manifest_last(publication)


@pytest.mark.parametrize("value", [None, 0, "checkpoint", [], {}, {"archive": {}}])
def test_ctr_026_protocol_clock_helper_rejects_empty_wrong_or_malformed_input(
    value: object,
) -> None:
    assert not _protocol_timestamps_are_ordered(value)


def test_ctr_026_protocol_clock_helper_accepts_exact_boundary_order() -> None:
    checkpoint = _checkpoint()
    publication = _as_object(checkpoint["publication"])
    assert publication is not None
    publication["content_directory_synced_at"] = publication["manifest_closed_at"]
    assert _protocol_timestamps_are_ordered(checkpoint)


def test_ctr_026_protocol_clock_helper_rejects_reversed_or_malformed_time() -> None:
    reversed_checkpoint = _checkpoint()
    archive = _as_object(reversed_checkpoint["archive"])
    assert archive is not None
    archive["created_at"] = "2026-09-08T09:59:00Z"
    assert not _protocol_timestamps_are_ordered(reversed_checkpoint)

    malformed_checkpoint = _checkpoint()
    copy = _as_object(malformed_checkpoint["copy_verification"])
    assert copy is not None
    copy["copy_started_at"] = []
    assert not _protocol_timestamps_are_ordered(malformed_checkpoint)


@pytest.mark.parametrize("value", [None, 0, "restore", [], {}, {"outbox_high_water_mark": 1}])
def test_ctr_026_restore_helper_rejects_empty_wrong_or_malformed_input(
    value: object,
) -> None:
    assert not _restore_rebuild_is_coherent(value)


def test_ctr_026_restore_helper_accepts_event_zero_through_high_water_mark() -> None:
    assert _restore_rebuild_is_coherent(_checkpoint())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("start_event_id", 1),
        ("through_event_id", 983),
        ("through_event_id", "984"),
        ("semantic_equality_verified", False),
    ],
)
def test_ctr_026_restore_helper_rejects_nonzero_incomplete_or_false_rebuild(
    field: str, value: object
) -> None:
    checkpoint = _checkpoint()
    restore = _as_object(checkpoint["restore_verification"])
    assert restore is not None
    graph = _as_object(restore["graph_rebuild"])
    assert graph is not None
    graph[field] = value
    assert not _restore_rebuild_is_coherent(checkpoint)


@pytest.mark.parametrize("value", [None, 0, "checkpoint", [], {}, {"status": "verified"}])
def test_ctr_026_completed_link_helper_rejects_empty_wrong_or_malformed_input(
    value: object,
) -> None:
    assert not _checkpoint_can_back_completed_run(value)


def test_ctr_026_completed_link_helper_accepts_only_fully_verified_checkpoint() -> None:
    assert _checkpoint_can_back_completed_run(_checkpoint())


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("status", "invalidated"),
        ("restorable", False),
        ("verification.status", "pending"),
        ("verification.archive_verified", False),
        ("archive.included_run_id", CHECKPOINT_ID),
        ("archive.included_outbox_high_water_mark", 983),
        ("publication.manifest_published_last", False),
        ("copy_verification.status", "failed"),
        ("restore_verification.graph_rebuild.start_event_id", 1),
    ],
)
def test_ctr_026_completed_link_helper_fails_closed(path: str, value: object) -> None:
    checkpoint = _checkpoint()
    _set(checkpoint, path, value)
    assert not _checkpoint_can_back_completed_run(checkpoint)


@pytest.mark.parametrize("value", [None, 0, "invalid", [], {}, {"status": "invalidated"}])
def test_ctr_026_invalidation_helper_rejects_empty_wrong_or_malformed_input(
    value: object,
) -> None:
    assert not _invalidation_is_coherent(value)


def test_ctr_026_invalidation_helper_accepts_verified_and_typed_invalidated_states() -> None:
    assert _invalidation_is_coherent(_checkpoint())
    assert _invalidation_is_coherent(_checkpoint(status="invalidated"))


@pytest.mark.parametrize(
    "mutation",
    [
        "restorable",
        "excuse_string",
        "blank_code",
        "empty_options",
        "wrong_deletion_manifest",
        "raw_option",
    ],
)
def test_ctr_026_invalidation_helper_rejects_contradictory_or_excuse_states(
    mutation: str,
) -> None:
    checkpoint = _checkpoint(status="invalidated")
    invalidation = _as_object(checkpoint["invalidation"])
    assert invalidation is not None
    if mutation == "restorable":
        checkpoint["restorable"] = True
    elif mutation == "excuse_string":
        checkpoint["invalidation"] = "backup broke"
    elif mutation == "blank_code":
        invalidation["code"] = ""
    elif mutation == "empty_options":
        invalidation["next_options"] = []
    elif mutation == "wrong_deletion_manifest":
        invalidation["deletion_manifest_id"] = CHECKPOINT_ID
    else:
        invalidation["next_options"] = ["try again"]
    assert not _invalidation_is_coherent(checkpoint)


def test_ctr_026_registered_schema_exists() -> None:
    assert SCHEMA_PATH.is_file(), (
        "CTR-026 requires contracts/schema/recovery_checkpoint.schema.json; "
        "the recovery checkpoint contract has not been implemented"
    )


def test_ctr_026_schema_is_closed_draft_2020_12(schema: JsonObject) -> None:
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == ("https://nodetrust.local/schema/recovery_checkpoint.schema.json")
    assert schema["title"] == "RecoveryCheckpoint"
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    Draft202012Validator.check_schema(schema)


def test_ctr_026_schema_requires_completed_run_projection_identity_and_clock(
    schema: JsonObject,
) -> None:
    required = schema.get("required")
    properties = _as_object(schema.get("properties"))
    definitions = _as_object(schema.get("$defs"))
    assert isinstance(required, list) and properties is not None and definitions is not None

    missing_root_fields = {
        field
        for field in ("recovery_manifest_artifact_id",)
        if field not in required or field not in properties
    }
    world_clock = _as_object(definitions.get("worldClock"))
    assert world_clock is not None
    world_clock_required = world_clock.get("required")
    world_clock_properties = _as_object(world_clock.get("properties"))
    assert isinstance(world_clock_required, list) and world_clock_properties is not None
    missing_clock_fields = {
        field
        for field in ("as_of",)
        if field not in world_clock_required or field not in world_clock_properties
    }

    assert not missing_root_fields and not missing_clock_fields, (
        "CTR-026 must retain every value needed by the completed-run projection; "
        f"missing root fields={sorted(missing_root_fields)!r}, "
        f"missing world_clock fields={sorted(missing_clock_fields)!r}"
    )


def test_ctr_026_schema_declares_exact_runtime_and_database_boundaries(
    schema: JsonObject,
) -> None:
    assert schema.get("x-nodetrust-runtime-constraints") == EXPECTED_RUNTIME_CONSTRAINTS
    assert schema.get("x-nodetrust-database-constraints") == EXPECTED_DATABASE_CONSTRAINTS


@pytest.mark.parametrize("status", ["verified", "invalidated"])
def test_ctr_026_accepts_complete_published_checkpoint_states(
    validator: _SchemaValidator, status: str
) -> None:
    _assert_valid(validator, _checkpoint(status=status))


@pytest.mark.parametrize(
    "path",
    ["recovery_manifest_artifact_id", "world_clock.as_of"],
)
def test_ctr_026_rejects_missing_completed_run_projection_value(
    validator: _SchemaValidator,
    path: str,
) -> None:
    checkpoint = _checkpoint()
    schema = _load_schema()
    properties = _as_object(schema.get("properties"))
    definitions = _as_object(schema.get("$defs"))
    assert properties is not None and definitions is not None
    world_clock = _as_object(definitions.get("worldClock"))
    assert world_clock is not None
    world_clock_properties = _as_object(world_clock.get("properties"))
    assert world_clock_properties is not None

    # Keep the negative specimen otherwise valid against both the RED schema
    # and the intended schema, so an unrelated newly introduced field cannot
    # make the missing-field assertion pass vacuously.
    if "recovery_manifest_artifact_id" not in properties:
        checkpoint.pop("recovery_manifest_artifact_id")
    if "as_of" not in world_clock_properties:
        _at(checkpoint, "world_clock").pop("as_of")

    segments = path.split(".")
    parent_path = ".".join(segments[:-1])
    parent = _at(checkpoint, parent_path) if parent_path else checkpoint
    parent.pop(segments[-1], None)
    _assert_invalid(validator, checkpoint)


def test_ctr_026_rejects_archive_and_checkpoint_high_water_mismatch() -> None:
    checkpoint = _checkpoint()
    assert _restore_rebuild_is_coherent(checkpoint)

    _set(checkpoint, "archive.included_outbox_high_water_mark", 983)

    assert not _restore_rebuild_is_coherent(checkpoint)
    runtime_constraints = _load_schema().get("x-nodetrust-runtime-constraints")
    assert isinstance(runtime_constraints, list)
    assert {
        "operation": "equal",
        "left": "archive.included_outbox_high_water_mark",
        "right": "outbox_high_water_mark",
    } in runtime_constraints


@pytest.mark.parametrize(
    "field",
    [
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
    ],
)
def test_ctr_026_requires_every_checkpoint_component(
    validator: _SchemaValidator, field: str
) -> None:
    checkpoint = _checkpoint()
    del checkpoint[field]
    _assert_invalid(validator, checkpoint)


@pytest.mark.parametrize(
    ("path", "field"),
    [
        ("migration", "migration_set_id"),
        ("migration", "head_revision"),
        ("migration", "digest"),
        ("world_clock", "world_clock_id"),
        ("world_clock", "mode"),
        ("world_clock", "digest"),
        ("world_clock", "as_of"),
        ("source_snapshot", "source_snapshot_id"),
        ("source_snapshot", "digest"),
        ("archive", "archive_id"),
        ("archive", "format"),
        ("archive", "digest"),
        ("archive", "size_bytes"),
        ("artifact_root", "artifact_root_id"),
        ("artifact_root", "root_digest"),
        ("artifact_root", "required_artifact_ids"),
        ("artifact_root", "artifacts"),
        ("failure_domain", "covered_failures"),
        ("failure_domain", "primary_store"),
        ("failure_domain", "recovery_store"),
        ("failure_domain", "preflight"),
        ("copy_verification", "archive"),
        ("copy_verification", "artifact_root"),
        ("copy_verification", "artifacts"),
        ("restore_verification", "graph_rebuild"),
        ("publication", "manifest_published_at"),
        ("publication", "manifest_directory_synced_at"),
        ("verification", "verified_at"),
    ],
)
def test_ctr_026_requires_nested_recovery_proof_fields(
    validator: _SchemaValidator, path: str, field: str
) -> None:
    checkpoint = _checkpoint()
    del _at(checkpoint, path)[field]
    _assert_invalid(validator, checkpoint)


@pytest.mark.parametrize(
    "path",
    [
        "",
        "migration",
        "world_clock",
        "source_snapshot",
        "archive",
        "artifact_root",
        "artifact_root.artifacts.0",
        "deletion_control",
        "failure_domain",
        "failure_domain.primary_store",
        "failure_domain.recovery_store",
        "failure_domain.recovery_store.encryption",
        "failure_domain.preflight",
        "copy_verification",
        "copy_verification.archive",
        "copy_verification.artifact_root",
        "copy_verification.artifacts.0",
        "compatibility_verification",
        "restore_verification",
        "restore_verification.graph_rebuild",
        "publication",
        "verification",
    ],
)
def test_ctr_026_closes_root_and_every_nested_object(
    validator: _SchemaValidator, path: str
) -> None:
    checkpoint = _checkpoint()
    target = _at(checkpoint, path) if path else checkpoint
    target["unexpected"] = "not part of CTR-026"
    _assert_invalid(validator, checkpoint)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("schema_version", "1"),
        ("checkpoint_id", "checkpoint-26"),
        ("recovery_manifest_artifact_id", "manifest-artifact"),
        ("run_id", "run-24"),
        ("config_hash", "abc"),
        ("run_envelope_schema_version", "latest"),
        ("database_schema_version", "v1"),
        ("migration.migration_set_id", ""),
        ("migration.head_revision", "   "),
        ("migration.digest", "0" * 63),
        ("world_clock.world_clock_id", "clock-latest"),
        ("world_clock.mode", "wall_clock_fallback"),
        ("world_clock.digest", "ABC" * 21 + "A"),
        ("world_clock.as_of", "2026-09-07"),
        ("source_snapshot.source_snapshot_id", ""),
        ("source_snapshot.digest", "not-a-digest"),
        ("archive.archive_id", "archive"),
        ("archive.digest", "f" * 65),
        ("deletion_control.deletion_manifest_id", "manifest"),
        ("deletion_control.deletion_catalog_id", "catalog"),
        ("verification.verified_at", "not-a-time"),
        ("created_at", "2026-09-08"),
    ],
)
def test_ctr_026_rejects_blank_or_malformed_identifiers_versions_and_times(
    validator: _SchemaValidator, path: str, value: object
) -> None:
    checkpoint = _checkpoint()
    _set(checkpoint, path, value)
    _assert_invalid(validator, checkpoint)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("archive.format", "plain_sql"),
        ("archive.media_type", "application/sql"),
        ("archive.digest_algorithm", "md5"),
        ("archive.size_bytes", 0),
        ("archive.size_bytes", -1),
        ("archive.size_bytes", 1.5),
        ("archive.size_bytes", True),
        ("archive.included_run_state", "completed"),
        ("outbox_high_water_mark", -1),
        ("outbox_high_water_mark", 1.5),
        ("outbox_high_water_mark", True),
    ],
)
def test_ctr_026_rejects_non_custom_archive_or_bad_high_water_mark(
    validator: _SchemaValidator, path: str, value: object
) -> None:
    checkpoint = _checkpoint()
    _set(checkpoint, path, value)
    _assert_invalid(validator, checkpoint)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("artifact_root.storage_semantics", "mutable_directory"),
        ("artifact_root.artifact_count", 0),
        ("artifact_root.total_size_bytes", 0),
        ("artifact_root.artifacts.0.sequence", -1),
        ("artifact_root.artifacts.0.sequence", 0.5),
        ("artifact_root.artifacts.0.artifact_type", "temporary_file"),
        ("artifact_root.artifacts.0.artifact_id", "artifact"),
        ("artifact_root.artifacts.0.digest_algorithm", "sha1"),
        ("artifact_root.artifacts.0.digest", ""),
        ("artifact_root.artifacts.0.size_bytes", 0),
        ("artifact_root.artifacts.0.size_bytes", 1.5),
    ],
)
def test_ctr_026_rejects_mutable_malformed_or_untyped_artifact_entries(
    validator: _SchemaValidator, path: str, value: object
) -> None:
    checkpoint = _checkpoint()
    _set(checkpoint, path, value)
    _assert_invalid(validator, checkpoint)


def test_ctr_026_rejects_exact_duplicate_artifact_entries(
    validator: _SchemaValidator,
) -> None:
    checkpoint = _checkpoint()
    root = _as_object(checkpoint["artifact_root"])
    assert root is not None
    artifacts = root["artifacts"]
    assert isinstance(artifacts, list)
    artifacts.append(deepcopy(artifacts[0]))
    _assert_invalid(validator, checkpoint)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("failure_domain.covered_failures", ["process_or_container_failure"]),
        (
            "failure_domain.covered_failures",
            [
                "process_or_container_failure",
                "postgresql_or_colima_volume_loss",
                "same_disk_path_loss",
            ],
        ),
        ("failure_domain.primary_store.identity_basis", "filesystem_path"),
        ("failure_domain.recovery_store.identity_basis", "mount_name"),
        ("failure_domain.recovery_store.medium_kind", "container_volume"),
        ("failure_domain.recovery_store.encryption.status", "unverified"),
        ("failure_domain.recovery_store.encryption.scheme", "none"),
        ("failure_domain.recovery_store.encryption.encryption_id", "00000000"),
        ("failure_domain.recovery_store.encryption.encryption_id", "none"),
        ("failure_domain.recovery_store.encryption.encryption_id", "unknown"),
        ("failure_domain.preflight.status", "assumed"),
        ("failure_domain.preflight.physical_store_identity_verified", False),
        ("failure_domain.preflight.encryption_verified", False),
        ("failure_domain.preflight.capacity_sufficient", False),
    ],
)
def test_ctr_026_rejects_uncovered_path_only_or_unverified_recovery_media(
    validator: _SchemaValidator, path: str, value: object
) -> None:
    checkpoint = _checkpoint()
    _set(checkpoint, path, value)
    _assert_invalid(validator, checkpoint)


@pytest.mark.parametrize(
    ("path", "field", "value"),
    [
        ("failure_domain.primary_store", "path", "/var/lib/postgresql"),
        ("failure_domain.recovery_store", "path", "/Volumes/recovery"),
        ("failure_domain.recovery_store", "mount_name", "recovery"),
        ("failure_domain.recovery_store.encryption", "key", "secret"),
        ("failure_domain.recovery_store.encryption", "key_reference", "env:KEY"),
    ],
)
def test_ctr_026_rejects_path_only_and_secret_bearing_medium_claims(
    validator: _SchemaValidator, path: str, field: str, value: object
) -> None:
    checkpoint = _checkpoint()
    _at(checkpoint, path)[field] = value
    _assert_invalid(validator, checkpoint)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("copy_verification.status", "assumed"),
        ("copy_verification.archive.result", "mismatch"),
        ("copy_verification.archive.read_back_digest", ""),
        ("copy_verification.archive.read_back_size_bytes", 0),
        ("copy_verification.artifact_root.result", "unchecked"),
        ("copy_verification.artifacts.0.result", False),
        ("copy_verification.artifacts.0.read_back_size_bytes", -1),
    ],
)
def test_ctr_026_rejects_unverifiable_or_malformed_read_back_records(
    validator: _SchemaValidator, path: str, value: object
) -> None:
    checkpoint = _checkpoint()
    _set(checkpoint, path, value)
    _assert_invalid(validator, checkpoint)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("compatibility_verification.status", "pending"),
        ("compatibility_verification.contract_schema_compatible", False),
        ("compatibility_verification.database_schema_compatible", False),
        ("compatibility_verification.migration_set_compatible", False),
        ("compatibility_verification.run_config_compatible", False),
        ("compatibility_verification.postgresql_version_compatible", False),
        ("restore_verification.status", "unverified"),
        ("restore_verification.archive_restore_verified", False),
        ("restore_verification.artifact_restore_verified", False),
        ("restore_verification.deletion_catalog_verified", False),
        ("restore_verification.outbox_position_verified", False),
        ("restore_verification.fact_evidence_digests_verified", False),
        ("restore_verification.graph_rebuild.start_event_id", 1),
        ("restore_verification.graph_rebuild.semantic_equality_verified", False),
    ],
)
def test_ctr_026_rejects_false_compatibility_restore_or_graph_proof(
    validator: _SchemaValidator, path: str, value: object
) -> None:
    checkpoint = _checkpoint()
    _set(checkpoint, path, value)
    _assert_invalid(validator, checkpoint)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("publication.status", "staged"),
        ("publication.method", "copy_then_delete"),
        ("publication.manifest_digest_algorithm", "sha1"),
        ("publication.manifest_published_last", False),
        ("publication.content_publication_sequence", 0),
        ("publication.manifest_publication_sequence", 0),
        ("publication.manifest_publication_sequence", 1.5),
        ("verification.status", "pending"),
        ("verification.archive_verified", False),
        ("verification.artifact_manifest_verified", False),
        ("verification.second_medium_verified", False),
        ("verification.read_back_verified", False),
        ("verification.compatibility_verified", False),
        ("verification.restore_verified", False),
    ],
)
def test_ctr_026_rejects_unpublished_unverified_or_false_completed_proof(
    validator: _SchemaValidator, path: str, value: object
) -> None:
    checkpoint = _checkpoint()
    _set(checkpoint, path, value)
    _assert_invalid(validator, checkpoint)


@pytest.mark.parametrize("status", ["draft", "failed", "complete", "unknown", ""])
def test_ctr_026_rejects_unknown_checkpoint_status(
    validator: _SchemaValidator, status: str
) -> None:
    checkpoint = _checkpoint()
    checkpoint["status"] = status
    _assert_invalid(validator, checkpoint)


@pytest.mark.parametrize(
    "mutation",
    [
        "verified_with_reason",
        "verified_not_restorable",
        "invalidated_without_reason",
        "invalidated_restorable",
        "excuse_string",
        "unknown_category",
        "blank_code",
        "blank_detail",
        "missing_deletion_manifest",
        "empty_options",
        "raw_option",
        "unknown_action",
    ],
)
def test_ctr_026_rejects_incoherent_or_non_actionable_invalidation(
    validator: _SchemaValidator, mutation: str
) -> None:
    checkpoint = (
        _checkpoint() if mutation.startswith("verified_") else _checkpoint(status="invalidated")
    )
    if mutation == "verified_with_reason":
        checkpoint["invalidation"] = _typed_invalidation()
    elif mutation == "verified_not_restorable":
        checkpoint["restorable"] = False
    elif mutation == "invalidated_without_reason":
        checkpoint["invalidation"] = None
    elif mutation == "invalidated_restorable":
        checkpoint["restorable"] = True
    elif mutation == "excuse_string":
        checkpoint["invalidation"] = "the disk failed"
    else:
        invalidation = _as_object(checkpoint["invalidation"])
        assert invalidation is not None
        if mutation == "unknown_category":
            invalidation["category"] = "miscellaneous"
        elif mutation == "blank_code":
            invalidation["code"] = ""
        elif mutation == "blank_detail":
            invalidation["detail"] = "   "
        elif mutation == "missing_deletion_manifest":
            del invalidation["deletion_manifest_id"]
        elif mutation == "empty_options":
            invalidation["next_options"] = []
        elif mutation == "raw_option":
            invalidation["next_options"] = ["try again"]
        else:
            options = invalidation["next_options"]
            assert isinstance(options, list)
            option = _as_object(options[0])
            assert option is not None
            option["action"] = "make_it_work"
    _assert_invalid(validator, checkpoint)


def test_ctr_026_closes_typed_invalidation_and_next_option(
    validator: _SchemaValidator,
) -> None:
    for path in ("invalidation", "invalidation.next_options.0"):
        checkpoint = _checkpoint(status="invalidated")
        _at(checkpoint, path)["unexpected"] = True
        _assert_invalid(validator, checkpoint)
