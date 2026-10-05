"""CTR-024/CTR-026/CTR-034 completed-run projection acceptance tests.

These tests exercise the public API role and the same ``SECURITY DEFINER`` completion
transition used in production.  A database row saying ``completed`` is deliberately
insufficient: the exact immutable recovery checkpoint must prove that the run can be
restored before either completed-only read model becomes visible.
"""

from __future__ import annotations

import copy
import hashlib
import importlib
import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid5

import psycopg
import pytest
from psycopg import Connection
from psycopg.types.json import Jsonb

JsonObject = dict[str, Any]

storage = importlib.import_module("nodetrust_storage")
generated = importlib.import_module("nodetrust_contracts")
orchestration = importlib.import_module("nodetrust_orchestration")

read_fixture = cast(
    "_ReadFixture",
    importlib.import_module("packages.storage.tests.integration.test_m1_read_models"),
)

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"
COMPLETED_AT = "2026-07-08T09:31:00Z"
CHECKPOINT_CREATED_AT = "2026-07-08T09:30:10Z"
WORLD_CLOCK_AS_OF = "2026-07-08T09:30:00Z"
RECOVERY_MANIFEST_ID = uuid5(NAMESPACE_URL, "T275 recovery manifest")


class _GeneratedInstance(Protocol):
    def model_dump(self, *, mode: str, by_alias: bool) -> dict[str, object]: ...


class _GeneratedModel(Protocol):
    model_fields: ClassVar[Mapping[str, object]]

    def model_validate(
        self, value: object, *, from_attributes: bool = False
    ) -> _GeneratedInstance: ...


class _RunStatus(Protocol):
    state: str
    completed_at: datetime | None
    checkpoint_id: UUID | None
    verification_state: str | None


class _OutboxRecord(Protocol):
    position: int


class _StorageSurface(Protocol):
    def apply_migrations(self, connection: Connection[Any]) -> object: ...

    def commit_claimset(
        self, connection: Connection[Any], commit_batch: JsonObject
    ) -> JsonObject: ...

    def get_run_status(self, connection: Connection[Any], run_id: UUID) -> _RunStatus | None: ...

    def get_completed_run_envelope(
        self, connection: Connection[Any], run_id: UUID
    ) -> object | None: ...

    def get_citation_chain(
        self,
        connection: Connection[Any],
        fact_id: UUID,
        *,
        version_no: int,
    ) -> object | None: ...

    def get_citation_content(
        self,
        connection: Connection[Any],
        fact_id: UUID,
        *,
        version_no: int,
        evidence_id: UUID,
    ) -> object | None: ...

    def list_outbox_events(
        self,
        connection: Connection[Any],
        *,
        after_position: int,
        limit: int,
        include_projected: bool,
    ) -> Sequence[_OutboxRecord]: ...


class _ReadFixture(Protocol):
    ACCEPTED_EVIDENCE_ID: UUID
    CHECKED_SOURCE_ID: UUID
    DOCUMENT_VERSION_ID: UUID
    FACT_ID: UUID
    RECORDED_AT: datetime
    REJECTED_EVIDENCE_ID: UUID
    RUN_ID: UUID
    SOURCE_TEXT: str

    def _commit_batch(self) -> JsonObject: ...

    def _isolated_database(self, surface: object) -> AbstractContextManager[str]: ...

    def _role_connection(
        self, database_url: str, role: str
    ) -> AbstractContextManager[Connection[Any]]: ...


@dataclass(frozen=True, slots=True)
class _Scenario:
    database_url: str
    checkpoint: JsonObject
    expected_envelope: JsonObject


def _basic_surface() -> _StorageSurface:
    required = (
        "apply_migrations",
        "commit_claimset",
        "get_run_status",
        "get_citation_chain",
        "list_outbox_events",
    )
    missing = [name for name in required if not callable(getattr(storage, name, None))]
    assert not missing, "the prerequisite public storage surface is missing: " + ", ".join(missing)
    return cast(_StorageSurface, storage)


def _completed_surface() -> _StorageSurface:
    surface = _basic_surface()
    assert callable(getattr(storage, "get_completed_run_envelope", None)), (
        "T276 must expose get_completed_run_envelope as the public, completed-only "
        "RunEnvelope reader"
    )
    return surface


