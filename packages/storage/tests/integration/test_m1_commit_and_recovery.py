"""BEH-035: authoritative commits and completed-run recovery.

The destructive PostgreSQL cases create and drop uniquely named databases below the
server named by ``NODETRUST_TEST_DATABASE_URL``.  The real completion/restore drills
also require ``NODETRUST_TEST_RECOVERY_ROOT`` to name an encrypted physical medium
different from the primary artifact root.  No test substitutes an attestation for the
host checks that establish those facts.
"""

from __future__ import annotations

import copy
import hashlib
import importlib
import inspect
import json
import os
import plistlib
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any, cast
from uuid import UUID, uuid4, uuid5

import psycopg
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from psycopg import Connection, conninfo, sql

JsonObject = dict[str, Any]

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
PACKAGE_ROOT = REPOSITORY_ROOT / "packages" / "storage"
SOURCE_ROOT = PACKAGE_ROOT / "src"
PUBLIC_INIT = SOURCE_ROOT / "nodetrust_storage" / "__init__.py"
M1_MIGRATION = PACKAGE_ROOT / "migrations" / "versions" / "0002_m1_knowledge.sql"
RECOVERY_SCHEMA = REPOSITORY_ROOT / "contracts" / "schema" / "recovery_checkpoint.schema.json"

REQUIRED_IMPLEMENTATION_PATHS = (
    PUBLIC_INIT,
    SOURCE_ROOT / "nodetrust_storage" / "repositories.py",
    SOURCE_ROOT / "nodetrust_storage" / "commit.py",
    SOURCE_ROOT / "nodetrust_storage" / "recovery.py",
    M1_MIGRATION,
)
REQUIRED_PUBLIC_EXPORTS = (
    "RecoveryError",
    "RecoveryManager",
    "apply_migrations",
    "commit_claimset",
    "record_follow_up",
    "resolve_entity",
    "retire_fact",
)
COMMIT_BATCH_FIELDS = frozenset(
    {
        "signed_claimset",
        "source_records",
        "document_versions",
        "judged_evidence",
        "decision_events",
        "fact_projections",
        "follow_up_tasks",
        "run_state",
    }
)
KNOWLEDGE_TABLES = (
    "sources",
    "document_versions",
    "evidence_spans",
    "claims",
    "decision_events",
    "fact_versions",
    "fact_evidence",
    "research_tasks",
    "outbox_events",
)
APPLICATION_ROLES = (
    "nodetrust_planner",
    "nodetrust_committer",
    "nodetrust_projector",
    "nodetrust_api",
    "nodetrust_judge",
)
CHECKPOINT_FAULTS = (
    "during_archive_creation",
    "during_second_medium_copy",
    "after_manifest_publication",
)
EARLY_INTERRUPTION_POINTS = (
    "after_claimset_publication",
    "after_database_outbox_commit",
)

FIXTURE_NAMESPACE = UUID("5fcd6057-8c9f-54af-a004-c44085f1a33f")
FIXED_AT = "2026-09-08T08:00:00Z"
FIXED_AS_OF = "2026-09-08"


@dataclass(frozen=True)
class BatchFixture:
    batch: JsonObject
    artifact_bytes: Mapping[str, bytes]
    run_id: str
    config_hash: str
    claimset_id: str
    claim_id: str
    fact_id: str
    evidence_id: str
    source_id: str
    document_version_id: str


@dataclass(frozen=True)
class HostMedium:
    physical_store_id: str
    encrypted: bool


@dataclass
class DatabaseFactory:
    admin_url: str
    surface: ModuleType
    created_names: list[str]

    def create(self, *, migrate: bool = True) -> str:
        database_name = f"nodetrust_beh035_{uuid4().hex}"
        with psycopg.connect(self.admin_url, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))
        parameters = conninfo.conninfo_to_dict(self.admin_url)
        parameters["dbname"] = database_name
        database_url = conninfo.make_conninfo("", **parameters)
        self.created_names.append(database_name)
        if migrate:
            _call(self.surface, "apply_migrations", database_url)
        return database_url

    def close(self) -> None:
        with psycopg.connect(self.admin_url, autocommit=True) as connection:
            for database_name in reversed(self.created_names):
                connection.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = %s AND pid <> pg_backend_pid()",
                    (database_name,),
                )
                connection.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(database_name))
                )


@dataclass(frozen=True)
class GraphRecoveryMeasurement:
    """An independently observed destination projection, not a success attestation."""

    start_event_id: int
    through_event_id: int
    semantic_digest: str


@dataclass
class GraphRebuildRecorder:
    observed_start_event_id: int
    observed_through_event_id: int
    observed_semantic_digest: str
    calls: list[tuple[int, int]]

    def __call__(self, start_event_id: int, through_event_id: int) -> GraphRecoveryMeasurement:
        self.calls.append((start_event_id, through_event_id))
        return GraphRecoveryMeasurement(
            start_event_id=self.observed_start_event_id,
            through_event_id=self.observed_through_event_id,
            semantic_digest=self.observed_semantic_digest,
        )


class InjectedCheckpointFault(RuntimeError):
    """Test-only process interruption, never a recovery-medium attestation."""


@dataclass
class FaultInjector:
    target: str
    seen: list[str]

    def __call__(self, stage: str) -> None:
        self.seen.append(stage)
        if stage == self.target:
            raise InjectedCheckpointFault(stage)


def _digest(value: str | bytes) -> str:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(raw).hexdigest()


def _stable_id(label: str) -> str:
    return str(uuid5(FIXTURE_NAMESPACE, label))


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _expected_graph_semantic_digest(fixture: BatchFixture) -> str:
    run_state = cast(JsonObject, fixture.batch["run_state"])
    projection = cast(JsonObject, run_state["semantic_projection"])
    digest = projection["semantic_digest"]
    assert isinstance(digest, str)
    return digest


