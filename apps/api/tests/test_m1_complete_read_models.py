"""BEH-020/BEH-023 acceptance tests for the thin production API adapter."""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

runtime = importlib.import_module("nodetrust_api.runtime")
api_main = importlib.import_module("nodetrust_api.main")
contracts = importlib.import_module("nodetrust_contracts")
CitationChain = cast(Any, getattr(contracts, "CitationChain"))
QueryDelta = cast(Any, getattr(contracts, "QueryDelta"))
QueryProfile = cast(Any, getattr(contracts, "QueryProfile"))
RunEnvelope = cast(Any, getattr(contracts, "RunEnvelope"))

ENTITY_ID = uuid5(NAMESPACE_URL, "T277 entity")
OBJECT_ID = uuid5(NAMESPACE_URL, "T277 object")
FACT_ID = uuid5(NAMESPACE_URL, "T277 fact")
EVIDENCE_ID = uuid5(NAMESPACE_URL, "T277 evidence")
DOCUMENT_VERSION_ID = uuid5(NAMESPACE_URL, "T277 document version")
SOURCE_ID = uuid5(NAMESPACE_URL, "T277 source")
CITATION_ID = uuid5(NAMESPACE_URL, "T277 citation")
CLAIM_ID = uuid5(NAMESPACE_URL, "T277 claim")
DECISION_ID = uuid5(NAMESPACE_URL, "T277 decision")
ASSERTION_ID = uuid5(NAMESPACE_URL, "T277 assertion")
PARTIAL_RUN_ID = uuid5(NAMESPACE_URL, "T277 partial run")
COMPLETED_RUN_ID = uuid5(NAMESPACE_URL, "T277 completed run")
CHECKPOINT_ID = uuid5(NAMESPACE_URL, "T277 checkpoint")
RECOVERY_MANIFEST_ID = uuid5(NAMESPACE_URL, "T277 recovery manifest")
SEMANTIC_ARTIFACT_ID = uuid5(NAMESPACE_URL, "T277 semantic artifact")

AS_OF = datetime.fromisoformat("2026-07-10T12:00:00+00:00")
INTERVAL_FROM = datetime.fromisoformat("2026-07-01T00:00:00+00:00")
INTERVAL_TO = datetime.fromisoformat("2026-08-01T00:00:00+00:00")
RECORDED_AT = datetime.fromisoformat("2026-07-08T09:30:00+00:00")
OPEN_QUESTION = "Check the overdue approved registry before claiming complete coverage."
UNKNOWN_REASON = "The checked filing does not disclose an ownership percentage."
SOURCE_TEXT = "Ada owns an undisclosed percentage of Acme."


class _RuntimeAdapter(Protocol):
    def verify_ready(self) -> None: ...

    def profile(self, request: object) -> object: ...

    def delta(self, request: object) -> object: ...

    def explain_fact(self, fact_id: UUID, version: int | None) -> object: ...

    def start_run(self, request: object) -> object: ...

    def get_run(self, run_id: UUID) -> object: ...


class _RunSubmissionPort(Protocol):
    def start_run(self, request: object) -> object: ...

    def get_run(self, run_id: UUID) -> object | None: ...


class _StorageReadPort(Protocol):
    def verify_ready(self) -> None: ...

    def get_profile(
        self,
        entity_id: UUID,
        *,
        valid_at: date,
        recorded_at: datetime,
    ) -> object: ...

    def get_delta(
        self,
        entity_id: UUID,
        *,
        start: datetime,
        end: datetime,
        temporal_view: str,
    ) -> object: ...

    def get_latest_fact_version(self, fact_id: UUID) -> int | None: ...

    def get_citation_chain(self, fact_id: UUID, *, version_no: int) -> object | None: ...

    def get_fact_run_status(self, fact_id: UUID, *, version_no: int) -> object | None: ...

    def get_completed_run_envelope(self, run_id: UUID) -> object | None: ...


@dataclass(frozen=True, slots=True)
class _DeltaScope:
    entity_refs: tuple[str, ...]
    predicate_ids: tuple[str, ...]
    jurisdictions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _DeltaUnknown:
    path: str
    reason: str