def _citation_content_surface() -> _StorageSurface:
    surface = _basic_surface()
    assert callable(getattr(storage, "get_citation_content", None)), (
        "T353 requires the public, provenance-scoped get_citation_content reader"
    )
    return surface


def _model(name: str) -> _GeneratedModel:
    model = getattr(generated, name, None)
    assert isinstance(model, type), f"generated contract model {name} is missing"
    return cast(_GeneratedModel, model)


def _validated_payload(name: str, value: object) -> dict[str, object]:
    try:
        instance = _model(name).model_validate(value, from_attributes=True)
    except Exception as error:
        pytest.fail(f"public projection is not the exact generated {name} contract: {error}")
    return instance.model_dump(mode="json", by_alias=True)


def _canonical(value: object) -> bytes:
    canonicalize = cast(Callable[[object], bytes], getattr(orchestration, "canonicalize_rfc8785"))
    return canonicalize(value)


def _digest(value: object) -> str:
    if isinstance(value, bytes):
        payload = value
    elif isinstance(value, str):
        payload = value.encode()
    else:
        payload = _canonical(value)
    return hashlib.sha256(payload).hexdigest()


def _closed_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def _artifact_reference(
    *, artifact_type: str, artifact_id: UUID, digest: str, size_bytes: int
) -> JsonObject:
    return {
        "artifact_type": artifact_type,
        "artifact_id": str(artifact_id),
        "digest_algorithm": "sha256",
        "digest": digest,
        "size_bytes": size_bytes,
    }


def _commit_batch_with_distinct_claim_evidence() -> JsonObject:
    batch = copy.deepcopy(read_fixture._commit_batch())
    signed = cast(JsonObject, batch["signed_claimset"])
    payload = cast(JsonObject, signed["payload"])
    claims = cast(list[JsonObject], payload["claims"])
    accepted_evidence = cast(list[str], claims[0]["evidence_ids"])
    accepted_evidence.append(str(read_fixture.REJECTED_EVIDENCE_ID))

    payload_bytes = _closed_json(payload)
    payload_digest = _digest(payload_bytes)
    envelope = cast(JsonObject, signed["envelope"])
    protected = cast(JsonObject, envelope["protected"])
    protected["payload_digest"] = f"sha256:{payload_digest}"
    protected["payload_size"] = len(payload_bytes)

    run_envelope = cast(JsonObject, batch["run_state"])
    artifacts = cast(list[JsonObject], run_envelope["artifacts"])
    for artifact in artifacts:
        if artifact["artifact_type"] == "claimset":
            artifact["digest"] = payload_digest
            artifact["size_bytes"] = len(payload_bytes)

    document = cast(list[JsonObject], batch["document_versions"])[0]
    document_digest = cast(str, document["content_digest"]).removeprefix("sha256:")
    artifacts.append(
        _artifact_reference(
            artifact_type="document",
            artifact_id=read_fixture.DOCUMENT_VERSION_ID,
            digest=document_digest,
            size_bytes=cast(int, document["byte_size"]),
        )
    )
    for evidence in cast(list[JsonObject], batch["judged_evidence"]):
        evidence_bytes = _closed_json(evidence)
        artifacts.append(
            _artifact_reference(
                artifact_type="evidence",
                artifact_id=UUID(cast(str, evidence["evidence_id"])),
                digest=_digest(evidence_bytes),
                size_bytes=len(evidence_bytes),
            )
        )

    config_bytes = b"T255 config"
    artifacts.append(
        _artifact_reference(
            artifact_type="run_config",
            artifact_id=uuid5(NAMESPACE_URL, "T275 run config"),
            digest=cast(str, run_envelope["config_hash"]),
            size_bytes=len(config_bytes),
        )
    )
    telemetry_bytes = _closed_json(run_envelope["telemetry"])
    artifacts.append(
        _artifact_reference(
            artifact_type="trace_summary",
            artifact_id=uuid5(NAMESPACE_URL, "T275 trace summary"),
            digest=_digest(telemetry_bytes),
            size_bytes=len(telemetry_bytes),
        )
    )
    return batch