def _accepted_batch(label: str = "accepted") -> BatchFixture:
    run_id = _stable_id(f"{label}:run")
    checkpoint_id = _stable_id(f"{label}:checkpoint")
    claimset_id = _stable_id(f"{label}:claimset")
    claim_id = _stable_id(f"{label}:claim")
    fact_id = _stable_id(f"{label}:fact")
    evidence_id = _stable_id(f"{label}:evidence")
    source_id = _stable_id(f"{label}:source")
    document_id = _stable_id(f"{label}:document")
    document_version_id = _stable_id(f"{label}:document-version")
    subject_id = _stable_id(f"{label}:subject")
    object_id = _stable_id(f"{label}:object")
    decision_id = _stable_id(f"{label}:decision")
    request_id = _stable_id(f"{label}:request")

    document_bytes = b"Acme Holdings owns Beta Systems."
    quoted_text = document_bytes.decode("utf-8")
    content_digest = _digest(document_bytes)
    config_bytes = _canonical_bytes({"fixture": label, "schema_version": "1.0.0"})
    config_hash = _digest(config_bytes)
    semantic_bytes = _canonical_bytes(
        {
            "object_id": object_id,
            "predicate": "OWNS",
            "subject_id": subject_id,
            "valid_from": "2026-01-01",
        }
    )
    semantic_digest = _digest(semantic_bytes)

    retrieval_context: JsonObject = {
        "request_id": request_id,
        "request_digest": f"sha256:{_digest(f'{label}:request')}",
        "mode": "synthetic",
        "world_clock_as_of": "2026-09-08T00:00:00Z",
        "locator": f"synthetic://{label}/ownership",
        "adapter_id": "synthetic-registry",
        "adapter_version": "1.0.0",
        "ingress_port": "Source",
    }
    source: JsonObject = {
        "source_id": source_id,
        "source_key": f"synthetic-{_digest(label)[:12]}",
        "source_version": 1,
        "name": "Synthetic ownership registry",
        "kind": "registry",
        "adapter": {
            "adapter_id": "synthetic-registry",
            "adapter_version": "1.0.0",
            "transport": "file",
        },
        "eligibility": {
            "source_class": "primary",
            "producer_use": "evidence",
            "policy_version": "source-policy-v1",
            "reason": "Synthetic primary fixture admitted through Source",
        },
        "predicate_authority": [{"predicate": "OWNS", "authority": "authoritative"}],
        "independence": {
            "state": "known",
            "derivation": "origin",
            "independence_group": f"origin:{source_id}",
            "source_family": "synthetic-registry",
            "origin_source_ids": [source_id],
            "derived_from_source_ids": [],
            "assessment_method": "declared",
            "policy_version": "source-policy-v1",
            "unknown_reason": None,
        },
        "legal": {
            "access": {
                "classification": "public",
                "content_login_required": False,
                "terms_url": "https://example.invalid/terms",
            },
            "licence": {
                "state": "known",
                "identifier": "CC0-1.0",
                "name": "CC0 1.0",
                "terms_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                "redistribution": "permitted",
                "retention": "project_lifetime",
                "attribution_required": False,
                "unknown_reason": None,
            },
            "robots": {
                "state": "not_applicable",
                "checked_at": None,
                "user_agent": None,
                "unknown_reason": None,
            },
            "terms": {
                "status": "accepted",
                "url": "https://example.invalid/terms",
                "version": "1",
                "reviewed_at": FIXED_AT,
                "unknown_reason": None,
            },
        },
        "coverage": {
            "jurisdiction_scope": "explicit",
            "jurisdictions": ["ES"],
            "jurisdiction_unknown_reason": None,
            "languages": ["en"],
            "language_unknown_reason": None,
        },
        "validity": {
            "valid_from": "2026-01-01T00:00:00Z",
            "valid_from_unknown_reason": None,
            "valid_to": None,
            "valid_to_state": "open",
            "valid_to_unknown_reason": None,
        },
        "status": {"state": "active", "reason": None},
    }
    document_version: JsonObject = {
        "document_version_id": document_version_id,
        "document_id": document_id,
        "source_id": source_id,
        "content_digest": f"sha256:{content_digest}",
        "blob_ref": f"blob:sha256:{content_digest}",
        "retrieval_context": retrieval_context,
        "published_at": "2026-01-02T00:00:00Z",
        "published_at_unknown_reason": None,
        "fetched_at": "2026-09-08T00:00:01Z",
        "valid_from": "2026-01-01",
        "valid_to": None,
        "valid_from_unknown_reason": None,
        "recorded_from": FIXED_AT,
        "recorded_to": None,
        "media_type": "text/plain",
        "charset": "utf-8",
        "byte_size": len(document_bytes),
        "parser_version": "plain-text-v1",
        "integrity": {
            "algorithm": "sha-256",
            "verified_content_digest": f"sha256:{content_digest}",
            "verified_at": FIXED_AT,
            "verifier_id": "fixture-verifier-v1",
        },
    }
    evidence_proposal: JsonObject = {
        "evidence_id": evidence_id,
        "document_version_id": document_version_id,
        "source_id": source_id,
        "start_offset": 0,
        "end_offset": len(quoted_text),
        "offset_coordinate_system": "unicode_code_point",
        "offset_interval": "half_open",
        "quoted_text": quoted_text,
        "retrieval_context": retrieval_context,
        "fetched_at": document_version["fetched_at"],
        "published_at": document_version["published_at"],
        "published_at_unknown_reason": None,
        "extractor_provider": "extractor.example",
        "extractor_model": "extractor-model-v1",
        "extractor_version": "1.0.0",
        "prompt_version": "extract-ownership-v1",
    }
    judged_evidence: JsonObject = {
        "evidence_id": evidence_id,
        "document_version_id": document_version_id,
        "start_offset": 0,
        "end_offset": len(quoted_text),
        "quoted_text": quoted_text,
        "entailment": {
            "verdict": "entailed",
            "judge_provider": "judge.example",
            "judge_model": "judge-model-v1",
            "judge_prompt_version": "judge-entailment-v1",
            "judged_at": FIXED_AT,
            "judged_against": "original",
        },
        "independence_group": f"origin:{source_id}",
    }
    claim: JsonObject = {
        "claim_id": claim_id,
        "subject_ref": {"kind": "resolved", "entity_id": subject_id},
        "predicate": "OWNS",
        "object_ref": {"kind": "resolved", "entity_id": object_id},
        "valid_from": "2026-01-01",
        "date_unknown_reason": None,
        "evidence_ids": [evidence_id],
        "extractor_provider": "extractor.example",
        "extractor_version": "1.0.0",
        "extractor_model": "extractor-model-v1",
        "prompt_version": "extract-ownership-v1",
        "run_id": run_id,
        "semantic_digest": semantic_digest,
    }
    payload: JsonObject = {
        "claimset_id": claimset_id,
        "run_id": run_id,
        "producer_id": "producer-fixture-v1",
        "producer_config_hash": config_hash,
        "as_of": FIXED_AS_OF,
        "claims": [claim],
        "evidence": [evidence_proposal],
        "document_versions": [{"document_version_id": document_version_id}],
    }
    payload_bytes = _canonical_bytes(payload)
    signed_claimset: JsonObject = {
        "envelope": {
            "protected": {
                "artifact_type": "nodetrust.claimset",
                "schema_version": 1,
                "semantic_projection_version": 1,
                "canonicalization": "RFC8785",
                "digest_algorithm": "sha-256",
                "payload_digest": f"sha256:{_digest(payload_bytes)}",
                "payload_size": len(payload_bytes),
                "semantic_digest": semantic_digest,
                "signature_algorithm": "Ed25519",
                "key_id": "producer-key-v1",
                "claimset_id": claimset_id,
                "run_id": run_id,
                "recorded_from": FIXED_AT,
            },
            "signature": "A" * 86,
        },
        "payload": payload,
    }
    claimset_bytes = _canonical_bytes(signed_claimset)
    evidence_bytes = _canonical_bytes(judged_evidence)
    trace_bytes = _canonical_bytes({"trace_id": _digest(label)[:32]})
    artifacts = {
        claimset_id: claimset_bytes,
        document_version_id: document_bytes,
        evidence_id: evidence_bytes,
        _stable_id(f"{label}:run-config-artifact"): config_bytes,
        _stable_id(f"{label}:trace-artifact"): trace_bytes,
        _stable_id(f"{label}:semantic-artifact"): semantic_bytes,
    }
    artifact_types = (
        "claimset",
        "document",
        "evidence",
        "run_config",
        "trace_summary",
        "semantic_artifact",
    )
    artifact_references = [
        {
            "artifact_type": artifact_type,
            "artifact_id": artifact_id,
            "digest_algorithm": "sha256",
            "digest": _digest(artifact_bytes),
            "size_bytes": len(artifact_bytes),
        }
        for artifact_type, (artifact_id, artifact_bytes) in zip(
            artifact_types, artifacts.items(), strict=True
        )
    ]
    decision: JsonObject = {
        "decision_id": decision_id,
        "claim_id": claim_id,
        "run_id": run_id,
        "config_hash": config_hash,
        "policy_version": "adjudication-v1",
        "decided_at": FIXED_AT,
        "disposition": "accept",
        "reason_codes": ["evidence_bar_met"],
        "reason_detail": "Independent primary evidence entails the bounded claim",
        "evidence_bar": "one-authoritative-origin-v1",
        "evidence_assessment": {
            "result": "met",
            "evidence_refs": [evidence_id],
            "independence_groups": [f"origin:{source_id}"],
        },
        "extractor_provider": "extractor.example",
        "judge_provider": "judge.example",
        "accepted_fact_refs": [fact_id],
    }
    fact: JsonObject = {
        "fact_id": fact_id,
        "version_no": 1,
        "subject_id": subject_id,
        "predicate": "OWNS",
        "object_id": object_id,
        "qualifiers": {"percentage": 60.0, "transaction_status": "completed"},
        "valid_from": "2026-01-01",
        "valid_to": None,
        "date_unknown_reason": None,
        "recorded_from": FIXED_AT,
        "recorded_to": None,
        "status": "accepted",
        "change_op": "create",
        "evidence_ids": [evidence_id],
        "independence_groups": [f"origin:{source_id}"],
        "confidence": 0.95,
        "last_verified_at": FIXED_AT,
        "retirement_evidence_id": None,
        "policy_version": "adjudication-v1",
        "extractor_version": "1.0.0",
        "taxonomy_version": "1.0.0",
        "run_id": run_id,
    }
    run_state: JsonObject = {
        "schema_version": "1.0.0",
        "run_id": run_id,
        "attempt_number": 1,
        "predecessor_run_id": None,
        "config_hash": config_hash,
        "code_commit": "a" * 40,
        "execution": {"mode": "synthetic"},
        "state": {
            "state": "checkpointing",
            "checkpoint_id": checkpoint_id,
            "verification_state": "pending",
        },
        "semantic_projection": {
            "projection_version": "1.0.0",
            "canonicalization": "RFC8785",
            "digest_algorithm": "sha256",
            "semantic_digest": semantic_digest,
            "artifact_id": _stable_id(f"{label}:semantic-artifact"),
        },
        "source_snapshot": {
            "snapshot_id": f"snapshot-{_digest(label)[:12]}",
            "digest_algorithm": "sha256",
            "digest": _digest(f"{label}:source-snapshot"),
        },
        "recording_sets": {
            "source": {
                "recording_set_id": f"source-recordings-{_digest(label)[:12]}",
                "digest_algorithm": "sha256",
                "digest": _digest(f"{label}:source-recordings"),
                "recording_count": 1,
            },
            "model": {
                "recording_set_id": f"model-recordings-{_digest(label)[:12]}",
                "digest_algorithm": "sha256",
                "digest": _digest(f"{label}:model-recordings"),
                "recording_count": 2,
            },
        },
        "coverage": {
            "status": "complete",
            "scope_total": 1,
            "checked": 1,
            "failed": 0,
            "unresolved": 0,
            "open_questions": [],
        },
        "budget": {
            "limits": {
                "max_tokens_in": 1000,
                "max_tokens_out": 1000,
                "max_cost_usd": 10.0,
                "max_tool_calls": 10,
                "max_wall_seconds": 60.0,
                "max_fetches_per_source": 2,
            },
            "usage": {
                "tokens_in": 100,
                "tokens_out": 50,
                "cost_usd": 0.5,
                "tool_calls": 2,
                "wall_seconds": 5.0,
                "peak_fetches_per_source": 1,
            },
            "status": "within_budget",
            "exhausted_dimensions": [],
        },
        "artifacts": artifact_references,
        "telemetry": {
            "trace_id": _digest(f"{label}:trace")[:32],
            "provider_request_ids": [],
            "measured_cost_usd": 0.5,
            "measured_latency_ms": 5000,
        },
        "started_at": "2026-09-08T07:59:00Z",
        "finished_at": None,
        "recorded_from": FIXED_AT,
        "recorded_to": None,
    }
    batch: JsonObject = {
        "signed_claimset": signed_claimset,
        "source_records": [source],
        "document_versions": [document_version],
        "judged_evidence": [judged_evidence],
        "decision_events": [decision],
        "fact_projections": [fact],
        "follow_up_tasks": [],
        "run_state": run_state,
    }
    return BatchFixture(
        batch=batch,
        artifact_bytes=artifacts,
        run_id=run_id,
        config_hash=config_hash,
        claimset_id=claimset_id,
        claim_id=claim_id,
        fact_id=fact_id,
        evidence_id=evidence_id,
        source_id=source_id,
        document_version_id=document_version_id,
    )