@dataclass(frozen=True, slots=True)
class _DeltaUnresolved:
    subject_ref: str
    reason: str


@dataclass(frozen=True, slots=True)
class _DeltaCoverage:
    checked_source_ids: tuple[str, ...]
    overdue_source_ids: tuple[str, ...]
    unresolved: tuple[_DeltaUnresolved, ...]

    @property
    def sources_checked(self) -> tuple[UUID, ...]:
        return tuple(UUID(value) for value in self.checked_source_ids)

    @property
    def sources_overdue(self) -> tuple[UUID, ...]:
        return tuple(UUID(value) for value in self.overdue_source_ids)


@dataclass(frozen=True, slots=True)
class _DeltaRecord:
    kind: Literal["delta_result"]
    from_: datetime
    to: datetime
    temporal_view: Literal["world", "belief"]
    scope: _DeltaScope
    outcome: Literal["changes", "no_supported_change"]
    changes: tuple[object, ...]
    unknowns: tuple[_DeltaUnknown, ...]
    coverage: _DeltaCoverage

    @property
    def interval_from(self) -> datetime:
        return self.from_

    @property
    def interval_to(self) -> datetime:
        return self.to


@dataclass(frozen=True, slots=True)
class _RecordWithDiagnostics:
    public: object
    application_diagnostics: str = "must not cross the generated response boundary"

    def __getattr__(self, name: str) -> object:
        return getattr(self.public, name)


@dataclass(frozen=True, slots=True)
class _FactRunStatus:
    run_id: UUID
    state: str
    verification_state: str | None


class _StorageReads:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.profile_record: object = _profile_result(include_fact=True)
        self.delta_record: object = _empty_delta_record()
        self.citation_record: object | None = _citation_chain()
        self.fact_run_status: object | None = _FactRunStatus(
            run_id=COMPLETED_RUN_ID,
            state="completed",
            verification_state="verified",
        )
        self.completed_run_record: object | None = _RecordWithDiagnostics(_completed_run())
        self.latest_fact_version: int | None = 1

    def verify_ready(self) -> None:
        self.calls.append("verify_ready")

    def get_profile(
        self,
        entity_id: UUID,
        *,
        valid_at: date,
        recorded_at: datetime,
    ) -> object:
        assert (entity_id, valid_at, recorded_at) == (ENTITY_ID, AS_OF.date(), AS_OF)
        self.calls.append("get_profile")
        return self.profile_record

    def get_delta(
        self,
        entity_id: UUID,
        *,
        start: datetime,
        end: datetime,
        temporal_view: str,
    ) -> object:
        assert entity_id == ENTITY_ID
        assert start == INTERVAL_FROM
        assert end == INTERVAL_TO
        assert temporal_view == "world"
        self.calls.append("get_delta")
        return self.delta_record

    def get_latest_fact_version(self, fact_id: UUID) -> int | None:
        assert fact_id == FACT_ID
        self.calls.append("get_latest_fact_version")
        return self.latest_fact_version

    def get_citation_chain(
        self,
        fact_id: UUID,
        *,
        version_no: int,
    ) -> object | None:
        assert fact_id == FACT_ID
        assert version_no == 1
        self.calls.append("get_citation_chain")
        return self.citation_record

    def get_fact_run_status(
        self,
        fact_id: UUID,
        *,
        version_no: int,
    ) -> object | None:
        assert fact_id == FACT_ID
        assert version_no == 1
        self.calls.append("get_fact_run_status")
        return self.fact_run_status

    def get_completed_run_envelope(self, run_id: UUID) -> object | None:
        self.calls.append("get_completed_run_envelope")
        if run_id != COMPLETED_RUN_ID:
            return None
        return self.completed_run_record


class _RunSubmissions:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.partial = _partial_run()

    def start_run(self, request: object) -> object:
        generated_request = cast(Any, request)
        assert generated_request.document_type == "PROFILE_REQUEST"
        assert generated_request.entity_ref == ENTITY_ID
        self.calls.append("start_run")
        return self.partial

    def get_run(self, run_id: UUID) -> object | None:
        self.calls.append("get_run")
        return self.partial if run_id == PARTIAL_RUN_ID else None


