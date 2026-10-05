"""BEH-020/BEH-023 PostgreSQL acceptance tests for canonical M1 read models."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Literal, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import psycopg
import pytest
from psycopg import Connection, sql
from psycopg.conninfo import make_conninfo

storage = importlib.import_module("nodetrust_storage")

JsonObject = dict[str, Any]
TemporalView = Literal["world", "belief"]

SUBJECT_ID = UUID("25000000-0000-4000-8000-000000000001")
OBJECT_ID = UUID("25000000-0000-4000-8000-000000000002")
CHECKED_SOURCE_ID = UUID("25000000-0000-4000-8000-000000000003")
OVERDUE_SOURCE_ID = UUID("25000000-0000-4000-8000-000000000004")
FACT_ID = UUID("25000000-0000-4000-8000-000000000005")
RUN_ID = UUID("25000000-0000-4000-8000-000000000006")
ACCEPTED_CLAIM_ID = UUID("25000000-0000-4000-8000-000000000007")
REJECTED_CLAIM_ID = UUID("25000000-0000-4000-8000-000000000008")
ACCEPTED_DECISION_ID = UUID("25000000-0000-4000-8000-000000000009")
REJECTED_DECISION_ID = UUID("25000000-0000-4000-8000-00000000000a")
ACCEPTED_EVIDENCE_ID = UUID("25000000-0000-4000-8000-00000000000b")
REJECTED_EVIDENCE_ID = UUID("25000000-0000-4000-8000-00000000000c")
DOCUMENT_ID = UUID("25000000-0000-4000-8000-00000000000d")
DOCUMENT_VERSION_ID = UUID("25000000-0000-4000-8000-00000000000e")

VALID_FROM = date(2026, 7, 3)
RECORDED_AT = datetime.fromisoformat("2026-07-08T09:30:00+00:00")
PROFILE_VALID_AT = date(2026, 7, 10)
PROFILE_RECORDED_AT = datetime.fromisoformat("2026-07-10T12:00:00+00:00")
UNKNOWN_REASON = "The checked filing does not disclose an ownership percentage."
OPEN_QUESTION = f"Check overdue approved source {OVERDUE_SOURCE_ID} for ownership percentage."
SOURCE_TEXT = (
    "The filing states Ada owns an undisclosed percentage of Acme. It does not establish control."
)
ACCEPTED_QUOTE = "Ada owns an undisclosed percentage of Acme."
REJECTED_QUOTE = "It does not establish control."


class RunStatusRecord(Protocol):
    run_id: UUID
    state: str
    started_at: datetime
    completed_at: datetime | None
    checkpoint_id: UUID | None
    verification_state: str | None


class FactReadRecord(Protocol):
    fact_id: UUID
    version_no: int
    subject_id: UUID
    predicate: str
    object_id: UUID
    qualifiers: Mapping[str, object]
    valid_from: date | None
    valid_to: date | None
    recorded_from: datetime
    recorded_to: datetime | None
    status: str
    confidence: float
    evidence_ids: Sequence[UUID]


class ProfileFactRecord(Protocol):
    fact: FactReadRecord
    citation_chain_refs: Sequence[UUID]


class UnknownRecord(Protocol):
    field: str
    value: None
    reason: str


class CoverageRecord(Protocol):
    sources_checked: Sequence[UUID]
    sources_overdue: Sequence[UUID]
    unresolved: Sequence[str]


class ProfileRecord(Protocol):
    entity_ref: UUID
    valid_at: date
    recorded_at: datetime
    accepted_facts: Sequence[ProfileFactRecord]
    unknowns: Sequence[UnknownRecord]
    coverage: CoverageRecord


class CitationFactRecord(Protocol):
    fact_id: UUID
    version_no: int
    decision_id: UUID
    run_id: UUID
    evidence_ids: Sequence[UUID]


class CitationDecisionRecord(Protocol):
    decision_id: UUID
    claim_id: UUID
    run_id: UUID
    disposition: str


class CitationClaimRecord(Protocol):
    claim_id: UUID
    run_id: UUID
    semantic_digest: str
    evidence_ids: Sequence[UUID]


class CitationEvidenceRecord(Protocol):
    evidence_id: UUID
    document_version_id: UUID
    start_offset: int
    end_offset: int
    quoted_text: str
    verdict: str


class CitationDocumentRecord(Protocol):
    document_version_id: UUID
    source_id: UUID
    content_digest: str
    blob_ref: str
    fetched_at: datetime


class CitationSourceRecord(Protocol):
    source_id: UUID
    source_key: str
    source_version: int
    producer_use: str


class CitationRunRecord(Protocol):
    run_id: UUID
    config_hash: str
    state: str


class CitationChainRecord(Protocol):
    citation_chain_id: UUID
    fact: CitationFactRecord
    decision: CitationDecisionRecord
    claim: CitationClaimRecord
    evidence_spans: Sequence[CitationEvidenceRecord]
    document_versions: Sequence[CitationDocumentRecord]
    sources: Sequence[CitationSourceRecord]
    run: CitationRunRecord


class FactReferenceRecord(Protocol):
    fact_id: UUID
    version_no: int


class DeltaCitationRecord(Protocol):
    fact_id: UUID
    evidence_id: UUID


class DeltaChangeRecord(Protocol):
    change_type: str
    fact_before: FactReferenceRecord | None
    fact_after: FactReferenceRecord | None
    cause: str
    evidence_added: Sequence[UUID]
    citations: Sequence[DeltaCitationRecord]
    detected_at: datetime
    effective_at: date | None
    effective_at_unknown_reason: str | None


class DeltaRecord(Protocol):
    temporal_view: TemporalView
    interval_from: datetime
    interval_to: datetime
    outcome: str
    changes: Sequence[DeltaChangeRecord]
    coverage: CoverageRecord


class OutboxRecord(Protocol):
    position: int
    aggregate_type: str
    aggregate_id: UUID
    event_type: str
    payload: Mapping[str, object]
    recorded_at: datetime
    projected_at: datetime | None


class ProjectionAcknowledgement(Protocol):
    position: int
    projected_at: datetime


class StorageSurface(Protocol):
    def apply_migrations(self, connection: Connection[Any]) -> object: ...

    def commit_claimset(
        self, connection: Connection[Any], commit_batch: JsonObject
    ) -> JsonObject: ...

    def get_run_status(
        self, connection: Connection[Any], run_id: UUID
    ) -> RunStatusRecord | None: ...

    def get_profile(
        self,
        connection: Connection[Any],
        entity_id: UUID,
        *,
        valid_at: date,
        recorded_at: datetime,
    ) -> ProfileRecord: ...

    def get_citation_chain(
        self,
        connection: Connection[Any],
        fact_id: UUID,
        *,
        version_no: int,
    ) -> CitationChainRecord | None: ...

    def get_delta(
        self,
        connection: Connection[Any],
        entity_id: UUID,
        *,
        start: datetime,
        end: datetime,
        temporal_view: TemporalView,
    ) -> DeltaRecord: ...

    def list_outbox_events(
        self,
        connection: Connection[Any],
        *,
        after_position: int,
        limit: int,
        include_projected: bool,
    ) -> Sequence[OutboxRecord]: ...

    def mark_projected(
        self, connection: Connection[Any], position: int
    ) -> ProjectionAcknowledgement: ...


class Scenario:
    def __init__(self, *, receipt: JsonObject) -> None:
        self.receipt = receipt


def _surface() -> StorageSurface:
    required = (
        "apply_migrations",
        "commit_claimset",
        "get_run_status",
        "get_profile",
        "get_citation_chain",
        "get_delta",
        "list_outbox_events",
        "mark_projected",
    )
    missing = [name for name in required if not callable(getattr(storage, name, None))]
    assert not missing, (
        "T256 must expose the canonical role-scoped PostgreSQL read boundary; missing: "
        + ", ".join(missing)
    )
    return cast(StorageSurface, storage)


def _prerequisite_surface() -> StorageSurface:
    assert callable(getattr(storage, "apply_migrations", None))
    assert callable(getattr(storage, "commit_claimset", None))
    return cast(StorageSurface, storage)


@contextmanager
def _knowledge_scenario() -> Iterator[tuple[str, Scenario]]:
    prerequisites = _prerequisite_surface()
    with _isolated_database(prerequisites) as database_url:
        with psycopg.connect(database_url) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            receipt = prerequisites.commit_claimset(connection, _commit_batch())
            connection.commit()
        yield database_url, Scenario(receipt=receipt)


@contextmanager
def _isolated_database(surface: StorageSurface) -> Iterator[str]:
    base_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if base_url is None:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for PostgreSQL integration tests")

    admin_url = make_conninfo(base_url, dbname="postgres")
    database_name = f"nodetrust_t255_{uuid4().hex}"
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
def _role_connection(database_url: str, role: str) -> Iterator[Connection[Any]]:
    with psycopg.connect(database_url) as connection:
        connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        yield connection


@contextmanager
def _planner_connection(database_url: str) -> Iterator[Connection[Any]]:
    with psycopg.connect(database_url, autocommit=True) as connection:
        connection.execute("SET SESSION AUTHORIZATION nodetrust_planner")
        yield connection


def _commit_batch() -> JsonObject:
    recorded_at = RECORDED_AT.isoformat().replace("+00:00", "Z")
    config_hash = _digest("T255 config")
    accepted_semantic = _semantic_digest("OWNS")
    rejected_semantic = _semantic_digest("CONTROLS")
    claimset_id = uuid5(NAMESPACE_URL, "T255 claimset")
    accepted_offsets = _offsets(ACCEPTED_QUOTE)
    rejected_offsets = _offsets(REJECTED_QUOTE)
    document = _document(recorded_at)
    proposals = [
        _evidence_proposal(
            ACCEPTED_EVIDENCE_ID,
            ACCEPTED_QUOTE,
            accepted_offsets,
            recorded_at,
        ),
        _evidence_proposal(
            REJECTED_EVIDENCE_ID,
            REJECTED_QUOTE,
            rejected_offsets,
            recorded_at,
        ),
    ]
    claims = [
        _claim(
            ACCEPTED_CLAIM_ID,
            "OWNS",
            ACCEPTED_EVIDENCE_ID,
            accepted_semantic,
            recorded_at,
            qualifiers={
                "percentage": None,
                "percentage_unknown_reason": UNKNOWN_REASON,
            },
        ),
        _claim(
            REJECTED_CLAIM_ID,
            "CONTROLS",
            REJECTED_EVIDENCE_ID,
            rejected_semantic,
            recorded_at,
            qualifiers={},
        ),
    ]
    payload: JsonObject = {
        "claimset_id": str(claimset_id),
        "run_id": str(RUN_ID),
        "producer_id": "t255-producer",
        "producer_config_hash": config_hash,
        "as_of": VALID_FROM.isoformat(),
        "claims": claims,
        "evidence": proposals,
        "document_versions": [{"document_version_id": str(DOCUMENT_VERSION_ID)}],
    }
    canonical_payload = _canonical(payload)
    payload_digest = hashlib.sha256(canonical_payload).hexdigest()
    semantic_artifact = {
        "accepted": accepted_semantic,
        "rejected": rejected_semantic,
    }
    canonical_semantic = _canonical(semantic_artifact)
    semantic_artifact_digest = hashlib.sha256(canonical_semantic).hexdigest()
    semantic_artifact_id = uuid5(NAMESPACE_URL, "T255 semantic artifact")
    return {
        "signed_claimset": {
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
                    "key_id": "t255-test-key",
                    "claimset_id": str(claimset_id),
                    "run_id": str(RUN_ID),
                    "recorded_from": recorded_at,
                },
                "signature": "A" * 86,
            },
            "payload": payload,
        },
        "source_records": [
            _source_record(
                CHECKED_SOURCE_ID,
                key="t255-official-filing",
                name="T255 checked official filing",
            ),
            _source_record(
                OVERDUE_SOURCE_ID,
                key="t255-overdue-registry",
                name="T255 overdue approved registry",
            ),
        ],
        "document_versions": [document],
        "judged_evidence": [
            _judged_evidence(
                ACCEPTED_EVIDENCE_ID,
                ACCEPTED_QUOTE,
                accepted_offsets,
                recorded_at,
                verdict="entailed",
            ),
            _judged_evidence(
                REJECTED_EVIDENCE_ID,
                REJECTED_QUOTE,
                rejected_offsets,
                recorded_at,
                verdict="entailed",
            ),
        ],
        "decision_events": [
            _decision(
                ACCEPTED_DECISION_ID,
                ACCEPTED_CLAIM_ID,
                recorded_at,
                config_hash,
                disposition="accept",
                accepted_fact_refs=[str(FACT_ID)],
                reason="authoritative_source",
            ),
            _decision(
                REJECTED_DECISION_ID,
                REJECTED_CLAIM_ID,
                recorded_at,
                config_hash,
                disposition="reject",
                accepted_fact_refs=[],
                reason="evidence_bar_not_met",
            ),
        ],
        "fact_projections": [
            {
                "fact_id": str(FACT_ID),
                "version_no": 1,
                "subject_id": str(SUBJECT_ID),
                "predicate": "OWNS",
                "object_id": str(OBJECT_ID),
                "qualifiers": {
                    "percentage": None,
                    "percentage_unknown_reason": UNKNOWN_REASON,
                },
                "valid_from": VALID_FROM.isoformat(),
                "valid_to": None,
                "date_unknown_reason": None,
                "recorded_from": recorded_at,
                "recorded_to": None,
                "status": "accepted",
                "change_op": "create",
                "evidence_ids": [str(ACCEPTED_EVIDENCE_ID)],
                "independence_groups": ["official-filing"],
                "confidence": 0.91,
                "last_verified_at": recorded_at,
                "retirement_evidence_id": None,
                "policy_version": "policy-1",
                "extractor_version": "extractor-1",
                "taxonomy_version": "taxonomy-1",
                "run_id": str(RUN_ID),
            }
        ],
        "follow_up_tasks": [],
        "run_state": _run_envelope(
            config_hash=config_hash,
            recorded_at=recorded_at,
            claimset_id=claimset_id,
            payload_digest=payload_digest,
            payload_size=len(canonical_payload),
            semantic_artifact_id=semantic_artifact_id,
            semantic_artifact_digest=semantic_artifact_digest,
            semantic_size=len(canonical_semantic),
        ),
    }


def _claim(
    claim_id: UUID,
    predicate: str,
    evidence_id: UUID,
    semantic_digest: str,
    recorded_at: str,
    *,
    qualifiers: JsonObject,
) -> JsonObject:
    return {
        "claim_id": str(claim_id),
        "subject_ref": {"kind": "resolved", "entity_id": str(SUBJECT_ID)},
        "predicate": predicate,
        "object_ref": {"kind": "resolved", "entity_id": str(OBJECT_ID)},
        "qualifiers": qualifiers,
        "valid_from": VALID_FROM.isoformat(),
        "valid_to": None,
        "date_unknown_reason": None,
        "fact_or_inference": "fact",
        "evidence_ids": [str(evidence_id)],
        "extractor_provider": "mistral",
        "extractor_version": "extractor-1",
        "extractor_model": "mistral-large",
        "prompt_version": "extract-1",
        "run_id": str(RUN_ID),
        "semantic_digest": semantic_digest,
        "recorded_from": recorded_at,
    }


def _decision(
    decision_id: UUID,
    claim_id: UUID,
    recorded_at: str,
    config_hash: str,
    *,
    disposition: str,
    accepted_fact_refs: list[str],
    reason: str,
) -> JsonObject:
    return {
        "decision_id": str(decision_id),
        "claim_id": str(claim_id),
        "run_id": str(RUN_ID),
        "config_hash": config_hash,
        "policy_version": "policy-1",
        "decided_at": recorded_at,
        "disposition": disposition,
        "reason_codes": [reason],
        "reason_detail": "The deterministic decision records the bounded evidence result.",
        "evidence_bar": "single_authoritative",
        "evidence_assessment": {
            "result": "met" if disposition == "accept" else "not_met",
            "evidence_refs": [
                str(ACCEPTED_EVIDENCE_ID if disposition == "accept" else REJECTED_EVIDENCE_ID)
            ],
            "independence_groups": ["official-filing"],
        },
        "extractor_provider": "mistral",
        "judge_provider": "openai",
        "accepted_fact_refs": accepted_fact_refs,
    }


def _document(recorded_at: str) -> JsonObject:
    content_digest = f"sha256:{hashlib.sha256(SOURCE_TEXT.encode()).hexdigest()}"
    retrieval = _retrieval_context(recorded_at)
    return {
        "document_version_id": str(DOCUMENT_VERSION_ID),
        "document_id": str(DOCUMENT_ID),
        "source_id": str(CHECKED_SOURCE_ID),
        "content_digest": content_digest,
        "blob_ref": f"blob:{content_digest}",
        "retrieval_context": retrieval,
        "published_at": "2026-07-04T08:00:00Z",
        "published_at_unknown_reason": None,
        "fetched_at": recorded_at,
        "valid_from": VALID_FROM.isoformat(),
        "valid_to": None,
        "valid_from_unknown_reason": None,
        "recorded_from": recorded_at,
        "recorded_to": None,
        "media_type": "text/plain",
        "charset": "utf-8",
        "byte_size": len(SOURCE_TEXT.encode()),
        "parser_version": "plain-text-1",
        "integrity": {
            "algorithm": "sha-256",
            "verified_content_digest": content_digest,
            "verified_at": recorded_at,
            "verifier_id": "t255-fixture",
        },
    }


def _retrieval_context(recorded_at: str) -> JsonObject:
    return {
        "request_id": str(uuid5(NAMESPACE_URL, "T255 source request")),
        "request_digest": f"sha256:{_digest('T255 source request')}",
        "mode": "synthetic",
        "world_clock_as_of": recorded_at,
        "locator": "https://example.test/t255/filing",
        "adapter_id": "synthetic",
        "adapter_version": "1.0.0",
        "ingress_port": "Source",
    }


def _evidence_proposal(
    evidence_id: UUID,
    quote: str,
    offsets: tuple[int, int],
    recorded_at: str,
) -> JsonObject:
    return {
        "evidence_id": str(evidence_id),
        "document_version_id": str(DOCUMENT_VERSION_ID),
        "source_id": str(CHECKED_SOURCE_ID),
        "start_offset": offsets[0],
        "end_offset": offsets[1],
        "offset_coordinate_system": "unicode_code_point",
        "offset_interval": "half_open",
        "quoted_text": quote,
        "retrieval_context": _retrieval_context(recorded_at),
        "fetched_at": recorded_at,
        "published_at": "2026-07-04T08:00:00Z",
        "published_at_unknown_reason": None,
        "extractor_provider": "mistral",
        "extractor_model": "mistral-large",
        "extractor_version": "extractor-1",
        "prompt_version": "extract-1",
    }


def _judged_evidence(
    evidence_id: UUID,
    quote: str,
    offsets: tuple[int, int],
    recorded_at: str,
    *,
    verdict: str,
) -> JsonObject:
    return {
        "evidence_id": str(evidence_id),
        "document_version_id": str(DOCUMENT_VERSION_ID),
        "start_offset": offsets[0],
        "end_offset": offsets[1],
        "quoted_text": quote,
        "entailment": {
            "verdict": verdict,
            "judge_provider": "openai",
            "judge_model": "gpt-5-mini",
            "judge_prompt_version": "entailment-1",
            "judged_at": recorded_at,
            "judged_against": "original",
        },
        "independence_group": "official-filing",
        "derives_from_evidence_id": None,
        "source_authority_rank": 1,
    }


def _source_record(source_id: UUID, *, key: str, name: str) -> JsonObject:
    return {
        "source_id": str(source_id),
        "source_key": key,
        "source_version": 1,
        "name": name,
        "kind": "filing_system",
        "adapter": {
            "adapter_id": "synthetic",
            "adapter_version": "1.0.0",
            "transport": "file",
        },
        "eligibility": {
            "source_class": "primary",
            "producer_use": "evidence",
            "policy_version": "source-policy-1",
            "reason": "The official source is approved for ownership evidence.",
        },
        "predicate_authority": [{"predicate": "OWNS", "authority": "authoritative"}],
        "independence": {
            "state": "known",
            "derivation": "origin",
            "independence_group": key,
            "source_family": key,
            "origin_source_ids": [str(source_id)],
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


def _run_envelope(
    *,
    config_hash: str,
    recorded_at: str,
    claimset_id: UUID,
    payload_digest: str,
    payload_size: int,
    semantic_artifact_id: UUID,
    semantic_artifact_digest: str,
    semantic_size: int,
) -> JsonObject:
    empty_digest = _digest("T255 empty recording set")
    return {
        "schema_version": "1.0.0",
        "run_id": str(RUN_ID),
        "attempt_number": 1,
        "predecessor_run_id": None,
        "config_hash": config_hash,
        "code_commit": "2" * 40,
        "execution": {"mode": "synthetic"},
        "state": {
            "state": "checkpointing",
            "checkpoint_id": str(uuid5(NAMESPACE_URL, "T255 pending checkpoint")),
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
            "snapshot_id": "t255-two-source-snapshot",
            "digest_algorithm": "sha256",
            "digest": _digest("T255 two-source snapshot"),
        },
        "recording_sets": {
            "source": {
                "recording_set_id": "t255-source-recordings",
                "digest_algorithm": "sha256",
                "digest": empty_digest,
                "recording_count": 0,
            },
            "model": {
                "recording_set_id": "t255-model-recordings",
                "digest_algorithm": "sha256",
                "digest": empty_digest,
                "recording_count": 0,
            },
        },
        "coverage": {
            "status": "complete",
            "scope_total": 2,
            "checked": 1,
            "failed": 0,
            "unresolved": 1,
            "open_questions": [OPEN_QUESTION],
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
                "digest": payload_digest,
                "size_bytes": payload_size,
            },
            {
                "artifact_type": "semantic_artifact",
                "artifact_id": str(semantic_artifact_id),
                "digest_algorithm": "sha256",
                "digest": semantic_artifact_digest,
                "size_bytes": semantic_size,
            },
        ],
        "telemetry": {
            "trace_id": _digest("T255 trace")[:32],
            "provider_request_ids": [],
            "measured_cost_usd": 0.01,
            "measured_latency_ms": 10,
        },
        "started_at": recorded_at,
        "finished_at": None,
        "recorded_from": recorded_at,
        "recorded_to": None,
    }


def _semantic_digest(predicate: str) -> str:
    return hashlib.sha256(
        _canonical(
            {
                "subject_id": str(SUBJECT_ID),
                "predicate": predicate,
                "object_id": str(OBJECT_ID),
                "valid_from": VALID_FROM.isoformat(),
            }
        )
    ).hexdigest()


def _offsets(quote: str) -> tuple[int, int]:
    start = SOURCE_TEXT.index(quote)
    return start, start + len(quote)


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _assert_immutable(record: object, attribute: str) -> None:
    with pytest.raises((AttributeError, TypeError)):
        setattr(record, attribute, object())


def test_committed_submission_exposes_checkpoint_pending_status_to_api_and_planner() -> None:
    with _knowledge_scenario() as (database_url, scenario):
        surface = _surface()
        with _role_connection(database_url, "nodetrust_api") as api:
            api_status = surface.get_run_status(api, RUN_ID)
            missing = surface.get_run_status(api, uuid5(NAMESPACE_URL, "T255 missing run"))
        with _planner_connection(database_url) as planner:
            planner_status = surface.get_run_status(planner, RUN_ID)

    assert scenario.receipt["status"] == "committed"
    assert api_status is not None
    assert planner_status is not None
    assert api_status.run_id == planner_status.run_id == RUN_ID
    assert api_status.state == planner_status.state == "checkpointing"
    assert api_status.completed_at is planner_status.completed_at is None
    expected_checkpoint_id = uuid5(NAMESPACE_URL, "T255 pending checkpoint")
    assert api_status.checkpoint_id == planner_status.checkpoint_id == expected_checkpoint_id
    assert api_status.verification_state == planner_status.verification_state == "pending"
    assert missing is None
    _assert_immutable(api_status, "state")


def test_profile_exposes_only_current_accepted_knowledge_unknowns_and_coverage() -> None:
    with _knowledge_scenario() as (database_url, _scenario):
        surface = _surface()
        with _role_connection(database_url, "nodetrust_api") as api:
            profile = surface.get_profile(
                api,
                SUBJECT_ID,
                valid_at=PROFILE_VALID_AT,
                recorded_at=PROFILE_RECORDED_AT,
            )

    assert profile.entity_ref == SUBJECT_ID
    assert profile.valid_at == PROFILE_VALID_AT
    assert profile.recorded_at == PROFILE_RECORDED_AT
    assert len(profile.accepted_facts) == 1
    accepted = profile.accepted_facts[0]
    assert accepted.fact.fact_id == FACT_ID
    assert accepted.fact.status == "accepted"
    assert accepted.fact.predicate == "OWNS"
    assert accepted.fact.confidence == pytest.approx(0.91)
    assert accepted.fact.qualifiers["percentage"] is None
    assert accepted.fact.qualifiers["percentage_unknown_reason"] == UNKNOWN_REASON
    assert tuple(accepted.fact.evidence_ids) == (ACCEPTED_EVIDENCE_ID,)
    assert len(accepted.citation_chain_refs) == 1
    assert all(item.fact.predicate != "CONTROLS" for item in profile.accepted_facts)
    ownership_unknowns = [item for item in profile.unknowns if item.field == "percentage"]
    assert len(ownership_unknowns) == 1
    assert ownership_unknowns[0].value is None
    assert ownership_unknowns[0].reason == UNKNOWN_REASON
    assert tuple(profile.coverage.sources_checked) == (CHECKED_SOURCE_ID,)
    assert tuple(profile.coverage.sources_overdue) == (OVERDUE_SOURCE_ID,)
    assert OPEN_QUESTION in profile.coverage.unresolved
    with pytest.raises(TypeError):
        cast(Any, accepted.fact.qualifiers)["percentage"] = 0
    _assert_immutable(profile, "accepted_facts")


def test_citation_chain_is_withheld_until_its_run_has_a_verified_recoverable_checkpoint() -> None:
    with _knowledge_scenario() as (database_url, _scenario):
        surface = _surface()
        with _role_connection(database_url, "nodetrust_api") as api:
            run_status = surface.get_run_status(api, RUN_ID)
            first_profile = surface.get_profile(
                api,
                SUBJECT_ID,
                valid_at=PROFILE_VALID_AT,
                recorded_at=PROFILE_RECORDED_AT,
            )
            repeated_profile = surface.get_profile(
                api,
                SUBJECT_ID,
                valid_at=PROFILE_VALID_AT,
                recorded_at=PROFILE_RECORDED_AT,
            )
            chain = surface.get_citation_chain(api, FACT_ID, version_no=1)
            missing = surface.get_citation_chain(
                api,
                uuid5(NAMESPACE_URL, "T255 rejected assertion has no fact"),
                version_no=1,
            )

    assert run_status is not None
    assert run_status.run_id == RUN_ID
    assert run_status.state == "checkpointing"
    assert run_status.completed_at is None
    assert run_status.verification_state == "pending"
    assert len(first_profile.accepted_facts) == 1
    assert first_profile.accepted_facts[0].fact.fact_id == FACT_ID
    first_refs = tuple(first_profile.accepted_facts[0].citation_chain_refs)
    repeated_refs = tuple(repeated_profile.accepted_facts[0].citation_chain_refs)
    assert len(first_refs) == 1
    assert repeated_refs == first_refs
    assert chain is None, (
        "a CitationChain must not present accepted knowledge as belonging to a completed run "
        "while its exact run is still checkpointing without a verified, restorable, "
        "non-invalidated CTR-026 checkpoint"
    )
    assert missing is None


def test_world_and_belief_delta_use_independent_half_open_clocks() -> None:
    world_start = datetime.fromisoformat("2026-07-03T00:00:00+00:00")
    world_end = datetime.fromisoformat("2026-07-04T00:00:00+00:00")
    belief_start = RECORDED_AT
    belief_end = datetime.fromisoformat("2026-07-09T00:00:00+00:00")
    prior_world_end = world_start
    with _knowledge_scenario() as (database_url, _scenario):
        surface = _surface()
        with _role_connection(database_url, "nodetrust_api") as api:
            world = surface.get_delta(
                api,
                SUBJECT_ID,
                start=world_start,
                end=world_end,
                temporal_view="world",
            )
            belief = surface.get_delta(
                api,
                SUBJECT_ID,
                start=belief_start,
                end=belief_end,
                temporal_view="belief",
            )
            before_world = surface.get_delta(
                api,
                SUBJECT_ID,
                start=datetime.fromisoformat("2026-07-02T00:00:00+00:00"),
                end=prior_world_end,
                temporal_view="world",
            )

    assert world.temporal_view == "world"
    assert belief.temporal_view == "belief"
    assert world.outcome == belief.outcome == "changes"
    assert len(world.changes) == len(belief.changes) == 1
    world_change = world.changes[0]
    belief_change = belief.changes[0]
    assert world_change.fact_before is None
    assert world_change.fact_after is not None
    assert world_change.fact_after.fact_id == FACT_ID
    assert belief_change.fact_after is not None
    assert belief_change.fact_after.fact_id == FACT_ID
    assert world_change.change_type == belief_change.change_type == "created"
    assert world_change.cause == belief_change.cause == "new_evidence"
    assert world_change.effective_at == belief_change.effective_at == VALID_FROM
    assert world_change.detected_at == belief_change.detected_at == RECORDED_AT
    assert tuple(world_change.evidence_added) == (ACCEPTED_EVIDENCE_ID,)
    assert [(item.fact_id, item.evidence_id) for item in world_change.citations] == [
        (FACT_ID, ACCEPTED_EVIDENCE_ID)
    ]
    assert before_world.outcome == "no_supported_change"
    assert tuple(before_world.changes) == ()
    assert tuple(before_world.coverage.sources_overdue) == (OVERDUE_SOURCE_ID,)
    assert OPEN_QUESTION in before_world.coverage.unresolved
    _assert_immutable(world_change, "cause")


def test_projector_reads_ordered_events_and_acknowledges_idempotently() -> None:
    with _knowledge_scenario() as (database_url, _scenario):
        surface = _surface()
        with _role_connection(database_url, "nodetrust_projector") as projector:
            initial = tuple(
                surface.list_outbox_events(
                    projector,
                    after_position=0,
                    limit=100,
                    include_projected=True,
                )
            )
            assert initial
            position = initial[0].position
            first_ack = surface.mark_projected(projector, position)
            second_ack = surface.mark_projected(projector, position)
            replay = tuple(
                surface.list_outbox_events(
                    projector,
                    after_position=0,
                    limit=100,
                    include_projected=True,
                )
            )
            pending = tuple(
                surface.list_outbox_events(
                    projector,
                    after_position=0,
                    limit=100,
                    include_projected=False,
                )
            )
            projector.commit()

    positions = [event.position for event in initial]
    assert positions == sorted(positions)
    assert len(set(positions)) == len(positions)
    assert any(event.aggregate_id == FACT_ID for event in initial)
    assert any(event.payload.get("disposition") == "reject" for event in initial)
    assert first_ack.position == second_ack.position == position
    assert first_ack.projected_at == second_ack.projected_at
    assert [event.position for event in replay] == positions
    assert [event.payload for event in replay] == [event.payload for event in initial]
    assert position not in {event.position for event in pending}
    with pytest.raises(TypeError):
        cast(Any, initial[0].payload)["tampered"] = True
    _assert_immutable(initial[0], "position")


@pytest.mark.parametrize(
    ("role", "session_authorization"),
    [
        ("nodetrust_api", False),
        ("nodetrust_committer", False),
        ("nodetrust_planner", True),
        ("nodetrust_projector", False),
    ],
)
def test_canonical_roles_have_no_direct_fact_dml(
    role: str,
    session_authorization: bool,
) -> None:
    prerequisites = _prerequisite_surface()
    with _isolated_database(prerequisites) as database_url:
        with psycopg.connect(database_url, autocommit=True) as connection:
            if session_authorization:
                connection.execute(
                    sql.SQL("SET SESSION AUTHORIZATION {}").format(sql.Identifier(role))
                )
            else:
                connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                connection.execute(
                    "INSERT INTO public.fact_versions (fact_id, version_no) VALUES (%s, 1)",
                    (uuid4(),),
                )