def _surface_defects() -> list[str]:
    defects = [
        f"missing {path.relative_to(REPOSITORY_ROOT)}"
        for path in REQUIRED_IMPLEMENTATION_PATHS
        if not path.is_file()
    ]
    if defects:
        return defects
    source_text = str(SOURCE_ROOT)
    if source_text not in sys.path:
        sys.path.insert(0, source_text)
    importlib.invalidate_caches()
    try:
        module = importlib.import_module("nodetrust_storage")
    except Exception as error:  # pragma: no cover - asserted as an actionable surface defect
        return [f"public nodetrust_storage import failed: {type(error).__name__}: {error}"]
    defects.extend(
        f"nodetrust_storage must export {name}"
        for name in REQUIRED_PUBLIC_EXPORTS
        if not hasattr(module, name)
    )
    return defects


def _surface_or_skip() -> ModuleType:
    defects = _surface_defects()
    if defects:
        pytest.skip("the dedicated public-surface RED owns: " + "; ".join(defects))
    return importlib.import_module("nodetrust_storage")


def _call(surface: ModuleType, name: str, *args: object, **kwargs: object) -> Any:
    function = cast(Callable[..., Any], getattr(surface, name))
    return function(*args, **kwargs)


@pytest.fixture(scope="session")
def storage_surface() -> ModuleType:
    return _surface_or_skip()


@pytest.fixture(scope="session")
def database_factory(storage_surface: ModuleType) -> Iterator[DatabaseFactory]:
    admin_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if not admin_url:
        pytest.skip("live destructive database checks require NODETRUST_TEST_DATABASE_URL")
    factory = DatabaseFactory(admin_url, storage_surface, [])
    try:
        yield factory
    finally:
        factory.close()