def _hex(character: str) -> str:
    return character * 64


def _artifact(artifact_type: str, artifact_id: UUID, character: str) -> dict[str, object]:
    return {
        "artifact_type": artifact_type,
        "artifact_id": str(artifact_id),
        "digest_algorithm": "sha256",
        "digest": _hex(character),
        "size_bytes": 128,
    }


def _base_run(run_id: UUID) -> dict[str, object]:
    return {
        "schema_version": "1.0.0",
        "run_id": str(run_id),
        "attempt_number": 1,
        "predecessor_run_id": None,
        "config_hash": _hex("a"),
        "code_commit": "b" * 40,
        "execution": {"mode": "synthetic"},
        "semantic_projection": {
            "projection_version": "1.0.0",
            "canonicalization": "RFC8785",
            "digest_algorithm": "sha256",
            "semantic_digest": _hex("c"),
            "artifact_id": str(SEMANTIC_ARTIFACT_ID),
        },
        "source_snapshot": {
            "snapshot_id": "t277-source-snapshot",
            "digest_algorithm": "sha256",
            "digest": _hex("d"),
        },
        "recording_sets": {
            "source": {
                "recording_set_id": "t277-source-recordings",
                "digest_algorithm": "sha256",
                "digest": _hex("e"),
                "recording_count": 0,
            },
            "model": {
                "recording_set_id": "t277-model-recordings",
                "digest_algorithm": "sha256",
                "digest": _hex("f"),
                "recording_count": 0,
            },
        },
        "telemetry": {
            "trace_id": "1" * 32,
            "provider_request_ids": [],
            "measured_cost_usd": 0.25,
            "measured_latency_ms": 1200,
        },
        "started_at": "2026-07-10T11:58:00Z",
        "finished_at": "2026-07-10T12:00:00Z",
        "recorded_from": "2026-07-10T11:58:00Z",
        "recorded_to": "2026-07-10T12:00:00Z",
    }


def _partial_run() -> Any:
    payload = _base_run(PARTIAL_RUN_ID)
    payload.update(
        {
            "state": {
                "state": "partial",
                "failures": [
                    {
                        "category": "budget_exhausted",
                        "code": "TASK_TOOL_CALL_BUDGET_EXHAUSTED",
                        "stage": "research",
                        "detail": "The approved-source check used its bounded tool-call budget.",
                        "retryable": True,
                        "coverage_impact": {"failed": 0, "unresolved": 1},
                        "next_options": [
                            {
                                "action": "resume_next_run",
                                "description": "Resume the retained approved-source task next run.",
                                "requires_authorization": False,
                            }
                        ],
                    }
                ],
            },
            "coverage": {
                "status": "partial",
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
                    "max_cost_usd": 2.0,
                    "max_tool_calls": 40,
                    "max_wall_seconds": 300.0,
                    "max_fetches_per_source": 2,
                },
                "usage": {
                    "tokens_in": 200,
                    "tokens_out": 100,
                    "cost_usd": 0.25,
                    "tool_calls": 40,
                    "wall_seconds": 120.0,
                    "peak_fetches_per_source": 1,
                },
                "status": "exhausted",
                "exhausted_dimensions": ["tool_calls"],
            },
            "artifacts": [_artifact("semantic_artifact", SEMANTIC_ARTIFACT_ID, "c")],
        }
    )
    return RunEnvelope.model_validate(payload)


