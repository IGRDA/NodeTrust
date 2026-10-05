"""BEH-004/BEH-005 PostgreSQL acceptance tests for retained fact history."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import psycopg
import pytest
from psycopg import Connection, sql
from psycopg.conninfo import make_conninfo

storage = importlib.import_module("nodetrust_storage")

JsonObject = dict[str, Any]

FACT_ID = UUID("11000000-0000-4000-8000-000000000001")
SUBJECT_ID = UUID("11000000-0000-4000-8000-000000000002")
OBJECT_ID = UUID("11000000-0000-4000-8000-000000000003")
SOURCE_ID = UUID("11000000-0000-4000-8000-000000000004")
PREDICATE = "DIRECTOR_OF"

INITIAL_RECORDED_FROM = datetime.fromisoformat("2026-07-05T09:00:00+00:00")
CORRECTION_RECORDED_FROM = datetime.fromisoformat("2026-07-20T14:30:00+00:00")
BEFORE_CORRECTION = datetime.fromisoformat("2026-07-10T00:00:00+00:00")
AFTER_CORRECTION = datetime.fromisoformat("2026-07-21T00:00:00+00:00")
WORLD_DATE = date(2026, 7, 2)


class FactHistoryRecord(Protocol):
    fact_id: UUID
    version_no: int
    subject_id: UUID
    predicate: str
    object_id: UUID
    valid_from: date | None
    valid_to: date | None
    recorded_from: datetime
    recorded_to: datetime | None
    status: str
    change_op: str
    evidence_ids: Sequence[UUID]
    policy_version: str
    extractor_version: str
    taxonomy_version: str
    retirement_evidence_id: UUID | None


class DeltaContextRecord(Protocol):
    fact_id: UUID
    valid_at: date
    before_recorded_at: datetime
    after_recorded_at: datetime
    before: FactHistoryRecord | None
    after: FactHistoryRecord | None


class AbsenceObservationRecord(Protocol):
    observation_id: UUID
    prior_fact_id: UUID
    entity_id: UUID
    predicate: str
    observed_at: datetime
    source_id: UUID
    document_version_id: UUID
    coverage: str
    note: str
    follow_up_task_id: UUID | None


class StorageSurface(Protocol):
    def apply_migrations(self, connection: Connection[Any]) -> object: ...

    def commit_claimset(self, connection: Connection[Any], commit_batch: JsonObject) -> object: ...

    def get_fact_history(
        self, connection: Connection[Any], fact_id: UUID
    ) -> Sequence[FactHistoryRecord]: ...

    def get_fact_at(
        self,
        connection: Connection[Any],
        fact_id: UUID,
        *,
        valid_at: date,
        recorded_at: datetime,
    ) -> FactHistoryRecord | None: ...

    def get_delta_context(
        self,
        connection: Connection[Any],
        fact_id: UUID,
        *,
        valid_at: date,
        before: datetime,
        after: datetime,
    ) -> DeltaContextRecord: ...

    def list_absence_observations(
        self, connection: Connection[Any], fact_id: UUID
    ) -> Sequence[AbsenceObservationRecord]: ...


@contextmanager
def _knowledge_scenario(
    surface: StorageSurface,
) -> Iterator[tuple[str, ScenarioIds]]:
    with _isolated_database(surface) as database_url:
        ids = _seed_knowledge(surface, database_url)
        yield database_url, ids


@contextmanager
def _isolated_database(surface: StorageSurface) -> Iterator[str]:
    base_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if base_url is None:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for PostgreSQL integration tests")

    admin_url = make_conninfo(base_url, dbname="postgres")
    database_name = f"nodetrust_t116_{uuid4().hex}"

    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))

    isolated_url = make_conninfo(base_url, dbname=database_name)
    try:
        with psycopg.connect(isolated_url, autocommit=True) as bootstrap:
            surface.apply_migrations(bootstrap)
        yield isolated_url
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database_name))
            )


@contextmanager
def _api_connection(database_url: str) -> Iterator[Connection[Any]]:
    with psycopg.connect(database_url) as connection:
        connection.execute("SET ROLE nodetrust_api")
        yield connection


class ScenarioIds:
    def __init__(
        self,
        *,
        initial_evidence_id: UUID,
        correction_evidence_id: UUID,
        correction_document_version_id: UUID,
        observation_ids: tuple[UUID, UUID],
    ) -> None:
        self.initial_evidence_id = initial_evidence_id
        self.correction_evidence_id = correction_evidence_id
        self.correction_document_version_id = correction_document_version_id
        self.observation_ids = observation_ids


def _seed_knowledge(surface: StorageSurface, database_url: str) -> ScenarioIds:
    initial_evidence_id = uuid5(NAMESPACE_URL, "T116 evidence initial")
    correction_evidence_id = uuid5(NAMESPACE_URL, "T116 evidence correction")
    initial_document_version_id = uuid5(NAMESPACE_URL, "T116 document initial")
    correction_document_version_id = uuid5(NAMESPACE_URL, "T116 document correction")

    initial_batch = _accepted_batch(
        run_id=uuid5(NAMESPACE_URL, "T116 run initial"),
        claim_id=uuid5(NAMESPACE_URL, "T116 claim initial"),
        decision_id=uuid5(NAMESPACE_URL, "T116 decision initial"),
        evidence_id=initial_evidence_id,
        document_version_id=initial_document_version_id,
        document_id=uuid5(NAMESPACE_URL, "T116 document identity initial"),
        fact_version=1,
        fact_valid_from=date(2026, 7, 1),
        recorded_from=INITIAL_RECORDED_FROM,
        recorded_to=None,
        status="accepted",
        change_op="create",
        policy_version="policy-1",
        extractor_version="extractor-1",
        text="The filing says Alice became a director on 1 July 2026.",
    )
    correction_batch = _accepted_batch(
        run_id=uuid5(NAMESPACE_URL, "T116 run correction"),
        claim_id=uuid5(NAMESPACE_URL, "T116 claim correction"),
        decision_id=uuid5(NAMESPACE_URL, "T116 decision correction"),
        evidence_id=correction_evidence_id,
        document_version_id=correction_document_version_id,
        document_id=uuid5(NAMESPACE_URL, "T116 document identity correction"),
        fact_version=2,
        fact_valid_from=date(2026, 6, 15),
        recorded_from=CORRECTION_RECORDED_FROM,
        recorded_to=None,
        status="accepted",
        change_op="supersede",
        policy_version="policy-2",
        extractor_version="extractor-2",
        text="A corrected filing says Alice became a director on 15 June 2026.",
    )

    observation_ids = (
        uuid5(NAMESPACE_URL, "T116 absence first"),
        uuid5(NAMESPACE_URL, "T116 absence second"),
    )
    with psycopg.connect(database_url) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        surface.commit_claimset(connection, initial_batch)
        connection.commit()
        surface.commit_claimset(connection, correction_batch)
        connection.commit()

        # DB-002 defines no write function for auxiliary absence observations. The
        # isolated owner fixture seeds only that read model; facts above still enter
        # exclusively through the production SECURITY DEFINER commit function.
        connection.execute("RESET ROLE")
        with connection.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO public.absence_observations (
                    observation_id,
                    prior_fact_id,
                    entity_id,
                    predicate,
                    observed_at,
                    source_id,
                    document_version_id,
                    coverage,
                    note,
                    follow_up_task_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        observation_ids[1],
                        FACT_ID,
                        SUBJECT_ID,
                        PREDICATE,
                        datetime.fromisoformat("2026-07-27T11:00:00+00:00"),
                        SOURCE_ID,
                        correction_document_version_id,
                        "complete official leadership roster",
                        "The expected director was not present; this is not ending evidence.",
                        None,
                    ),
                    (
                        observation_ids[0],
                        FACT_ID,
                        SUBJECT_ID,
                        PREDICATE,
                        datetime.fromisoformat("2026-07-25T08:00:00+00:00"),
                        SOURCE_ID,
                        correction_document_version_id,
                        "complete official leadership roster",
                        "The expected director was not present; targeted follow-up is warranted.",
                        None,
                    ),
                ],
            )
        connection.commit()

    return ScenarioIds(
        initial_evidence_id=initial_evidence_id,
        correction_evidence_id=correction_evidence_id,
        correction_document_version_id=correction_document_version_id,
        observation_ids=observation_ids,
    )


def _accepted_batch(
    *,
    run_id: UUID,
    claim_id: UUID,
    decision_id: UUID,
    evidence_id: UUID,
    document_version_id: UUID,
    document_id: UUID,
    fact_version: int,
    fact_valid_from: date,
    recorded_from: datetime,
    recorded_to: datetime | None,
    status: str,
    change_op: str,
    policy_version: str,
    extractor_version: str,
    text: str,
) -> JsonObject:
    recorded_from_text = recorded_from.isoformat().replace("+00:00", "Z")
    recorded_to_text = (
        None if recorded_to is None else recorded_to.isoformat().replace("+00:00", "Z")
    )
    config_hash = _hex_digest("T116 run configuration")
    semantic_artifact = {
        "object_id": str(OBJECT_ID),
        "predicate": PREDICATE,
        "subject_id": str(SUBJECT_ID),
        "valid_from": fact_valid_from.isoformat(),
    }
    canonical_semantic_artifact = json.dumps(
        semantic_artifact, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode()
    semantic_claim_digest = hashlib.sha256(canonical_semantic_artifact).hexdigest()
    claimset_id = uuid5(NAMESPACE_URL, f"T116 claimset {claim_id}")
    retrieval_context: JsonObject = {
        "request_id": str(uuid5(NAMESPACE_URL, f"T116 request {document_version_id}")),
        "request_digest": f"sha256:{_hex_digest(f'T116 request {document_version_id}')}",
        "mode": "synthetic",
        "world_clock_as_of": recorded_from_text,
        "locator": f"https://example.test/filings/{document_id}",
        "adapter_id": "synthetic-filing",
        "adapter_version": "1.0.0",
        "ingress_port": "Source",
    }
    content_digest = f"sha256:{hashlib.sha256(text.encode()).hexdigest()}"
    document_version: JsonObject = {
        "document_version_id": str(document_version_id),
        "document_id": str(document_id),
        "source_id": str(SOURCE_ID),
        "content_digest": content_digest,
        "blob_ref": f"blob:{content_digest}",
        "retrieval_context": retrieval_context,
        "published_at": recorded_from_text,
        "published_at_unknown_reason": None,
        "fetched_at": recorded_from_text,
        "valid_from": fact_valid_from.isoformat(),
        "valid_to": None,
        "valid_from_unknown_reason": None,
        "recorded_from": recorded_from_text,
        "recorded_to": None,
        "media_type": "text/plain",
        "charset": "utf-8",
        "byte_size": len(text.encode()),
        "parser_version": "plain-text-1",
        "integrity": {
            "algorithm": "sha-256",
            "verified_content_digest": content_digest,
            "verified_at": recorded_from_text,
            "verifier_id": "t116-fixture",
        },
    }
    evidence_proposal: JsonObject = {
        "evidence_id": str(evidence_id),
        "document_version_id": str(document_version_id),
        "source_id": str(SOURCE_ID),
        "start_offset": 0,
        "end_offset": len(text),
        "offset_coordinate_system": "unicode_code_point",
        "offset_interval": "half_open",
        "quoted_text": text,
        "retrieval_context": retrieval_context,
        "fetched_at": recorded_from_text,
        "published_at": recorded_from_text,
        "published_at_unknown_reason": None,
        "extractor_provider": "mistral",
        "extractor_model": "extractor-model",
        "extractor_version": extractor_version,
        "prompt_version": "extract-prompt-1",
    }
    claim: JsonObject = {
        "claim_id": str(claim_id),
        "subject_ref": {"kind": "resolved", "entity_id": str(SUBJECT_ID)},
        "predicate": PREDICATE,
        "object_ref": {"kind": "resolved", "entity_id": str(OBJECT_ID)},
        "valid_from": fact_valid_from.isoformat(),
        "valid_to": None,
        "date_unknown_reason": None,
        "fact_or_inference": "fact",
        "evidence_ids": [str(evidence_id)],
        "extractor_provider": "mistral",
        "extractor_version": extractor_version,
        "extractor_model": "extractor-model",
        "prompt_version": "extract-prompt-1",
        "run_id": str(run_id),
        "semantic_digest": semantic_claim_digest,
    }
    payload: JsonObject = {
        "claimset_id": str(claimset_id),
        "run_id": str(run_id),
        "producer_id": "t116-producer",
        "producer_config_hash": config_hash,
        "as_of": recorded_from.date().isoformat(),
        "claims": [claim],
        "evidence": [evidence_proposal],
        "document_versions": [{"document_version_id": str(document_version_id)}],
    }
    canonical_payload = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode()
    payload_digest = hashlib.sha256(canonical_payload).hexdigest()
    semantic_artifact_digest = semantic_claim_digest
    semantic_artifact_id = uuid5(NAMESPACE_URL, f"T116 semantic artifact {claimset_id}")
    signed_claimset: JsonObject = {
        "envelope": {
            "protected": {
                "artifact_type": "nodetrust.claimset",
                "schema_version": 1,
                "semantic_projection_version": 1,
                "canonicalization": "RFC8785",
                "digest_algorithm": "sha-256",
                "payload_digest": f"sha256:{payload_digest}",
                "payload_size": len(canonical_payload),
                "semantic_digest": semantic_artifact_digest,
                "signature_algorithm": "Ed25519",
                "key_id": "t116-test-key",
                "claimset_id": str(claimset_id),
                "run_id": str(run_id),
                "recorded_from": recorded_from_text,
            },
            "signature": "A" * 86,
        },
        "payload": payload,
    }
    judged_evidence: JsonObject = {
        "evidence_id": str(evidence_id),
        "document_version_id": str(document_version_id),
        "start_offset": 0,
        "end_offset": len(text),
        "quoted_text": text,
        "entailment": {
            "verdict": "entailed",
            "judge_provider": "openai",
            "judge_model": "judge-model",
            "judge_prompt_version": "judge-prompt-1",
            "judged_at": recorded_from_text,
            "judged_against": "original",
        },
        "independence_group": "official-filing",
        "derives_from_evidence_id": None,
        "source_authority_rank": 1,
    }
    decision: JsonObject = {
        "decision_id": str(decision_id),
        "claim_id": str(claim_id),
        "run_id": str(run_id),
        "config_hash": config_hash,
        "policy_version": policy_version,
        "decided_at": recorded_from_text,
        "disposition": "accept",
        "reason_codes": ["authoritative_source"],
        "reason_detail": "The official filing entails the bounded claim.",
        "evidence_bar": "single_authoritative",
        "evidence_assessment": {
            "result": "met",
            "evidence_refs": [str(evidence_id)],
            "independence_groups": ["official-filing"],
        },
        "extractor_provider": "mistral",
        "judge_provider": "openai",
        "accepted_fact_refs": [str(FACT_ID)],
    }
    fact: JsonObject = {
        "fact_id": str(FACT_ID),
        "version_no": fact_version,
        "subject_id": str(SUBJECT_ID),
        "predicate": PREDICATE,
        "object_id": str(OBJECT_ID),
        "valid_from": fact_valid_from.isoformat(),
        "valid_to": None,
        "date_unknown_reason": None,
        "recorded_from": recorded_from_text,
        "recorded_to": recorded_to_text,
        "status": status,
        "change_op": change_op,
        "evidence_ids": [str(evidence_id)],
        "independence_groups": ["official-filing"],
        "confidence": 1.0,
        "last_verified_at": recorded_from_text,
        "retirement_evidence_id": None,
        "policy_version": policy_version,
        "extractor_version": extractor_version,
        "taxonomy_version": "taxonomy-1",
        "run_id": str(run_id),
    }
    return {
        "signed_claimset": signed_claimset,
        "source_records": [_source_record()],
        "document_versions": [document_version],
        "judged_evidence": [judged_evidence],
        "decision_events": [decision],
        "fact_projections": [fact],
        "follow_up_tasks": [],
        "run_state": _checkpointing_run(
            run_id=run_id,
            config_hash=config_hash,
            recorded_from=recorded_from_text,
            claimset_id=claimset_id,
            claimset_payload_digest=payload_digest,
            claimset_payload_size=len(canonical_payload),
            semantic_artifact_id=semantic_artifact_id,
            semantic_artifact_digest=semantic_artifact_digest,
            semantic_artifact_size=len(canonical_semantic_artifact),
        ),
    }


def _source_record() -> JsonObject:
    return {
        "source_id": str(SOURCE_ID),
        "source_key": "t116-official-filing",
        "source_version": 1,
        "name": "T116 official filing source",
        "kind": "filing_system",
        "adapter": {
            "adapter_id": "synthetic-filing",
            "adapter_version": "1.0.0",
            "transport": "file",
        },
        "eligibility": {
            "source_class": "primary",
            "producer_use": "evidence",
            "policy_version": "source-policy-1",
            "reason": "Official filings are authoritative for directorships.",
        },
        "predicate_authority": [{"predicate": PREDICATE, "authority": "authoritative"}],
        "independence": {
            "state": "known",
            "derivation": "origin",
            "independence_group": "official-filing",
            "source_family": "official-filing",
            "origin_source_ids": [str(SOURCE_ID)],
            "derived_from_source_ids": [],
            "assessment_method": "declared",
            "policy_version": "independence-policy-1",
            "unknown_reason": None,
        },
        "legal": {
            "access": {
                "classification": "public",
                "content_login_required": False,
                "terms_url": "https://example.test/terms",
            },
            "licence": {
                "state": "known",
                "identifier": "public-record",
                "name": "Public record terms",
                "terms_url": "https://example.test/terms",
                "redistribution": "citation_only",
                "retention": "project_lifetime",
                "attribution_required": True,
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
                "url": "https://example.test/terms",
                "version": "2026-01",
                "reviewed_at": "2026-01-01T00:00:00Z",
                "unknown_reason": None,
            },
        },
        "coverage": {
            "jurisdiction_scope": "explicit",
            "jurisdictions": ["GB"],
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


def _checkpointing_run(
    *,
    run_id: UUID,
    config_hash: str,
    recorded_from: str,
    claimset_id: UUID,
    claimset_payload_digest: str,
    claimset_payload_size: int,
    semantic_artifact_id: UUID,
    semantic_artifact_digest: str,
    semantic_artifact_size: int,
) -> JsonObject:
    empty_digest = _hex_digest("T116 empty recording set")
    return {
        "schema_version": "1.0.0",
        "run_id": str(run_id),
        "attempt_number": 1,
        "predecessor_run_id": None,
        "config_hash": config_hash,
        "code_commit": "0" * 40,
        "execution": {"mode": "synthetic"},
        "state": {
            "state": "checkpointing",
            "checkpoint_id": str(uuid5(NAMESPACE_URL, f"T116 checkpoint {run_id}")),
            "verification_state": "pending",
        },
        "semantic_projection": {
            "projection_version": "1.0.0",
            "canonicalization": "RFC8785",
            "digest_algorithm": "sha256",
            "semantic_digest": semantic_artifact_digest,
            "artifact_id": str(semantic_artifact_id),
        },
        "source_snapshot": {
            "snapshot_id": "t116-source-snapshot",
            "digest_algorithm": "sha256",
            "digest": _hex_digest("T116 source snapshot"),
        },
        "recording_sets": {
            "source": {
                "recording_set_id": "t116-source-recordings",
                "digest_algorithm": "sha256",
                "digest": empty_digest,
                "recording_count": 0,
            },
            "model": {
                "recording_set_id": "t116-model-recordings",
                "digest_algorithm": "sha256",
                "digest": empty_digest,
                "recording_count": 0,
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
                "max_cost_usd": 1.0,
                "max_tool_calls": 10,
                "max_wall_seconds": 60.0,
                "max_fetches_per_source": 2,
            },
            "usage": {
                "tokens_in": 10,
                "tokens_out": 10,
                "cost_usd": 0.01,
                "tool_calls": 1,
                "wall_seconds": 1.0,
                "peak_fetches_per_source": 1,
            },
            "status": "within_budget",
            "exhausted_dimensions": [],
        },
        "artifacts": [
            {
                "artifact_type": "claimset",
                "artifact_id": str(claimset_id),
                "digest_algorithm": "sha256",
                "digest": claimset_payload_digest,
                "size_bytes": claimset_payload_size,
            },
            {
                "artifact_type": "semantic_artifact",
                "artifact_id": str(semantic_artifact_id),
                "digest_algorithm": "sha256",
                "digest": semantic_artifact_digest,
                "size_bytes": semantic_artifact_size,
            },
        ],
        "telemetry": {
            "trace_id": _hex_digest(f"T116 trace {run_id}")[:32],
            "provider_request_ids": [],
            "measured_cost_usd": 0.01,
            "measured_latency_ms": 10,
        },
        "started_at": recorded_from,
        "finished_at": None,
        "recorded_from": recorded_from,
        "recorded_to": None,
    }


def _hex_digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _load_surface() -> StorageSurface:
    read_names = (
        "get_fact_history",
        "get_fact_at",
        "get_delta_context",
        "list_absence_observations",
    )
    missing = [name for name in read_names if not callable(getattr(storage, name, None))]
    assert not missing, (
        "T120 must expose the public bitemporal read boundary from nodetrust_storage; "
        f"missing: {', '.join(missing)}"
    )
    assert callable(getattr(storage, "apply_migrations", None)), (
        "T102 prerequisite apply_migrations is missing"
    )
    assert callable(getattr(storage, "commit_claimset", None)), (
        "T102 prerequisite commit_claimset is missing"
    )
    return cast(StorageSurface, storage)


def _assert_record_is_immutable(record: object, attribute: str) -> None:
    with pytest.raises((AttributeError, TypeError)):
        setattr(record, attribute, object())


def test_correction_history_is_append_only_ordered_and_non_overlapping() -> None:
    surface = _load_surface()
    with _knowledge_scenario(surface) as (database_url, ids):
        with _api_connection(database_url) as connection:
            history = tuple(surface.get_fact_history(connection, FACT_ID))

    assert [version.version_no for version in history] == [1, 2]
    initial, corrected = history
    assert initial.fact_id == corrected.fact_id == FACT_ID
    assert initial.status == "superseded"
    assert corrected.status == "accepted"
    assert initial.change_op == "create"
    assert corrected.change_op == "supersede"
    assert initial.recorded_from == INITIAL_RECORDED_FROM
    assert initial.recorded_to == CORRECTION_RECORDED_FROM
    assert corrected.recorded_from == CORRECTION_RECORDED_FROM
    assert corrected.recorded_to is None
    assert tuple(initial.evidence_ids) == (ids.initial_evidence_id,)
    assert tuple(corrected.evidence_ids) == (ids.correction_evidence_id,)
    assert (initial.policy_version, corrected.policy_version) == (
        "policy-1",
        "policy-2",
    )
    assert (initial.extractor_version, corrected.extractor_version) == (
        "extractor-1",
        "extractor-2",
    )
    assert initial.recorded_to <= corrected.recorded_from
    _assert_record_is_immutable(initial, "status")


def test_fact_at_uses_world_and_belief_time_independently() -> None:
    surface = _load_surface()
    with _knowledge_scenario(surface) as (database_url, _ids):
        with _api_connection(database_url) as connection:
            initial = surface.get_fact_at(
                connection,
                FACT_ID,
                valid_at=WORLD_DATE,
                recorded_at=BEFORE_CORRECTION,
            )
            corrected = surface.get_fact_at(
                connection,
                FACT_ID,
                valid_at=WORLD_DATE,
                recorded_at=AFTER_CORRECTION,
            )
            not_yet_world_valid = surface.get_fact_at(
                connection,
                FACT_ID,
                valid_at=date(2026, 6, 20),
                recorded_at=BEFORE_CORRECTION,
            )
            corrected_world_time = surface.get_fact_at(
                connection,
                FACT_ID,
                valid_at=date(2026, 6, 20),
                recorded_at=AFTER_CORRECTION,
            )

    assert initial is not None
    assert corrected is not None
    assert initial.version_no == 1
    assert corrected.version_no == 2
    assert initial.valid_from == date(2026, 7, 1)
    assert corrected.valid_from == date(2026, 6, 15)
    assert not_yet_world_valid is None
    assert corrected_world_time is not None
    assert corrected_world_time.version_no == 2


def test_delta_context_retains_before_and_after_evidence_and_provenance() -> None:
    surface = _load_surface()
    with _knowledge_scenario(surface) as (database_url, ids):
        with _api_connection(database_url) as connection:
            context = surface.get_delta_context(
                connection,
                FACT_ID,
                valid_at=WORLD_DATE,
                before=BEFORE_CORRECTION,
                after=AFTER_CORRECTION,
            )

    assert context.fact_id == FACT_ID
    assert context.valid_at == WORLD_DATE
    assert context.before_recorded_at == BEFORE_CORRECTION
    assert context.after_recorded_at == AFTER_CORRECTION
    assert context.before is not None
    assert context.after is not None
    assert context.before.version_no == 1
    assert context.after.version_no == 2
    assert tuple(context.before.evidence_ids) == (ids.initial_evidence_id,)
    assert tuple(context.after.evidence_ids) == (ids.correction_evidence_id,)
    assert context.before.policy_version == "policy-1"
    assert context.after.policy_version == "policy-2"
    assert context.before.extractor_version == "extractor-1"
    assert context.after.extractor_version == "extractor-2"
    _assert_record_is_immutable(context, "before")


def test_absence_observations_are_auditable_and_do_not_retire_the_fact() -> None:
    surface = _load_surface()
    with _knowledge_scenario(surface) as (database_url, ids):
        with _api_connection(database_url) as connection:
            observations = tuple(surface.list_absence_observations(connection, FACT_ID))
            history = tuple(surface.get_fact_history(connection, FACT_ID))

    assert [item.observation_id for item in observations] == list(ids.observation_ids)
    first = observations[0]
    assert first.prior_fact_id == FACT_ID
    assert first.entity_id == SUBJECT_ID
    assert first.predicate == PREDICATE
    assert first.observed_at == datetime.fromisoformat("2026-07-25T08:00:00+00:00")
    assert first.source_id == SOURCE_ID
    assert first.document_version_id == ids.correction_document_version_id
    assert first.coverage == "complete official leadership roster"
    assert "not present" in first.note
    assert first.follow_up_task_id is None
    assert history[-1].status == "accepted"
    assert history[-1].recorded_to is None
    assert all(version.status != "retired" for version in history)
    assert all(version.retirement_evidence_id is None for version in history)
    _assert_record_is_immutable(first, "note")


def test_history_reads_return_explicit_empty_results_for_an_unknown_fact() -> None:
    surface = _load_surface()
    unknown_fact_id = uuid5(NAMESPACE_URL, "T116 unknown fact")
    with _knowledge_scenario(surface) as (database_url, _ids):
        with _api_connection(database_url) as connection:
            history = tuple(surface.get_fact_history(connection, unknown_fact_id))
            at_time = surface.get_fact_at(
                connection,
                unknown_fact_id,
                valid_at=WORLD_DATE,
                recorded_at=AFTER_CORRECTION,
            )
            context = surface.get_delta_context(
                connection,
                unknown_fact_id,
                valid_at=WORLD_DATE,
                before=BEFORE_CORRECTION,
                after=AFTER_CORRECTION,
            )
            absences = tuple(surface.list_absence_observations(connection, unknown_fact_id))

    assert history == ()
    assert at_time is None
    assert context.fact_id == unknown_fact_id
    assert context.before is None
    assert context.after is None
    assert absences == ()


def test_overlapping_belief_proposal_is_rejected_without_changing_history() -> None:
    surface = _load_surface()
    with _knowledge_scenario(surface) as (database_url, _ids):
        overlapping = _accepted_batch(
            run_id=uuid5(NAMESPACE_URL, "T116 run overlap"),
            claim_id=uuid5(NAMESPACE_URL, "T116 claim overlap"),
            decision_id=uuid5(NAMESPACE_URL, "T116 decision overlap"),
            evidence_id=uuid5(NAMESPACE_URL, "T116 evidence overlap"),
            document_version_id=uuid5(NAMESPACE_URL, "T116 document overlap"),
            document_id=uuid5(NAMESPACE_URL, "T116 document identity overlap"),
            fact_version=3,
            fact_valid_from=date(2026, 6, 1),
            recorded_from=datetime.fromisoformat("2026-07-10T00:00:00+00:00"),
            recorded_to=datetime.fromisoformat("2026-07-18T00:00:00+00:00"),
            status="accepted",
            change_op="supersede",
            policy_version="policy-overlap",
            extractor_version="extractor-overlap",
            text="An overlapping historical interpretation must be rejected.",
        )
        with psycopg.connect(database_url) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            with pytest.raises(psycopg.Error):
                surface.commit_claimset(connection, overlapping)
            connection.rollback()

        with _api_connection(database_url) as connection:
            history = tuple(surface.get_fact_history(connection, FACT_ID))

    assert [version.version_no for version in history] == [1, 2]
    assert history[0].recorded_to == history[1].recorded_from