@pytest.fixture(scope="session")
def live_database(database_factory: DatabaseFactory) -> str:
    return database_factory.create()


@contextmanager
def _role_connection(database_url: str, role: str) -> Iterator[Connection[tuple[Any, ...]]]:
    connection = psycopg.connect(database_url)
    try:
        connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def _commit(surface: ModuleType, database_url: str, batch: JsonObject) -> Any:
    with _role_connection(database_url, "nodetrust_committer") as connection:
        return _call(surface, "commit_claimset", connection, batch)


def _table_counts(database_url: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    with psycopg.connect(database_url) as connection:
        for table in KNOWLEDGE_TABLES:
            value = connection.execute(
                sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
            ).fetchone()
            assert value is not None
            counts[table] = cast(int, value[0])
    return counts


def _run_state(database_url: str, run_id: str) -> object:
    with psycopg.connect(database_url) as connection:
        for table in ("research_runs", "runs"):
            exists = connection.execute("SELECT to_regclass(%s)", (table,)).fetchone()
            if exists is None or exists[0] is None:
                continue
            row = connection.execute(
                sql.SQL(
                    "SELECT to_jsonb(run_record) FROM {} AS run_record "
                    "WHERE to_jsonb(run_record)->>'run_id' = %s"
                ).format(sql.Identifier(table)),
                (run_id,),
            ).fetchone()
            if row is not None:
                record = cast(JsonObject, row[0])
                return record.get("state")
    raise AssertionError(f"no authoritative run row found for {run_id}")


def _state_name(state: object) -> str | None:
    if isinstance(state, str):
        return state
    if isinstance(state, dict):
        value = state.get("state")
        return value if isinstance(value, str) else None
    return None


def _write_artifacts(root: Path, fixture: BatchFixture) -> None:
    for artifact_id, content in fixture.artifact_bytes.items():
        digest = _digest(content)
        destination = root / "objects" / digest[:2] / digest
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        destination.chmod(0o444)
        assert artifact_id
    document = cast(
        JsonObject,
        cast(list[object], fixture.batch["document_versions"])[0],
    )
    content_digest = cast(str, document["content_digest"]).removeprefix("sha256:")
    blob_path = root / "blobs" / content_digest[:2] / content_digest
    blob_path.parent.mkdir(parents=True, exist_ok=True)
    if not blob_path.exists():
        blob_path.write_bytes(fixture.artifact_bytes[fixture.document_version_id])
        blob_path.chmod(0o444)


def _published_manifests(root: Path) -> list[tuple[Path, JsonObject]]:
    published: list[tuple[Path, JsonObject]] = []
    for candidate in root.rglob("*"):
        if not candidate.is_file() or candidate.stat().st_size > 16_777_216:
            continue
        try:
            decoded: object = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(decoded, dict):
            continue
        manifest = cast(JsonObject, decoded)
        publication = manifest.get("publication")
        if isinstance(publication, dict) and publication.get("status") == "published":
            published.append((candidate, manifest))
    return published


def _assert_actionable_recovery_error(error: BaseException) -> None:
    code = getattr(error, "code", None)
    next_action = getattr(error, "next_action", None)
    next_options = getattr(error, "next_options", None)
    assert isinstance(code, str) and code.strip()
    assert (isinstance(next_action, str) and next_action.strip()) or (
        isinstance(next_options, (list, tuple)) and next_options
    )
    assert len(str(error)) <= 4096


def _mac_medium(path: Path) -> HostMedium:
    mount_result = subprocess.run(
        ("df", "-P", str(path)),
        check=True,
        capture_output=True,
        text=True,
    )
    mount_lines = mount_result.stdout.splitlines()
    assert len(mount_lines) >= 2
    device = mount_lines[-1].split()[0]
    result = subprocess.run(
        ("diskutil", "info", "-plist", device),
        check=True,
        capture_output=True,
    )
    decoded = plistlib.loads(result.stdout)
    assert isinstance(decoded, dict)
    physical_candidates: list[str] = []
    stores = decoded.get("APFSPhysicalStores")
    if isinstance(stores, list):
        for store in stores:
            if not isinstance(store, dict):
                continue
            physical_store = store.get("APFSPhysicalStore") or store.get("DeviceIdentifier")
            if isinstance(physical_store, str):
                physical_candidates.append(physical_store)
    for key in ("ParentWholeDisk", "DeviceIdentifier"):
        value = decoded.get(key)
        if not physical_candidates and isinstance(value, str):
            physical_candidates.append(value)
    whole_disks = sorted(
        {
            match.group(1)
            for candidate in physical_candidates
            if (match := re.match(r"^(disk[0-9]+)", candidate)) is not None
        }
    )
    assert whole_disks, f"diskutil did not identify the physical store for {path}"
    encrypted = any(decoded.get(key) is True for key in ("Encrypted", "Encryption", "FileVault"))
    return HostMedium("+".join(whole_disks), encrypted)


def _linux_medium(path: Path) -> HostMedium:
    source_result = subprocess.run(
        ("findmnt", "-n", "-o", "SOURCE", "--target", str(path)),
        check=True,
        capture_output=True,
        text=True,
    )
    source = source_result.stdout.strip()
    block_result = subprocess.run(
        ("lsblk", "--json", "-p", "-o", "PATH,PKNAME,TYPE,FSTYPE"),
        check=True,
        capture_output=True,
        text=True,
    )
    decoded: object = json.loads(block_result.stdout)
    assert isinstance(decoded, dict)
    nodes: dict[str, JsonObject] = {}

    def visit(raw_nodes: object) -> None:
        if not isinstance(raw_nodes, list):
            return
        for raw_node in raw_nodes:
            if not isinstance(raw_node, dict):
                continue
            node = cast(JsonObject, raw_node)
            device_path = node.get("path")
            if isinstance(device_path, str):
                nodes[device_path] = node
            visit(node.get("children"))

    visit(decoded.get("blockdevices"))
    assert source in nodes, f"cannot map mounted source {source!r} to a block device"
    current = nodes[source]
    encrypted = False
    while True:
        encrypted = encrypted or current.get("type") == "crypt"
        encrypted = encrypted or current.get("fstype") == "crypto_LUKS"
        parent = current.get("pkname")
        if not isinstance(parent, str) or not parent:
            break
        parent_path = parent if parent.startswith("/") else f"/dev/{parent}"
        assert parent_path in nodes, f"cannot resolve physical parent {parent_path!r}"
        current = nodes[parent_path]
    physical = current.get("path")
    assert isinstance(physical, str) and physical
    return HostMedium(physical, encrypted)


def _host_medium(path: Path) -> HostMedium:
    if sys.platform == "darwin":
        return _mac_medium(path)
    if sys.platform.startswith("linux"):
        return _linux_medium(path)
    raise AssertionError(f"no accepted physical-store/encryption probe for {sys.platform}")


@contextmanager
def _real_recovery_directory(primary_root: Path) -> Iterator[Path]:
    configured = os.environ.get("NODETRUST_TEST_RECOVERY_ROOT")
    if not configured:
        pytest.skip(
            "real completion drills require NODETRUST_TEST_RECOVERY_ROOT on an encrypted "
            "physically distinct medium"
        )
    configured_root = Path(configured).resolve(strict=True)
    primary = _host_medium(primary_root)
    recovery = _host_medium(configured_root)
    assert primary.physical_store_id != recovery.physical_store_id, (
        "NODETRUST_TEST_RECOVERY_ROOT must be on a physically distinct store, not another "
        "path or partition on the primary disk"
    )
    assert recovery.encrypted, "NODETRUST_TEST_RECOVERY_ROOT encryption must be host-verifiable"
    with tempfile.TemporaryDirectory(prefix="nodetrust-beh035-", dir=configured_root) as temporary:
        yield Path(temporary)


def _manager(
    surface: ModuleType,
    database_url: str,
    artifact_root: Path,
    recovery_root: Path,
    *,
    fault_injector: FaultInjector | None = None,
) -> object:
    manager_type = cast(type[Any], getattr(surface, "RecoveryManager"))
    return manager_type(
        database_url,
        artifact_root,
        recovery_root,
        fault_injector=fault_injector,
    )


def _create_checkpoint(manager: object, fixture: BatchFixture) -> JsonObject:
    method = cast(Callable[..., object], getattr(manager, "create_checkpoint"))
    result = method(fixture.run_id, fixture.config_hash)
    assert isinstance(result, dict), "create_checkpoint returns the closed CTR-026 manifest"
    return cast(JsonObject, result)


def _error_text(error: psycopg.Error) -> str:
    primary = error.diag.message_primary or ""
    detail = error.diag.message_detail or ""
    return f"{primary} {detail} {error}".lower()


def test_storage_publishes_the_m1_commit_and_recovery_surface() -> None:
    defects = _surface_defects()
    assert not defects, "T102 must provide one importable public storage surface: " + "; ".join(
        defects
    )


def test_commit_batch_oracle_is_closed_and_preserves_ctr_007() -> None:
    fixture = _accepted_batch()
    batch = fixture.batch
    assert set(batch) == COMMIT_BATCH_FIELDS
    signed_claimset = cast(JsonObject, batch["signed_claimset"])
    payload = cast(JsonObject, signed_claimset["payload"])
    assert set(payload) == {
        "as_of",
        "claims",
        "claimset_id",
        "document_versions",
        "evidence",
        "producer_config_hash",
        "producer_id",
        "run_id",
    }
    assert payload["document_versions"] == [{"document_version_id": fixture.document_version_id}]
    assert "source_records" not in signed_claimset
    assert "judged_evidence" not in signed_claimset

    source = cast(JsonObject, cast(list[object], batch["source_records"])[0])
    document = cast(JsonObject, cast(list[object], batch["document_versions"])[0])
    proposal = cast(JsonObject, cast(list[object], payload["evidence"])[0])
    judged = cast(JsonObject, cast(list[object], batch["judged_evidence"])[0])
    fact = cast(JsonObject, cast(list[object], batch["fact_projections"])[0])
    decision = cast(JsonObject, cast(list[object], batch["decision_events"])[0])
    assert source["source_id"] == document["source_id"] == proposal["source_id"]
    assert document["document_version_id"] == proposal["document_version_id"]
    assert proposal["document_version_id"] == judged["document_version_id"]
    for field in ("evidence_id", "start_offset", "end_offset", "quoted_text"):
        assert proposal[field] == judged[field]
    assert fact["evidence_ids"] == [judged["evidence_id"]]
    assert cast(JsonObject, decision["evidence_assessment"])["evidence_refs"] == [
        judged["evidence_id"]
    ]
    assert decision["extractor_provider"] != decision["judge_provider"]


def test_checkpoint_fault_oracle_covers_the_accepted_failure_points() -> None:
    assert EARLY_INTERRUPTION_POINTS + CHECKPOINT_FAULTS + (
        "before_graph_projection_completion",
    ) == (
        "after_claimset_publication",
        "after_database_outbox_commit",
        "during_archive_creation",
        "during_second_medium_copy",
        "after_manifest_publication",
        "before_graph_projection_completion",
    )


def test_migration_pushes_commit_invariants_below_the_python_layer(
    storage_surface: ModuleType,
) -> None:
    del storage_surface
    migration = M1_MIGRATION.read_text(encoding="utf-8")
    normalized = re.sub(r"--[^\n]*", "", migration).lower()
    for function_name in (
        "commit_claimset",
        "retire_fact",
        "resolve_entity",
        "record_follow_up",
    ):
        definition = re.search(
            rf"create\s+(?:or\s+replace\s+)?function\s+"
            rf"(?:[a-z_][a-z0-9_]*\.)?{function_name}\b"
            rf"(?P<body>.*?)(?=create\s+(?:or\s+replace\s+)?function|\Z)",
            normalized,
            flags=re.DOTALL,
        )
        assert definition is not None, f"missing {function_name} SECURITY DEFINER function"
        assert "security definer" in definition.group("body")
    function_bodies = re.findall(
        r"create\s+(?:or\s+replace\s+)?function\b(?P<body>.*?)"
        r"(?=create\s+(?:or\s+replace\s+)?function|\Z)",
        normalized,
        flags=re.DOTALL,
    )
    assert any(
        "security definer" in body
        and all(term in body for term in ("checkpointing", "completed", "recovery_checkpoint"))
        for body in function_bodies
    ), "one SECURITY DEFINER transition must bind completed to a verified checkpoint"
    assert re.search(r"exclude\s+using\s+gist", normalized)
    assert "fact_evidence" in normalized and "on delete restrict" in normalized
    assert "outbox_events" in normalized
    assert not re.search(
        r"grant\s+(?:insert|update|delete|all).*?on.*?"
        r"(?:fact_versions|entities|claims).*?to\s+nodetrust_",
        normalized,
        flags=re.DOTALL,
    )


def test_recovery_constructor_cannot_accept_caller_attested_medium_claims(
    storage_surface: ModuleType, tmp_path: Path
) -> None:
    manager_type = cast(type[Any], getattr(storage_surface, "RecoveryManager"))
    parameters = inspect.signature(manager_type).parameters
    assert all(
        parameter.kind is not inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    )
    assert not {
        "medium_attestation",
        "medium_probe",
        "physical_store_id",
        "encryption_verified",
        "preflight",
    }.intersection(parameters)
    with pytest.raises(TypeError):
        manager_type(
            "postgresql://invalid.invalid/nodetrust",
            tmp_path / "primary",
            tmp_path / "recovery",
            medium_attestation={
                "physical_store_id": "caller-claimed",
                "encryption_verified": True,
            },
        )


def test_valid_commit_persists_lineage_fact_and_outbox_atomically(
    storage_surface: ModuleType, live_database: str
) -> None:
    database_url = live_database
    fixture = _accepted_batch("atomic-success")
    original_signed_claimset = copy.deepcopy(fixture.batch["signed_claimset"])
    before = _table_counts(database_url)
    _commit(storage_surface, database_url, fixture.batch)
    after = _table_counts(database_url)

    assert fixture.batch["signed_claimset"] == original_signed_claimset
    for table in (
        "sources",
        "document_versions",
        "evidence_spans",
        "claims",
        "decision_events",
        "fact_versions",
        "fact_evidence",
    ):
        assert after[table] == before[table] + 1, table
    assert after["outbox_events"] > before["outbox_events"]
    assert _state_name(_run_state(database_url, fixture.run_id)) == "checkpointing"


LINEAGE_MUTATIONS = (
    "missing_source",
    "document_source_mismatch",
    "missing_judged_evidence",
    "duplicate_judged_evidence",
    "judged_document_mismatch",
    "non_entailed_fact_evidence",
    "same_provider",
)


@settings(
    derandomize=True,
    max_examples=len(LINEAGE_MUTATIONS),
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(mutation=st.sampled_from(LINEAGE_MUTATIONS))
def test_invalid_commit_batch_rolls_back_every_effect(
    storage_surface: ModuleType,
    live_database: str,
    mutation: str,
) -> None:
    database_url = live_database
    fixture = _accepted_batch(f"invalid-{mutation}")
    batch = copy.deepcopy(fixture.batch)
    if mutation == "missing_source":
        batch["source_records"] = []
    elif mutation == "document_source_mismatch":
        document = cast(JsonObject, cast(list[object], batch["document_versions"])[0])
        document["source_id"] = _stable_id("unsupplied-source")
    elif mutation == "missing_judged_evidence":
        batch["judged_evidence"] = []
    elif mutation == "duplicate_judged_evidence":
        judged_list = cast(list[object], batch["judged_evidence"])
        judged_list.append(copy.deepcopy(judged_list[0]))
    elif mutation == "judged_document_mismatch":
        mismatched_evidence = cast(JsonObject, cast(list[object], batch["judged_evidence"])[0])
        mismatched_evidence["document_version_id"] = _stable_id("unsupplied-document")
    elif mutation == "non_entailed_fact_evidence":
        non_entailed_evidence = cast(JsonObject, cast(list[object], batch["judged_evidence"])[0])
        cast(JsonObject, non_entailed_evidence["entailment"])["verdict"] = "not_entailed"
    elif mutation == "same_provider":
        decision = cast(JsonObject, cast(list[object], batch["decision_events"])[0])
        decision["judge_provider"] = decision["extractor_provider"]
        colliding_evidence = cast(JsonObject, cast(list[object], batch["judged_evidence"])[0])
        cast(JsonObject, colliding_evidence["entailment"])["judge_provider"] = decision[
            "extractor_provider"
        ]
    else:  # pragma: no cover - sampled from the closed mutation roster
        raise AssertionError(mutation)

    before = _table_counts(database_url)
    with pytest.raises(psycopg.Error) as captured:
        _commit(storage_surface, database_url, batch)
    assert _table_counts(database_url) == before
    message = _error_text(captured.value)
    expected_terms = {
        "missing_source": ("source", "lineage"),
        "document_source_mismatch": ("source", "lineage"),
        "missing_judged_evidence": ("evidence", "bijection"),
        "duplicate_judged_evidence": ("evidence", "duplicate", "bijection"),
        "judged_document_mismatch": ("document", "lineage"),
        "non_entailed_fact_evidence": ("entailed", "evidence"),
        "same_provider": ("provider", "judge"),
    }[mutation]
    assert any(term in message for term in expected_terms), message


@settings(
    derandomize=True,
    max_examples=5,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(overlap_days=st.integers(min_value=1, max_value=365))
def test_belief_period_overlap_is_structurally_rejected(
    storage_surface: ModuleType,
    live_database: str,
    overlap_days: int,
) -> None:
    database_url = live_database
    original = _accepted_batch(f"belief-{overlap_days}-original")
    _commit(storage_surface, database_url, original.batch)
    overlapping = _accepted_batch(f"belief-{overlap_days}-overlap")
    fact = cast(
        JsonObject,
        cast(list[object], overlapping.batch["fact_projections"])[0],
    )
    original_fact = cast(
        JsonObject,
        cast(list[object], original.batch["fact_projections"])[0],
    )
    fact.update(
        {
            "fact_id": original.fact_id,
            "version_no": 2,
            "subject_id": original_fact["subject_id"],
            "predicate": original_fact["predicate"],
            "object_id": original_fact["object_id"],
            "recorded_from": (
                datetime.fromisoformat(FIXED_AT.replace("Z", "+00:00"))
                + timedelta(days=overlap_days)
            ).isoformat(),
        }
    )
    decision = cast(
        JsonObject,
        cast(list[object], overlapping.batch["decision_events"])[0],
    )
    decision["accepted_fact_refs"] = [original.fact_id]
    before = _table_counts(database_url)
    with pytest.raises(psycopg.Error) as captured:
        _commit(storage_surface, database_url, overlapping.batch)
    assert _table_counts(database_url) == before
    assert any(term in _error_text(captured.value) for term in ("overlap", "belief"))


def test_semantic_replay_with_a_new_run_envelope_is_idempotent(
    storage_surface: ModuleType, live_database: str
) -> None:
    database_url = live_database
    fixture = _accepted_batch("semantic-replay")
    _commit(storage_surface, database_url, fixture.batch)
    before_replay = _table_counts(database_url)
    replay = copy.deepcopy(fixture.batch)
    replay_run_id = _stable_id("semantic-replay:new-run")
    replay_claimset_id = _stable_id("semantic-replay:new-claimset")
    signed = cast(JsonObject, replay["signed_claimset"])
    envelope = cast(JsonObject, signed["envelope"])
    protected = cast(JsonObject, envelope["protected"])
    payload = cast(JsonObject, signed["payload"])
    protected["run_id"] = replay_run_id
    protected["claimset_id"] = replay_claimset_id
    payload["run_id"] = replay_run_id
    payload["claimset_id"] = replay_claimset_id
    for claim in cast(list[JsonObject], payload["claims"]):
        claim["run_id"] = replay_run_id
    payload_bytes = _canonical_bytes(payload)
    protected["payload_digest"] = f"sha256:{_digest(payload_bytes)}"
    protected["payload_size"] = len(payload_bytes)
    decision = cast(JsonObject, cast(list[object], replay["decision_events"])[0])
    decision["run_id"] = replay_run_id
    fact = cast(JsonObject, cast(list[object], replay["fact_projections"])[0])
    fact["run_id"] = replay_run_id
    run_state = cast(JsonObject, replay["run_state"])
    run_state["run_id"] = replay_run_id
    run_state["attempt_number"] = 2
    run_state["predecessor_run_id"] = fixture.run_id

    _commit(storage_surface, database_url, replay)
    assert _table_counts(database_url) == before_replay


def test_absence_observation_cannot_retire_an_accepted_fact(
    storage_surface: ModuleType, live_database: str
) -> None:
    database_url = live_database
    fixture = _accepted_batch("absence-retirement")
    _commit(storage_surface, database_url, fixture.batch)
    before = _table_counts(database_url)
    with _role_connection(database_url, "nodetrust_committer") as connection:
        with pytest.raises(psycopg.Error) as captured:
            _call(
                storage_surface,
                "retire_fact",
                connection,
                fixture.fact_id,
                {
                    "kind": "absence_observation",
                    "evidence_id": fixture.evidence_id,
                    "observed_at": "2026-09-09T00:00:00Z",
                },
            )
    assert _table_counts(database_url) == before
    assert any(term in _error_text(captured.value) for term in ("positive", "absence", "retire"))


def test_follow_up_commits_decision_task_and_outbox_but_no_fact(
    storage_surface: ModuleType, live_database: str
) -> None:
    database_url = live_database
    fixture = _accepted_batch("follow-up")
    batch = copy.deepcopy(fixture.batch)
    task_id = _stable_id("follow-up:task")
    decision = cast(JsonObject, cast(list[object], batch["decision_events"])[0])
    decision.update(
        {
            "disposition": "follow_up",
            "reason_codes": ["insufficient_evidence"],
            "reason_detail": "A second independent source is required",
            "evidence_assessment": {
                "result": "insufficient",
                "evidence_refs": [fixture.evidence_id],
                "independence_groups": [f"origin:{fixture.source_id}"],
            },
            "follow_up_research_task_refs": [task_id],
        }
    )
    decision.pop("accepted_fact_refs")
    batch["fact_projections"] = []
    batch["follow_up_tasks"] = [
        {
            "task_id": task_id,
            "question": "Find an independent authoritative ownership record",
            "entity_id": None,
            "predicate_scope": ["OWNS"],
            "as_of": FIXED_AS_OF,
            "allowed_sources": ["government_list", "registry"],
            "freshness_target_days": 30,
            "reason": "targeted_followup",
            "budget": {
                "max_tokens_in": 1000,
                "max_tokens_out": 500,
                "max_cost_usd": 5.0,
                "max_tool_calls": 5,
                "max_wall_seconds": 60,
            },
            "run_id": fixture.run_id,
            "seed": 17,
        }
    ]
    before = _table_counts(database_url)
    _commit(storage_surface, database_url, batch)
    after = _table_counts(database_url)
    assert after["decision_events"] == before["decision_events"] + 1
    assert after["research_tasks"] == before["research_tasks"] + 1
    assert after["fact_versions"] == before["fact_versions"]
    assert after["outbox_events"] > before["outbox_events"]


def test_application_roles_have_no_direct_knowledge_table_dml(
    storage_surface: ModuleType, live_database: str
) -> None:
    del storage_surface
    database_url = live_database
    for role in APPLICATION_ROLES:
        for table in ("fact_versions", "entities", "claims"):
            with _role_connection(database_url, role) as connection:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    connection.execute(
                        sql.SQL("INSERT INTO {} DEFAULT VALUES").format(sql.Identifier(table))
                    )


def test_fact_evidence_fk_is_exactly_delete_restrict(
    storage_surface: ModuleType, live_database: str
) -> None:
    del storage_surface
    database_url = live_database
    with psycopg.connect(database_url) as connection:
        rows = connection.execute(
            """
            SELECT db_constraint.confdeltype
            FROM pg_catalog.pg_constraint AS db_constraint
            JOIN pg_catalog.pg_class AS source_relation
              ON source_relation.oid = db_constraint.conrelid
            JOIN pg_catalog.pg_class AS target_relation
              ON target_relation.oid = db_constraint.confrelid
            WHERE db_constraint.contype = 'f'
              AND source_relation.relname = 'fact_evidence'
              AND target_relation.relname = 'evidence_spans'
            """
        ).fetchall()
    assert rows == [("r",)], "fact_evidence must retain EvidenceSpan rows with ON DELETE RESTRICT"


def test_same_disk_or_unverified_recovery_target_never_completes(
    storage_surface: ModuleType,
    live_database: str,
    tmp_path: Path,
) -> None:
    database_url = live_database
    fixture = _accepted_batch("same-medium")
    _commit(storage_surface, database_url, fixture.batch)
    artifact_root = tmp_path / "primary" / "artifacts"
    recovery_root = tmp_path / "primary" / "recovery"
    _write_artifacts(artifact_root, fixture)
    recovery_root.mkdir(parents=True)
    manager = _manager(storage_surface, database_url, artifact_root, recovery_root)
    recovery_error = cast(type[BaseException], getattr(storage_surface, "RecoveryError"))
    with pytest.raises(recovery_error) as captured:
        _create_checkpoint(manager, fixture)
    _assert_actionable_recovery_error(captured.value)
    assert _state_name(_run_state(database_url, fixture.run_id)) != "completed"
    assert not _published_manifests(recovery_root)


def _assert_verified_manifest(manifest: JsonObject) -> None:
    schema = cast(
        JsonObject,
        json.loads(RECOVERY_SCHEMA.read_text(encoding="utf-8")),
    )
    assert set(manifest) == set(cast(JsonObject, schema["properties"]))
    assert manifest["status"] == "verified"
    assert manifest["restorable"] is True
    assert manifest["invalidation"] is None
    failure_domain = cast(JsonObject, manifest["failure_domain"])
    primary = cast(JsonObject, failure_domain["primary_store"])
    recovery = cast(JsonObject, failure_domain["recovery_store"])
    assert primary["physical_store_id"] != recovery["physical_store_id"]
    assert cast(JsonObject, recovery["encryption"])["status"] == "verified"
    assert cast(JsonObject, failure_domain["preflight"])["encryption_verified"] is True
    verification = cast(JsonObject, manifest["verification"])
    assert all(
        value is True
        for key, value in verification.items()
        if key != "status" and key != "verified_at"
    )
    publication = cast(JsonObject, manifest["publication"])
    assert publication["status"] == "published"
    assert publication["method"] == "atomic_rename"
    assert publication["manifest_published_last"] is True
    assert (
        publication["manifest_publication_sequence"] > publication["content_publication_sequence"]
    )
    copy_verification = cast(JsonObject, manifest["copy_verification"])
    proofs = [
        cast(JsonObject, copy_verification["archive"]),
        cast(JsonObject, copy_verification["artifact_root"]),
        *cast(list[JsonObject], copy_verification["artifacts"]),
    ]
    for proof in proofs:
        assert proof["expected_digest"] == proof["read_back_digest"]
        assert proof["expected_size_bytes"] == proof["read_back_size_bytes"]
        assert proof["result"] == "match"


def test_real_distinct_encrypted_checkpoint_is_published_last_and_restores(
    storage_surface: ModuleType,
    database_factory: DatabaseFactory,
    live_database: str,
    tmp_path: Path,
) -> None:
    database_url = live_database
    destination_url = database_factory.create(migrate=False)
    fixture = _accepted_batch("real-recovery")
    _commit(storage_surface, database_url, fixture.batch)
    source_counts = _table_counts(database_url)
    artifact_root = tmp_path / "artifacts"
    restored_artifact_root = tmp_path / "restored-artifacts"
    _write_artifacts(artifact_root, fixture)
    with _real_recovery_directory(artifact_root) as recovery_root:
        manager = _manager(storage_surface, database_url, artifact_root, recovery_root)
        manifest = _create_checkpoint(manager, fixture)
        _assert_verified_manifest(manifest)
        published = _published_manifests(recovery_root)
        assert len(published) == 1
        assert published[0][1] == manifest
        assert not published[0][0].is_symlink()
        assert _state_name(_run_state(database_url, fixture.run_id)) == "completed"

        graph_rebuilder = GraphRebuildRecorder(
            observed_start_event_id=0,
            observed_through_event_id=cast(int, manifest["outbox_high_water_mark"]),
            observed_semantic_digest=_expected_graph_semantic_digest(fixture),
            calls=[],
        )
        restore = cast(Callable[..., object], getattr(manager, "restore_latest"))
        restore(destination_url, restored_artifact_root, graph_rebuilder)
        assert _table_counts(destination_url) == source_counts
        assert graph_rebuilder.calls == [(0, cast(int, manifest["outbox_high_water_mark"]))], (
            "derived graph rebuild must cover event zero through the archived high-water mark"
        )
        for artifact_id, content in fixture.artifact_bytes.items():
            assert artifact_id
            assert any(
                candidate.is_file() and _digest(candidate.read_bytes()) == _digest(content)
                for candidate in restored_artifact_root.rglob("*")
            )


@pytest.mark.parametrize("fault_point", CHECKPOINT_FAULTS)
def test_checkpoint_fault_is_fail_closed_and_retryable(
    storage_surface: ModuleType,
    live_database: str,
    tmp_path: Path,
    fault_point: str,
) -> None:
    database_url = live_database
    fixture = _accepted_batch(f"fault-{fault_point}")
    _commit(storage_surface, database_url, fixture.batch)
    artifact_root = tmp_path / fault_point / "artifacts"
    _write_artifacts(artifact_root, fixture)
    with _real_recovery_directory(artifact_root) as recovery_root:
        injector = FaultInjector(fault_point, [])
        manager = _manager(
            storage_surface,
            database_url,
            artifact_root,
            recovery_root,
            fault_injector=injector,
        )
        recovery_error = cast(type[BaseException], getattr(storage_surface, "RecoveryError"))
        with pytest.raises(recovery_error) as captured:
            _create_checkpoint(manager, fixture)
        assert fault_point in injector.seen
        _assert_actionable_recovery_error(captured.value)
        assert _state_name(_run_state(database_url, fixture.run_id)) != "completed"
        published = _published_manifests(recovery_root)
        if fault_point == "after_manifest_publication":
            assert len(published) == 1
        else:
            assert not published

        retry_manager = _manager(storage_surface, database_url, artifact_root, recovery_root)
        manifest = _create_checkpoint(retry_manager, fixture)
        _assert_verified_manifest(manifest)
        assert _state_name(_run_state(database_url, fixture.run_id)) == "completed"


def test_interrupted_run_resumes_as_a_new_replay_attempt(
    storage_surface: ModuleType,
    live_database: str,
    tmp_path: Path,
) -> None:
    database_url = live_database
    fixture = _accepted_batch("interrupted-replay")
    _commit(storage_surface, database_url, fixture.batch)
    artifact_root = tmp_path / "artifacts"
    recovery_root = tmp_path / "same-disk-recovery"
    _write_artifacts(artifact_root, fixture)
    recovery_root.mkdir()
    manager = _manager(storage_surface, database_url, artifact_root, recovery_root)
    resume = cast(Callable[[str], object], getattr(manager, "resume_interrupted"))
    envelope = resume(fixture.run_id)
    assert isinstance(envelope, dict)
    replay = cast(JsonObject, envelope)
    assert replay["run_id"] != fixture.run_id
    assert replay["predecessor_run_id"] == fixture.run_id
    assert replay["attempt_number"] == 2
    execution = cast(JsonObject, replay["execution"])
    assert execution == {
        "mode": "replay",
        "replay_of": fixture.run_id,
        "network_egress": "denied",
        "exact_recording_lookup": True,
        "live_fallback": False,
    }
    assert _state_name(_run_state(database_url, fixture.run_id)) != "completed"


def test_claimset_only_interruption_replays_without_a_knowledge_write(
    storage_surface: ModuleType,
    live_database: str,
    tmp_path: Path,
) -> None:
    fixture = _accepted_batch("claimset-only-interruption")
    artifact_root = tmp_path / "claimset-artifacts"
    recovery_root = tmp_path / "same-disk-recovery"
    claimset_bytes = fixture.artifact_bytes[fixture.claimset_id]
    claimset_digest = _digest(claimset_bytes)
    claimset_path = artifact_root / "objects" / claimset_digest[:2] / claimset_digest
    claimset_path.parent.mkdir(parents=True)
    claimset_path.write_bytes(claimset_bytes)
    claimset_path.chmod(0o444)
    recovery_root.mkdir()
    before = _table_counts(live_database)
    manager = _manager(storage_surface, live_database, artifact_root, recovery_root)
    resume = cast(Callable[[str], object], getattr(manager, "resume_interrupted"))
    envelope = resume(fixture.run_id)
    assert isinstance(envelope, dict)
    replay = cast(JsonObject, envelope)
    assert replay["run_id"] != fixture.run_id
    assert replay["predecessor_run_id"] == fixture.run_id
    assert cast(JsonObject, replay["execution"])["mode"] == "replay"
    assert _table_counts(live_database) == before


def test_restore_projection_fault_retries_from_event_zero(
    storage_surface: ModuleType,
    database_factory: DatabaseFactory,
    live_database: str,
    tmp_path: Path,
) -> None:
    database_url = live_database
    destination_url = database_factory.create(migrate=False)
    retry_destination_url = database_factory.create(migrate=False)
    fixture = _accepted_batch("projection-fault")
    _commit(storage_surface, database_url, fixture.batch)
    artifact_root = tmp_path / "artifacts"
    _write_artifacts(artifact_root, fixture)
    with _real_recovery_directory(artifact_root) as recovery_root:
        manager = _manager(storage_surface, database_url, artifact_root, recovery_root)
        manifest = _create_checkpoint(manager, fixture)

        seen: list[tuple[int, int]] = []

        def fail_projection(
            start_event_id: int,
            through_event_id: int,
        ) -> GraphRecoveryMeasurement:
            seen.append((start_event_id, through_event_id))
            raise InjectedCheckpointFault("before_graph_projection_completion")

        restore = cast(Callable[..., object], getattr(manager, "restore_latest"))
        with pytest.raises(InjectedCheckpointFault):
            restore(destination_url, tmp_path / "failed-restore", fail_projection)
        assert seen == [(0, cast(int, manifest["outbox_high_water_mark"]))]
        assert _state_name(_run_state(database_url, fixture.run_id)) == "completed"

        recorder = GraphRebuildRecorder(
            observed_start_event_id=0,
            observed_through_event_id=cast(int, manifest["outbox_high_water_mark"]),
            observed_semantic_digest=_expected_graph_semantic_digest(fixture),
            calls=[],
        )
        restore(retry_destination_url, tmp_path / "retry-restore", recorder)
        assert recorder.calls == [(0, cast(int, manifest["outbox_high_water_mark"]))]