def _completed_run() -> Any:
    payload = _base_run(COMPLETED_RUN_ID)
    payload.update(
        {
            "state": {
                "state": "completed",
                "checkpoint_verification": {
                    "checkpoint_id": str(CHECKPOINT_ID),
                    "recovery_manifest_artifact_id": str(RECOVERY_MANIFEST_ID),
                    "verified_at": "2026-07-10T12:00:00Z",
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
                    "max_cost_usd": 2.0,
                    "max_tool_calls": 40,
                    "max_wall_seconds": 300.0,
                    "max_fetches_per_source": 2,
                },
                "usage": {
                    "tokens_in": 200,
                    "tokens_out": 100,
                    "cost_usd": 0.25,
                    "tool_calls": 4,
                    "wall_seconds": 12.0,
                    "peak_fetches_per_source": 1,
                },
                "status": "within_budget",
                "exhausted_dimensions": [],
            },
            "artifacts": [
                _artifact("semantic_artifact", SEMANTIC_ARTIFACT_ID, "c"),
                _artifact("recovery_manifest", RECOVERY_MANIFEST_ID, "2"),
            ],
        }
    )
    return RunEnvelope.model_validate(payload)


def _profile_result(*, include_fact: bool) -> Any:
    accepted_facts: list[dict[str, object]] = []
    unknowns: list[dict[str, object]] = []
    if include_fact:
        accepted_facts.append(
            {
                "fact": {
                    "fact_id": str(FACT_ID),
                    "version_no": 1,
                    "subject_id": str(ENTITY_ID),
                    "predicate": "OWNS",
                    "object_id": str(OBJECT_ID),
                    "qualifiers": {
                        "percentage": None,
                        "percentage_unknown_reason": UNKNOWN_REASON,
                    },
                    "valid_from": "2026-07-03",
                    "valid_to": None,
                    "date_unknown_reason": None,
                    "recorded_from": RECORDED_AT,
                    "recorded_to": None,
                    "status": "accepted",
                    "confidence": 0.91,
                    "evidence_ids": [str(EVIDENCE_ID)],
                    "change_op": "create",
                    "retirement_evidence_id": None,
                    "policy_version": "policy-1",
                    "extractor_version": "extractor-1",
                    "taxonomy_version": "taxonomy-1",
                    "run_id": str(COMPLETED_RUN_ID),
                    "independence_groups": ["official-filing"],
                    "last_verified_at": RECORDED_AT,
                },
                "citation_chain_refs": [str(CITATION_ID)],
            }
        )
        unknowns.append({"field": "percentage", "value": None, "reason": UNKNOWN_REASON})
    return QueryProfile.model_validate(
        {
            "document_type": "PROFILE_RESULT",
            "schema_version": "1.0.0",
            "entity_ref": str(ENTITY_ID),
            "as_of": AS_OF,
            "accepted_facts": accepted_facts,
            "unknowns": unknowns,
            "coverage": {
                "sources_checked": [str(SOURCE_ID)] if include_fact else [],
                "sources_overdue": [str(uuid5(NAMESPACE_URL, "T277 overdue source"))],
                "unresolved": [OPEN_QUESTION],
            },
        }
    )


def _empty_delta_record() -> _DeltaRecord:
    return _DeltaRecord(
        kind="delta_result",
        from_=INTERVAL_FROM,
        to=INTERVAL_TO,
        temporal_view="world",
        scope=_DeltaScope((str(ENTITY_ID),), (), ()),
        outcome="no_supported_change",
        changes=(),
        unknowns=(
            _DeltaUnknown(
                "/coverage/overdue_source_ids/0",
                "The approved source was not checked in this interval.",
            ),
        ),
        coverage=_DeltaCoverage(
            checked_source_ids=(),
            overdue_source_ids=(str(SOURCE_ID),),
            unresolved=(_DeltaUnresolved(str(ENTITY_ID), OPEN_QUESTION),),
        ),
    )