def _migration_identity() -> JsonObject:
    paths = sorted(MIGRATIONS.glob("*.sql"))
    assert paths, "storage migrations are required"
    framed = b"".join(path.name.encode() + b"\0" + path.read_bytes() for path in paths)
    return {
        "migration_set_id": "nodetrust-storage-migrations",
        "head_revision": paths[-1].stem,
        "digest_algorithm": "sha256",
        "digest": _digest(framed),
    }


def _copy_proof(artifact: JsonObject) -> JsonObject:
    artifact_id = cast(str, artifact["artifact_id"])
    digest = cast(str, artifact["digest"])
    size = cast(int, artifact["size_bytes"])
    return {
        "object_id": artifact_id,
        "expected_digest": digest,
        "read_back_digest": digest,
        "expected_size_bytes": size,
        "read_back_size_bytes": size,
        "result": "match",
    }


def _recovery_checkpoint(run_envelope: JsonObject, high_water: int) -> JsonObject:
    checkpointing_state = cast(JsonObject, run_envelope["state"])
    checkpoint_id = cast(str, checkpointing_state["checkpoint_id"])
    run_artifacts = copy.deepcopy(cast(list[JsonObject], run_envelope["artifacts"]))
    deletion_manifest_id = uuid5(NAMESPACE_URL, "T275 deletion manifest")
    deletion_catalog_id = uuid5(NAMESPACE_URL, "T275 deletion catalog")
    run_artifacts.extend(
        [
            _artifact_reference(
                artifact_type="deletion_manifest",
                artifact_id=deletion_manifest_id,
                digest=_digest("T275 deletion manifest"),
                size_bytes=1,
            ),
            _artifact_reference(
                artifact_type="deletion_catalog",
                artifact_id=deletion_catalog_id,
                digest=_digest("T275 deletion catalog"),
                size_bytes=1,
            ),
        ]
    )
    manifest_artifacts = [
        {"sequence": sequence, **artifact} for sequence, artifact in enumerate(run_artifacts)
    ]
    artifact_root_id = uuid5(NAMESPACE_URL, "T275 artifact root")
    root_digest = _digest(manifest_artifacts)
    total_size = sum(cast(int, artifact["size_bytes"]) for artifact in manifest_artifacts)
    artifact_root: JsonObject = {
        "artifact_root_id": str(artifact_root_id),
        "storage_semantics": "immutable_content_addressed",
        "digest_algorithm": "sha256",
        "root_digest": root_digest,
        "artifact_count": len(manifest_artifacts),
        "total_size_bytes": total_size,
        "required_artifact_ids": [artifact["artifact_id"] for artifact in manifest_artifacts],
        "artifacts": manifest_artifacts,
        "closed_at": "2026-07-08T09:30:20Z",
    }
    archive_id = uuid5(NAMESPACE_URL, "T275 postgres archive")
    archive_digest = _digest("T275 postgres archive")
    archive: JsonObject = {
        "archive_id": str(archive_id),
        "format": "postgresql_custom",
        "media_type": "application/x-postgresql-custom-dump",
        "postgresql_version": "17.6",
        "digest_algorithm": "sha256",
        "digest": archive_digest,
        "size_bytes": 4096,
        "created_at": "2026-07-08T09:30:25Z",
        "included_run_id": str(read_fixture.RUN_ID),
        "included_run_state": "checkpointing",
        "included_outbox_high_water_mark": high_water,
    }
    archive_proof = {
        "artifact_id": str(archive_id),
        "digest": archive_digest,
        "size_bytes": 4096,
    }
    root_bytes = _closed_json(artifact_root)
    root_proof = {
        "artifact_id": str(artifact_root_id),
        "digest": root_digest,
        "size_bytes": len(root_bytes),
    }
    source_snapshot = cast(JsonObject, run_envelope["source_snapshot"])
    config_hash = cast(str, run_envelope["config_hash"])
    checkpoint: JsonObject = {
        "schema_version": "1.0.0",
        "checkpoint_id": checkpoint_id,
        "recovery_manifest_artifact_id": str(RECOVERY_MANIFEST_ID),
        "run_id": str(read_fixture.RUN_ID),
        "config_hash": config_hash,
        "run_envelope_schema_version": cast(str, run_envelope["schema_version"]),
        "database_schema_version": "1.0.0",
        "migration": _migration_identity(),
        "world_clock": {
            "world_clock_id": str(uuid5(NAMESPACE_URL, "T275 world clock")),
            "mode": "synthetic",
            "digest_algorithm": "sha256",
            "digest": _digest({"mode": "synthetic", "as_of": WORLD_CLOCK_AS_OF}),
            "as_of": WORLD_CLOCK_AS_OF,
        },
        "source_snapshot": {
            "source_snapshot_id": source_snapshot["snapshot_id"],
            "digest_algorithm": "sha256",
            "digest": source_snapshot["digest"],
        },
        "archive": archive,
        "artifact_root": artifact_root,
        "outbox_high_water_mark": high_water,
        "deletion_control": {
            "deletion_manifest_id": str(deletion_manifest_id),
            "deletion_manifest_digest": _digest("T275 deletion manifest"),
            "deletion_catalog_id": str(deletion_catalog_id),
            "deletion_catalog_digest": _digest("T275 deletion catalog"),
            "catalog_schema_version": "1.0.0",
        },
        "failure_domain": {
            "covered_failures": [
                "process_or_container_failure",
                "postgresql_or_colima_volume_loss",
                "primary_host_disk_loss",
            ],
            "primary_store": {
                "physical_store_id": "disk-primary-t275",
                "identity_basis": "os_physical_store_id",
                "medium_kind": "internal_disk",
            },
            "recovery_store": {
                "physical_store_id": "disk-recovery-t275",
                "identity_basis": "os_physical_store_id",
                "medium_kind": "external_local_medium",
                "encryption": {
                    "status": "verified",
                    "scheme": "filevault",
                    "encryption_id": "encrypted-volume-t275",
                },
            },
            "preflight": {
                "status": "verified",
                "checked_at": "2026-07-08T09:30:15Z",
                "physical_store_identity_verified": True,
                "encryption_verified": True,
                "capacity_sufficient": True,
            },
        },
        "copy_verification": {
            "status": "verified",
            "copy_started_at": "2026-07-08T09:30:30Z",
            "copy_completed_at": "2026-07-08T09:30:40Z",
            "read_back_verified_at": "2026-07-08T09:30:45Z",
            "archive": _copy_proof(archive_proof),
            "artifact_root": _copy_proof(root_proof),
            "artifacts": [_copy_proof(artifact) for artifact in manifest_artifacts],
        },
        "compatibility_verification": {
            "status": "verified",
            "verified_at": "2026-07-08T09:30:46Z",
            "contract_schema_compatible": True,
            "database_schema_compatible": True,
            "migration_set_compatible": True,
            "run_config_compatible": True,
            "postgresql_version_compatible": True,
        },
        "restore_verification": {
            "status": "verified",
            "verified_at": "2026-07-08T09:30:47Z",
            "archive_restore_verified": True,
            "artifact_restore_verified": True,
            "deletion_catalog_verified": True,
            "outbox_position_verified": True,
            "fact_evidence_digests_verified": True,
            "graph_rebuild": {
                "start_event_id": 0,
                "through_event_id": high_water,
                "semantic_equality_verified": True,
            },
        },
        "publication": {
            "status": "published",
            "method": "atomic_rename",
            "manifest_digest_algorithm": "sha256",
            "manifest_digest": _digest("T275 closed recovery manifest"),
            "manifest_staged_at": "2026-07-08T09:30:48Z",
            "manifest_closed_at": "2026-07-08T09:30:49Z",
            "content_directory_synced_at": "2026-07-08T09:30:50Z",
            "manifest_published_at": "2026-07-08T09:30:51Z",
            "manifest_directory_synced_at": "2026-07-08T09:30:52Z",
            "content_publication_sequence": 1,
            "manifest_publication_sequence": 2,
            "manifest_published_last": True,
        },
        "verification": {
            "status": "verified",
            "verified_at": COMPLETED_AT,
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
        "created_at": CHECKPOINT_CREATED_AT,
    }
    return checkpoint


def _expected_completed_envelope(
    checkpointing_envelope: JsonObject, checkpoint: JsonObject
) -> JsonObject:
    result = copy.deepcopy(checkpointing_envelope)
    result["state"] = {
        "state": "completed",
        "checkpoint_verification": {
            "checkpoint_id": checkpoint["checkpoint_id"],
            "recovery_manifest_artifact_id": checkpoint["recovery_manifest_artifact_id"],
            "verified_at": COMPLETED_AT,
            "failure_domain": "physically_distinct_encrypted_local_medium",
            "transaction_high_water_durable": True,
            "artifact_digests_verified": True,
            "postgres_archive_verified": True,
            "closed_manifest_verified": True,
            "encryption_verified": True,
            "distinct_medium_verified": True,
            "second_medium_read_back_verified": True,
            "manifest_published_last": True,
            "directory_synced": True,
        },
    }
    result["finished_at"] = COMPLETED_AT
    result["recorded_to"] = COMPLETED_AT
    return result


def _outbox_high_water(surface: _StorageSurface, database_url: str) -> int:
    with read_fixture._role_connection(database_url, "nodetrust_projector") as connection:
        events = surface.list_outbox_events(
            connection,
            after_position=0,
            limit=10_000,
            include_projected=True,
        )
    assert events, "the accepted fact must durably advance the outbox"
    return max(event.position for event in events)


@contextmanager
def _checkpointing_scenario() -> Iterator[_Scenario]:
    surface = _basic_surface()
    batch = _commit_batch_with_distinct_claim_evidence()
    with read_fixture._isolated_database(cast(object, surface)) as database_url:
        with read_fixture._role_connection(database_url, "nodetrust_committer") as connection:
            receipt = surface.commit_claimset(connection, batch)
            connection.commit()
        assert receipt["status"] == "committed"
        run_envelope = cast(JsonObject, batch["run_state"])
        checkpoint = _recovery_checkpoint(run_envelope, _outbox_high_water(surface, database_url))
        _model("RecoveryCheckpoint").model_validate(checkpoint, from_attributes=False)
        expected_envelope = _expected_completed_envelope(run_envelope, checkpoint)
        _model("RunEnvelope").model_validate(expected_envelope, from_attributes=False)
        yield _Scenario(
            database_url=database_url,
            checkpoint=checkpoint,
            expected_envelope=expected_envelope,
        )


def _complete(database_url: str, checkpoint: JsonObject) -> JsonObject:
    with psycopg.connect(database_url) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        row = connection.execute(
            "SELECT public.complete_recovery_checkpoint(%s::jsonb)",
            (Jsonb(checkpoint),),
        ).fetchone()
        connection.commit()
    assert row is not None
    result = row[0]
    assert isinstance(result, dict)
    return cast(JsonObject, result)


def _apply_defect(checkpoint: JsonObject, defect: str) -> None:
    if defect == "missing_manifest_identity":
        checkpoint.pop("recovery_manifest_artifact_id")
    elif defect == "checkpoint_lineage":
        checkpoint["checkpoint_id"] = str(uuid5(NAMESPACE_URL, "T275 wrong checkpoint"))
    elif defect == "config_lineage":
        checkpoint["config_hash"] = _digest("T275 wrong config")
    elif defect == "source_snapshot_lineage":
        snapshot = cast(JsonObject, checkpoint["source_snapshot"])
        snapshot["source_snapshot_id"] = "wrong-source-snapshot"
        snapshot["digest"] = _digest("T275 wrong source snapshot")
    elif defect == "outbox_high_water":
        checkpoint["outbox_high_water_mark"] = cast(int, checkpoint["outbox_high_water_mark"]) + 1
    elif defect == "same_physical_store":
        failure_domain = cast(JsonObject, checkpoint["failure_domain"])
        primary = cast(JsonObject, failure_domain["primary_store"])
        recovery = cast(JsonObject, failure_domain["recovery_store"])
        recovery["physical_store_id"] = primary["physical_store_id"]
    elif defect == "unverified_physical_preflight":
        failure_domain = cast(JsonObject, checkpoint["failure_domain"])
        preflight = cast(JsonObject, failure_domain["preflight"])
        preflight["physical_store_identity_verified"] = False
        preflight["encryption_verified"] = False
    elif defect == "non_null_invalidation":
        checkpoint["invalidation"] = {
            "category": "artifact_integrity_failed",
            "code": "ARTIFACT_CHANGED",
            "detail": "A retained artifact no longer matches its accepted digest.",
            "invalidated_at": COMPLETED_AT,
            "next_options": [
                {
                    "action": "repair_checkpoint",
                    "description": "Publish a clean checkpoint from retained evidence.",
                    "requires_authorization": False,
                }
            ],
        }
    elif defect == "read_back_mismatch":
        copy_verification = cast(JsonObject, checkpoint["copy_verification"])
        archive = cast(JsonObject, copy_verification["archive"])
        archive["read_back_digest"] = _digest("T275 corrupted read back")
    else:  # pragma: no cover - closed parametrization
        raise AssertionError(f"unknown defect {defect}")


def test_completed_projection_views_are_security_barrier_and_api_scoped() -> None:
    surface = _basic_surface()
    with read_fixture._isolated_database(cast(object, surface)) as database_url:
        with psycopg.connect(database_url) as connection:
            for relation in ("api_completed_run_envelopes", "api_citation_paths"):
                row = connection.execute(
                    "SELECT reloptions FROM pg_catalog.pg_class "
                    "WHERE oid = pg_catalog.to_regclass(%s)",
                    (f"public.{relation}",),
                ).fetchone()
                assert row is not None, f"T276 must create public.{relation}"
                assert "security_barrier=true" in cast(list[str], row[0])
                privilege = connection.execute(
                    "SELECT pg_catalog.has_table_privilege('nodetrust_api', %s, 'SELECT')",
                    (f"public.{relation}",),
                ).fetchone()
                assert privilege == (True,)
            base_privilege = connection.execute(
                "SELECT pg_catalog.has_table_privilege("
                "'nodetrust_api', 'public.recovery_checkpoints', 'SELECT')"
            ).fetchone()
            assert base_privilege == (False,)


def test_checkpointing_run_exposes_no_completed_only_record() -> None:
    with _checkpointing_scenario() as scenario:
        surface = _completed_surface()
        with read_fixture._role_connection(scenario.database_url, "nodetrust_api") as api:
            envelope = surface.get_completed_run_envelope(api, read_fixture.RUN_ID)
            citation = surface.get_citation_chain(api, read_fixture.FACT_ID, version_no=1)

    assert envelope is None
    assert citation is None


@pytest.mark.parametrize(
    "defect",
    [
        "missing_manifest_identity",
        "checkpoint_lineage",
        "config_lineage",
        "source_snapshot_lineage",
        "outbox_high_water",
        "same_physical_store",
        "unverified_physical_preflight",
        "non_null_invalidation",
        "read_back_mismatch",
    ],
)
def test_completion_refuses_missing_or_invalid_recovery_proof(defect: str) -> None:
    with _checkpointing_scenario() as scenario:
        checkpoint = copy.deepcopy(scenario.checkpoint)
        _apply_defect(checkpoint, defect)
        rejected = False
        with psycopg.connect(scenario.database_url) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            try:
                connection.execute(
                    "SELECT public.complete_recovery_checkpoint(%s::jsonb)",
                    (Jsonb(checkpoint),),
                )
            except psycopg.errors.CheckViolation:
                rejected = True
            finally:
                connection.rollback()

        assert rejected, (
            f"checkpointing -> completed must fail closed for the exact CTR-026 defect: {defect}"
        )
        with read_fixture._role_connection(scenario.database_url, "nodetrust_api") as api:
            status = _basic_surface().get_run_status(api, read_fixture.RUN_ID)
        assert status is not None
        assert status.state == "checkpointing"
        assert status.completed_at is None


def test_verified_checkpoint_projects_exact_run_envelope_and_rfc8785_digest() -> None:
    with _checkpointing_scenario() as scenario:
        _complete(scenario.database_url, scenario.checkpoint)
        surface = _completed_surface()
        with read_fixture._role_connection(scenario.database_url, "nodetrust_api") as api:
            record = surface.get_completed_run_envelope(api, read_fixture.RUN_ID)
            repeated = surface.get_completed_run_envelope(api, read_fixture.RUN_ID)

    assert record is not None
    assert repeated is not None
    actual = _validated_payload("RunEnvelope", record)
    expected = (
        _model("RunEnvelope")
        .model_validate(scenario.expected_envelope, from_attributes=False)
        .model_dump(mode="json", by_alias=True)
    )
    assert actual == expected
    expected_digest = f"sha256:{_digest(_canonical(actual))}"
    assert getattr(record, "run_envelope_digest", None) == expected_digest
    assert getattr(repeated, "run_envelope_digest", None) == expected_digest
    with pytest.raises((AttributeError, TypeError)):
        setattr(record, "state", {"state": "running"})


def test_verified_checkpoint_projects_exact_citation_closure_and_digests() -> None:
    with _checkpointing_scenario() as scenario:
        _complete(scenario.database_url, scenario.checkpoint)
        surface = _basic_surface()
        with read_fixture._role_connection(scenario.database_url, "nodetrust_api") as api:
            record = surface.get_citation_chain(api, read_fixture.FACT_ID, version_no=1)
            repeated = surface.get_citation_chain(api, read_fixture.FACT_ID, version_no=1)

    assert record is not None
    assert repeated is not None
    actual = _validated_payload("CitationChain", record)
    repeated_payload = _validated_payload("CitationChain", repeated)
    assert repeated_payload == actual

    assertion = cast(JsonObject, actual["assertion"])
    fact = cast(JsonObject, actual["fact"])
    decision = cast(JsonObject, actual["decision"])
    claim = cast(JsonObject, actual["claim"])
    run = cast(JsonObject, actual["run"])
    assert assertion["fact_id"] == fact["fact_id"] == str(read_fixture.FACT_ID)
    assert assertion["fact_version_no"] == fact["version_no"] == 1
    assert assertion["text"]
    assert assertion["rendering"]
    assert fact["decision_id"] == decision["decision_id"]
    assert decision["claim_id"] == claim["claim_id"]
    assert fact["run_id"] == decision["run_id"] == claim["run_id"] == run["run_id"]
    assert decision["disposition"] == "accept"

    expected_fact_evidence = [str(read_fixture.ACCEPTED_EVIDENCE_ID)]
    expected_claim_evidence = [
        str(read_fixture.ACCEPTED_EVIDENCE_ID),
        str(read_fixture.REJECTED_EVIDENCE_ID),
    ]
    assert fact["evidence_ids"] == expected_fact_evidence
    assert claim["evidence_ids"] == expected_claim_evidence
    evidence = cast(list[JsonObject], actual["evidence_spans"])
    assert [item["evidence_id"] for item in evidence] == expected_claim_evidence
    for item in evidence:
        assert item["offset_coordinate_system"] == "unicode_code_point"
        assert item["offset_interval"] == "half_open"
        assert (
            item["quoted_text"]
            == read_fixture.SOURCE_TEXT[
                cast(int, item["start_offset"]) : cast(int, item["end_offset"])
            ]
        )
        assert item["content_trust"] == "untrusted_source_text"
        assert item["verdict"] == "entailed"

    documents = cast(list[JsonObject], actual["document_versions"])
    sources = cast(list[JsonObject], actual["sources"])
    assert [item["document_version_id"] for item in documents] == [
        str(read_fixture.DOCUMENT_VERSION_ID)
    ]
    assert [item["source_id"] for item in sources] == [str(read_fixture.CHECKED_SOURCE_ID)]
    assert sources[0]["producer_use"] == "evidence"

    assert actual["as_of"] == WORLD_CLOCK_AS_OF
    assert actual["belief_as_of"] == COMPLETED_AT
    assert run["world_clock_as_of"] == WORLD_CLOCK_AS_OF
    expected_envelope_digest = f"sha256:{_digest(_canonical(scenario.expected_envelope))}"
    assert run["run_envelope_digest"] == expected_envelope_digest
    digest_projection = dict(actual)
    chain_digest = cast(str, digest_projection.pop("chain_digest"))
    assert chain_digest == _digest(_canonical(digest_projection))


def test_db_002_citation_content_requires_exact_completed_fact_evidence_membership() -> None:
    surface = _citation_content_surface()
    expected_document = cast(list[JsonObject], read_fixture._commit_batch()["document_versions"])[0]
    unrelated_fact_id = uuid5(NAMESPACE_URL, "T353 unrelated fact")
    absent_evidence_id = uuid5(NAMESPACE_URL, "T353 absent evidence")

    with _checkpointing_scenario() as scenario:
        with read_fixture._role_connection(scenario.database_url, "nodetrust_api") as api:
            checkpointing = surface.get_citation_content(
                api,
                read_fixture.FACT_ID,
                version_no=1,
                evidence_id=read_fixture.ACCEPTED_EVIDENCE_ID,
            )
        assert checkpointing is None, (
            "retained bytes remain unavailable until recovery verification makes the "
            "accepted citation path completed"
        )

        _complete(scenario.database_url, scenario.checkpoint)
        with read_fixture._role_connection(scenario.database_url, "nodetrust_api") as api:
            accepted = surface.get_citation_content(
                api,
                read_fixture.FACT_ID,
                version_no=1,
                evidence_id=read_fixture.ACCEPTED_EVIDENCE_ID,
            )
            claim_only = surface.get_citation_content(
                api,
                read_fixture.FACT_ID,
                version_no=1,
                evidence_id=read_fixture.REJECTED_EVIDENCE_ID,
            )
            wrong_version = surface.get_citation_content(
                api,
                read_fixture.FACT_ID,
                version_no=2,
                evidence_id=read_fixture.ACCEPTED_EVIDENCE_ID,
            )
            wrong_fact = surface.get_citation_content(
                api,
                unrelated_fact_id,
                version_no=1,
                evidence_id=read_fixture.ACCEPTED_EVIDENCE_ID,
            )
            absent = surface.get_citation_content(
                api,
                read_fixture.FACT_ID,
                version_no=1,
                evidence_id=absent_evidence_id,
            )

    assert accepted is not None
    record_type = getattr(storage, "CitationContentRecord", None)
    assert isinstance(record_type, type), (
        "nodetrust_storage must publicly export the immutable CitationContentRecord"
    )
    assert isinstance(accepted, record_type)
    assert set(getattr(record_type, "__annotations__", {})) == {
        "evidence_id",
        "document_version_id",
        "blob_ref",
        "content_digest",
        "media_type",
        "charset",
    }
    assert getattr(accepted, "evidence_id") == read_fixture.ACCEPTED_EVIDENCE_ID
    assert getattr(accepted, "document_version_id") == read_fixture.DOCUMENT_VERSION_ID
    assert getattr(accepted, "blob_ref") == expected_document["blob_ref"]
    assert getattr(accepted, "content_digest") == expected_document["content_digest"]
    assert getattr(accepted, "media_type") == expected_document["media_type"]
    assert getattr(accepted, "charset") == expected_document["charset"]
    with pytest.raises((AttributeError, TypeError, ValueError)):
        setattr(accepted, "media_type", "application/octet-stream")

    assert claim_only is None, (
        "evidence retained for the claim but excluded from the accepted fact is not "
        "authorized content"
    )
    assert wrong_version is None
    assert wrong_fact is None
    assert absent is None


def test_completed_checkpoint_identity_is_idempotent_but_not_replaceable() -> None:
    with _checkpointing_scenario() as scenario:
        first = _complete(scenario.database_url, scenario.checkpoint)
        repeated = _complete(scenario.database_url, copy.deepcopy(scenario.checkpoint))
        replacement = copy.deepcopy(scenario.checkpoint)
        publication = cast(JsonObject, replacement["publication"])
        publication["manifest_digest"] = _digest("T275 different manifest, same checkpoint id")
        rejected = False
        with psycopg.connect(scenario.database_url) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            try:
                connection.execute(
                    "SELECT public.complete_recovery_checkpoint(%s::jsonb)",
                    (Jsonb(replacement),),
                )
            except psycopg.errors.CheckViolation:
                rejected = True
            finally:
                connection.rollback()

    assert repeated == first == scenario.checkpoint
    assert rejected, "an immutable checkpoint id must reject different manifest content"