def _citation_chain() -> Any:
    content_digest = _hex("3")
    return CitationChain.model_validate(
        {
            "schema_version": "1.0.0",
            "citation_chain_id": str(CITATION_ID),
            "chain_digest": _hex("4"),
            "as_of": AS_OF,
            "belief_as_of": AS_OF,
            "assertion": {
                "assertion_id": str(ASSERTION_ID),
                "text": "Ada owns an undisclosed percentage of Acme.",
                "rendering": "subject predicate object",
                "fact_id": str(FACT_ID),
                "fact_version_no": 1,
            },
            "fact": {
                "fact_id": str(FACT_ID),
                "version_no": 1,
                "decision_id": str(DECISION_ID),
                "run_id": str(COMPLETED_RUN_ID),
                "valid_from": "2026-07-03",
                "valid_to": None,
                "date_unknown_reason": None,
                "recorded_from": RECORDED_AT,
                "recorded_to": None,
                "evidence_ids": [str(EVIDENCE_ID)],
            },
            "decision": {
                "decision_id": str(DECISION_ID),
                "fact_id": str(FACT_ID),
                "fact_version_no": 1,
                "claim_id": str(CLAIM_ID),
                "run_id": str(COMPLETED_RUN_ID),
                "decided_at": RECORDED_AT,
                "disposition": "accept",
            },
            "claim": {
                "claim_id": str(CLAIM_ID),
                "run_id": str(COMPLETED_RUN_ID),
                "semantic_digest": _hex("5"),
                "evidence_ids": [str(EVIDENCE_ID)],
            },
            "evidence_spans": [
                {
                    "evidence_id": str(EVIDENCE_ID),
                    "document_version_id": str(DOCUMENT_VERSION_ID),
                    "start_offset": 0,
                    "end_offset": len(SOURCE_TEXT),
                    "offset_coordinate_system": "unicode_code_point",
                    "offset_interval": "half_open",
                    "quoted_text": SOURCE_TEXT,
                    "content_trust": "untrusted_source_text",
                    "verdict": "entailed",
                }
            ],
            "document_versions": [
                {
                    "document_version_id": str(DOCUMENT_VERSION_ID),
                    "source_id": str(SOURCE_ID),
                    "content_digest": f"sha256:{content_digest}",
                    "blob_ref": f"blob:sha256:{content_digest}",
                    "published_at": "2026-07-04T08:00:00Z",
                    "published_at_unknown_reason": None,
                    "fetched_at": RECORDED_AT,
                }
            ],
            "sources": [
                {
                    "source_id": str(SOURCE_ID),
                    "source_key": "t277-official-filing",
                    "source_version": 1,
                    "name": "T277 official filing",
                    "producer_use": "evidence",
                }
            ],
            "run": {
                "run_id": str(COMPLETED_RUN_ID),
                "config_hash": _hex("a"),
                "run_envelope_digest": f"sha256:{_hex('6')}",
                "world_clock_as_of": AS_OF,
                "state": "completed",
            },
        }
    )


def _adapter(
    storage_read_port: _StorageReadPort,
    run_submission_port: _RunSubmissionPort,
) -> _RuntimeAdapter:
    adapter_type = getattr(runtime, "PostgresAcceptedKnowledgePorts", None)
    assert isinstance(adapter_type, type)
    try:
        adapter = adapter_type(
            storage_read_port=storage_read_port,
            run_submission_port=run_submission_port,
        )
    except TypeError as error:
        pytest.fail(
            "the production adapter must accept explicit public storage_read_port and "
            f"run_submission_port dependencies: {error}"
        )
    return cast(_RuntimeAdapter, adapter)


def _client(adapter: _RuntimeAdapter) -> TestClient:
    create_app = cast(Any, getattr(api_main, "create_app"))
    app = cast(FastAPI, create_app(adapter))
    return TestClient(app, raise_server_exceptions=False)


def test_readiness_is_delegated_to_the_public_storage_port() -> None:
    reads = _StorageReads()
    submissions = _RunSubmissions()
    adapter = _adapter(reads, submissions)

    adapter.verify_ready()

    assert reads.calls == ["verify_ready"]
    assert submissions.calls == []


def test_profile_uses_the_complete_public_storage_record_without_supplemental_sql() -> None:
    reads = _StorageReads()
    submissions = _RunSubmissions()
    with _client(_adapter(reads, submissions)) as client:
        response = client.get(
            f"/profiles/{ENTITY_ID}",
            params={"as_of": AS_OF.isoformat()},
        )

    assert response.status_code == 200, response.text
    result = QueryProfile.model_validate(response.json())
    assert result.document_type == "PROFILE_RESULT"
    assert result.accepted_facts is not None
    assert len(result.accepted_facts) == 1
    assert result.accepted_facts[0].fact.fact_id == FACT_ID
    assert result.accepted_facts[0].citation_chain_refs == [CITATION_ID]
    assert result.unknowns is not None
    assert result.unknowns[0].value is None
    assert result.unknowns[0].reason == UNKNOWN_REASON
    assert reads.calls == ["get_profile"]
    assert submissions.calls == []
    assert "application_diagnostics" not in response.json()


def test_empty_profile_is_an_explicit_valid_open_world_result() -> None:
    reads = _StorageReads()
    submissions = _RunSubmissions()
    reads.profile_record = _RecordWithDiagnostics(_profile_result(include_fact=False))
    with _client(_adapter(reads, submissions)) as client:
        response = client.get(
            f"/profiles/{ENTITY_ID}",
            params={"as_of": AS_OF.isoformat()},
        )

    assert response.status_code == 200, response.text
    result = QueryProfile.model_validate(response.json())
    assert result.document_type == "PROFILE_RESULT"
    assert result.accepted_facts == []
    assert result.unknowns == []
    assert result.coverage is not None
    assert result.coverage.sources_overdue
    assert result.coverage.unresolved == [OPEN_QUESTION]
    assert reads.calls == ["get_profile"]
    assert submissions.calls == []


def test_no_supported_delta_preserves_unknowns_and_coverage_without_sql() -> None:
    reads = _StorageReads()
    submissions = _RunSubmissions()
    with _client(_adapter(reads, submissions)) as client:
        response = client.get(
            f"/deltas/{ENTITY_ID}",
            params={
                "from": INTERVAL_FROM.isoformat(),
                "to": INTERVAL_TO.isoformat(),
                "temporal_view": "world",
            },
        )

    assert response.status_code == 200, response.text
    result = QueryDelta.model_validate(response.json()).root
    assert result.kind == "delta_result"
    assert result.outcome == "no_supported_change"
    assert result.changes == []
    assert result.unknowns
    assert result.coverage.overdue_source_ids == [str(SOURCE_ID)]
    assert result.coverage.unresolved[0].reason == OPEN_QUESTION
    assert reads.calls == ["get_delta"]
    assert submissions.calls == []


def test_completed_citation_chain_is_serialized_mechanically_from_storage() -> None:
    reads = _StorageReads()
    submissions = _RunSubmissions()
    with _client(_adapter(reads, submissions)) as client:
        response = client.get(f"/facts/{FACT_ID}/explanation")

    assert response.status_code == 200, response.text
    result = CitationChain.model_validate(response.json())
    assert result.fact.fact_id == FACT_ID
    assert result.decision.claim_id == result.claim.claim_id
    assert result.evidence_spans[0].evidence_id == EVIDENCE_ID
    assert result.run.run_id == COMPLETED_RUN_ID
    assert result.run.state == "completed"
    assert reads.calls == ["get_latest_fact_version", "get_citation_chain"]
    assert submissions.calls == []


def test_arc_008_checkpointing_fact_explanation_retains_run_status_and_actionable_retry() -> None:
    reads = _StorageReads()
    submissions = _RunSubmissions()
    reads.citation_record = None
    reads.fact_run_status = _FactRunStatus(
        run_id=PARTIAL_RUN_ID,
        state="checkpointing",
        verification_state="pending",
    )
    with _client(_adapter(reads, submissions)) as client:
        response = client.get(f"/facts/{FACT_ID}/explanation", params={"version": 1})

    assert response.status_code == 409, response.text
    assert response.json() == {
        "detail": {
            "code": "CITATION_CHAIN_NOT_READY",
            "run_id": str(PARTIAL_RUN_ID),
            "run_state": "checkpointing",
            "verification_state": "pending",
            "next_option": "Retry after checkpoint verification completes.",
        }
    }
    assert reads.calls == ["get_citation_chain", "get_fact_run_status"]
    assert submissions.calls == []


def test_arc_008_only_missing_accepted_fact_version_is_reported_as_fact_not_found() -> None:
    reads = _StorageReads()
    submissions = _RunSubmissions()
    reads.latest_fact_version = None
    reads.citation_record = None
    reads.fact_run_status = None
    with _client(_adapter(reads, submissions)) as client:
        response = client.get(f"/facts/{FACT_ID}/explanation")

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "FACT_NOT_FOUND"}}
    assert reads.calls == ["get_latest_fact_version"]
    assert submissions.calls == []


def test_arc_008_completed_run_without_citation_projection_is_incomplete_read_model() -> None:
    reads = _StorageReads()
    submissions = _RunSubmissions()
    reads.citation_record = None
    reads.fact_run_status = _FactRunStatus(
        run_id=COMPLETED_RUN_ID,
        state="completed",
        verification_state="verified",
    )
    with _client(_adapter(reads, submissions)) as client:
        response = client.get(f"/facts/{FACT_ID}/explanation", params={"version": 1})

    assert response.status_code == 503, response.text
    detail = cast(dict[str, object], response.json()["detail"])
    assert detail["code"] == "CITATION_CHAIN_READ_MODEL_INCOMPLETE"
    assert detail["run_id"] == str(COMPLETED_RUN_ID)
    assert isinstance(detail["next_option"], str) and detail["next_option"]
    assert reads.calls == ["get_citation_chain", "get_fact_run_status"]
    assert submissions.calls == []


def test_completed_run_is_read_through_the_storage_port() -> None:
    reads = _StorageReads()
    submissions = _RunSubmissions()
    with _client(_adapter(reads, submissions)) as client:
        response = client.get(f"/runs/{COMPLETED_RUN_ID}")

    assert response.status_code == 200, response.text
    result = RunEnvelope.model_validate(response.json())
    assert result.run_id == COMPLETED_RUN_ID
    assert result.state.state == "completed"
    assert reads.calls == ["get_completed_run_envelope"]
    assert submissions.calls == []
    assert "application_diagnostics" not in response.json()


def test_run_submission_and_status_preserve_an_actionable_partial_envelope() -> None:
    reads = _StorageReads()
    submissions = _RunSubmissions()
    adapter = _adapter(reads, submissions)
    request = {
        "document_type": "PROFILE_REQUEST",
        "schema_version": "1.0.0",
        "entity_ref": str(ENTITY_ID),
        "as_of": AS_OF.isoformat(),
    }
    with _client(adapter) as client:
        submitted_response = client.post("/runs", json=request)
        status_response = client.get(f"/runs/{PARTIAL_RUN_ID}")

    assert submitted_response.status_code == 202, submitted_response.text
    assert status_response.status_code == 200, status_response.text
    submitted = RunEnvelope.model_validate(submitted_response.json())
    status = RunEnvelope.model_validate(status_response.json())
    assert submitted == status
    assert status.run_id == PARTIAL_RUN_ID
    assert status.state.state == "partial"
    state = cast(Any, status.state)
    assert state.failures[0].category == "budget_exhausted"
    assert state.failures[0].coverage_impact.unresolved == 1
    assert state.failures[0].next_options
    assert status.coverage.status == "partial"
    assert status.coverage.open_questions == [OPEN_QUESTION]
    assert status.budget.status == "exhausted"
    assert status.budget.exhausted_dimensions == ["tool_calls"]
    assert submissions.calls == ["start_run", "get_run"]
    assert reads.calls == ["get_completed_run_envelope"]


def test_missing_completed_and_active_run_is_an_explicit_not_found() -> None:
    reads = _StorageReads()
    submissions = _RunSubmissions()
    missing_id = uuid5(NAMESPACE_URL, "T277 missing run")
    with _client(_adapter(reads, submissions)) as client:
        response = client.get(f"/runs/{missing_id}")

    assert response.status_code == 404, response.text
    detail = cast(dict[str, object], response.json()["detail"])
    assert detail["code"] == "RUN_NOT_FOUND"
    assert reads.calls == ["get_completed_run_envelope"]
    assert submissions.calls == ["get_run"]
