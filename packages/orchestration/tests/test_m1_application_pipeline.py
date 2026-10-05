"""OPS-002/ARC-003 acceptance tests for the finite MIL-1 application pipeline."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib import import_module
from typing import Protocol, cast

ENTITY_ID = "50000000-0000-4000-8000-000000000001"
SOURCE_ID = "50000000-0000-4000-8000-000000000002"
DOCUMENT_VERSION_ID = "50000000-0000-4000-8000-000000000003"
EVIDENCE_ID = "50000000-0000-4000-8000-000000000004"
FACT_ID = "50000000-0000-4000-8000-000000000005"
CAPTURE_RUN_ID = "50000000-0000-4000-8000-000000000006"
REPLAY_RUN_ID = "50000000-0000-4000-8000-000000000007"
TASK_ID = "50000000-0000-4000-8000-000000000008"
AS_OF = "2026-06-01"
SOURCE_TEXT = b"Acme Holdings owns 51 percent of Beta SA."
OPEN_QUESTION = "Obtain the exact retained recording for the approved ownership source."
SAFE_RECORDING_OPTIONS = (
    "capture the missing request through the allowlisted Source port",
    "attach the exact content-addressed recording and retry replay",
)


class _ReplayErrorFactory(Protocol):
    def __call__(
        self,
        code: str,
        *,
        request_hash: str | None = None,
    ) -> Exception: ...


@dataclass(frozen=True, slots=True)
class _SourceDocument:
    document_version_id: str
    source_id: str
    request_hash: str
    content: bytes
    ingress_port: str = "Source"


@dataclass(frozen=True, slots=True)
class _ArtifactReference:
    address: str


@dataclass(frozen=True, slots=True)
class _VerifiedClaimSet:
    payload: Mapping[str, object]
    semantic_digest: str
    signature_verified: bool = True
    payload_digest_verified: bool = True
    semantic_digest_verified: bool = True


@dataclass(frozen=True, slots=True)
class _OutboxEvent:
    position: int
    semantic_key: str


@dataclass(frozen=True, slots=True)
class _CommitReceipt:
    run_id: str
    fact_ids: tuple[str, ...]
    events: tuple[_OutboxEvent, ...]


@dataclass(frozen=True, slots=True)
class _ProjectionOutcome:
    checkpoint_position: int


class _PlannerPort(Protocol):
    def plan(
        self,
        context: Mapping[str, object],
        *,
        max_tasks: int,
    ) -> Sequence[Mapping[str, object]]: ...


class _SourcePort(Protocol):
    def acquire(
        self,
        task: Mapping[str, object],
        *,
        mode: str,
    ) -> _SourceDocument: ...


class _DocumentRetentionPort(Protocol):
    def retain(self, document: _SourceDocument) -> str: ...


class _ExtractorPort(Protocol):
    def extract(
        self,
        document_version_id: str,
        *,
        run_id: str,
    ) -> Mapping[str, object]: ...


class _SignerPort(Protocol):
    def publish(self, claimset: Mapping[str, object]) -> _ArtifactReference: ...


class _VerifierPort(Protocol):
    def verify(self, artifact_address: str) -> _VerifiedClaimSet: ...


class _AdjudicatorPort(Protocol):
    def adjudicate(self, claimset: _VerifiedClaimSet) -> Mapping[str, object]: ...


class _SecurityDefinerCommitPort(Protocol):
    def commit(
        self,
        claimset: _VerifiedClaimSet,
        decision: Mapping[str, object],
    ) -> _CommitReceipt: ...


class _ProjectionPort(Protocol):
    def project(self, receipt: _CommitReceipt) -> _ProjectionOutcome: ...


class _RunResult(Protocol):
    run_id: str
    state: str
    semantic_digest: str | None
    task_count: int
    document_version_ids: Sequence[str]
    evidence_ids: Sequence[str]
    fact_ids: Sequence[str]
    projection_checkpoint: int | None
    failure_codes: Sequence[str]
    open_questions: Sequence[str]
    next_options: Sequence[str]


class _Pipeline(Protocol):
    def run_one_day(self, request: Mapping[str, object]) -> _RunResult: ...


class _PipelineFactory(Protocol):
    def __call__(
        self,
        *,
        planner: _PlannerPort,
        source: _SourcePort,
        documents: _DocumentRetentionPort,
        extractor: _ExtractorPort,
        signer: _SignerPort,
        verifier: _VerifierPort,
        adjudicator: _AdjudicatorPort,
        committer: _SecurityDefinerCommitPort,
        projection: _ProjectionPort,
        max_research_tasks: int,
        max_source_requests: int,
    ) -> _Pipeline: ...


@dataclass(frozen=True, slots=True)
class _Api:
    pipeline: _PipelineFactory
    replay_error: _ReplayErrorFactory


def _public_api() -> _Api:
    public = import_module("nodetrust_orchestration")
    required = ("M1ApplicationPipeline", "ReplayError")
    missing = [name for name in required if not callable(getattr(public, name, None))]
    assert not missing, (
        "T260 must expose the finite public M1 pipeline boundary; missing: " + ", ".join(missing)
    )
    return _Api(
        pipeline=cast(_PipelineFactory, getattr(public, "M1ApplicationPipeline")),
        replay_error=cast(_ReplayErrorFactory, getattr(public, "ReplayError")),
    )


@dataclass(slots=True)
class _Planner:
    trace: list[str]
    tasks: Sequence[Mapping[str, object]]
    calls: list[tuple[Mapping[str, object], int]] = field(default_factory=list)

    def plan(
        self,
        context: Mapping[str, object],
        *,
        max_tasks: int,
    ) -> Sequence[Mapping[str, object]]:
        assert "content" not in context
        assert SOURCE_TEXT.decode() not in str(context)
        self.trace.append("plan")
        self.calls.append((dict(context), max_tasks))
        return tuple(dict(task) for task in self.tasks)


@dataclass(slots=True)
class _Source:
    trace: list[str]
    replay_error: _ReplayErrorFactory
    recordings: dict[str, _SourceDocument] = field(default_factory=dict)
    live_calls: int = 0
    replay_calls: int = 0

    def acquire(
        self,
        task: Mapping[str, object],
        *,
        mode: str,
    ) -> _SourceDocument:
        request_hash = task.get("request_hash")
        assert isinstance(request_hash, str)
        assert task.get("source_id") == SOURCE_ID
        if mode == "capture":
            self.trace.append("source:capture")
            self.live_calls += 1
            document = _SourceDocument(
                document_version_id=DOCUMENT_VERSION_ID,
                source_id=SOURCE_ID,
                request_hash=request_hash,
                content=SOURCE_TEXT,
            )
            self.recordings[request_hash] = document
            return document
        if mode == "replay":
            self.trace.append("source:replay")
            self.replay_calls += 1
            try:
                return self.recordings[request_hash]
            except KeyError as error:
                raise self.replay_error(
                    "recording-miss",
                    request_hash=request_hash,
                ) from error
        raise AssertionError(f"unexpected acquisition mode: {mode}")


@dataclass(slots=True)
class _Documents:
    trace: list[str]
    retained: dict[str, bytes] = field(default_factory=dict)

    def retain(self, document: _SourceDocument) -> str:
        assert document.ingress_port == "Source"
        self.trace.append("retain-document")
        previous = self.retained.setdefault(document.document_version_id, document.content)
        assert previous == document.content
        return document.document_version_id


@dataclass(slots=True)
class _Extractor:
    trace: list[str]
    documents: _Documents

    def extract(
        self,
        document_version_id: str,
        *,
        run_id: str,
    ) -> Mapping[str, object]:
        self.trace.append("extract")
        content = self.documents.retained[document_version_id]
        quote = b"owns 51 percent"
        start = content.index(quote)
        return {
            "run_id": run_id,
            "document_version_ids": [document_version_id],
            "claims": [
                {
                    "predicate": "OWNS",
                    "subject_id": ENTITY_ID,
                    "object_id": "50000000-0000-4000-8000-000000000009",
                    "evidence_ids": [EVIDENCE_ID],
                }
            ],
            "evidence": [
                {
                    "evidence_id": EVIDENCE_ID,
                    "document_version_id": document_version_id,
                    "start_offset": start,
                    "end_offset": start + len(quote),
                    "quoted_text": quote.decode(),
                }
            ],
        }


@dataclass(frozen=True, slots=True)
class _SignedArtifact:
    claimset: Mapping[str, object]
    semantic_digest: str


@dataclass(slots=True)
class _Signer:
    trace: list[str]
    artifacts: dict[str, _SignedArtifact] = field(default_factory=dict)
    references: list[_ArtifactReference] = field(default_factory=list)

    def publish(self, claimset: Mapping[str, object]) -> _ArtifactReference:
        self.trace.append("sign-detached")
        payload = json.loads(_canonical(claimset))
        assert isinstance(payload, dict)
        semantic = {
            "claims": payload["claims"],
            "document_version_ids": payload["document_version_ids"],
            "evidence": payload["evidence"],
        }
        semantic_digest = f"sha256:{hashlib.sha256(_canonical(semantic)).hexdigest()}"
        address = f"sha256:{hashlib.sha256(_canonical(payload)).hexdigest()}"
        reference = _ArtifactReference(address)
        self.artifacts[address] = _SignedArtifact(payload, semantic_digest)
        self.references.append(reference)
        return reference


@dataclass(slots=True)
class _Verifier:
    trace: list[str]
    signer: _Signer

    def verify(self, artifact_address: str) -> _VerifiedClaimSet:
        artifact = self.signer.artifacts[artifact_address]
        self.trace.extend(
            (
                "verify-envelope",
                "verify-signature",
                "verify-payload-digest",
                "parse-payload",
                "verify-semantic-digest",
            )
        )
        return _VerifiedClaimSet(
            payload=artifact.claimset,
            semantic_digest=artifact.semantic_digest,
        )


@dataclass(slots=True)
class _Adjudicator:
    trace: list[str]
    calls: list[_VerifiedClaimSet] = field(default_factory=list)

    def adjudicate(self, claimset: _VerifiedClaimSet) -> Mapping[str, object]:
        assert claimset.signature_verified
        assert claimset.payload_digest_verified
        assert claimset.semantic_digest_verified
        self.trace.append("adjudicate")
        self.calls.append(claimset)
        return {
            "disposition": "accept",
            "fact_ids": [FACT_ID],
            "evidence_ids": [EVIDENCE_ID],
        }


@dataclass(slots=True)
class _Committer:
    trace: list[str]
    calls: list[tuple[_VerifiedClaimSet, Mapping[str, object]]] = field(default_factory=list)
    receipts: dict[str, _CommitReceipt] = field(default_factory=dict)

    def commit(
        self,
        claimset: _VerifiedClaimSet,
        decision: Mapping[str, object],
    ) -> _CommitReceipt:
        assert claimset.signature_verified
        assert claimset.payload_digest_verified
        assert claimset.semantic_digest_verified
        assert decision["disposition"] == "accept"
        self.trace.append("commit:security-definer")
        self.calls.append((claimset, dict(decision)))
        run_id = claimset.payload.get("run_id")
        assert isinstance(run_id, str)
        return self.receipts.setdefault(
            claimset.semantic_digest,
            _CommitReceipt(
                run_id=run_id,
                fact_ids=(FACT_ID,),
                events=(
                    _OutboxEvent(2, f"fact:{FACT_ID}"),
                    _OutboxEvent(1, f"entity:{ENTITY_ID}"),
                ),
            ),
        )


@dataclass(slots=True)
class _Projection:
    trace: list[str]
    checkpoint_position: int = 0
    applied: dict[int, str] = field(default_factory=dict)

    def project(self, receipt: _CommitReceipt) -> _ProjectionOutcome:
        for event in sorted(receipt.events, key=lambda item: item.position):
            previous = self.applied.get(event.position)
            if previous is not None:
                assert previous == event.semantic_key
                continue
            assert event.position == self.checkpoint_position + 1
            self.trace.append(f"project:{event.position}")
            self.applied[event.position] = event.semantic_key
            self.checkpoint_position = event.position
            self.trace.append(f"checkpoint:{event.position}")
        return _ProjectionOutcome(self.checkpoint_position)


@dataclass(frozen=True, slots=True)
class _Fixture:
    pipeline: _Pipeline
    trace: list[str]
    planner: _Planner
    source: _Source
    documents: _Documents
    signer: _Signer
    adjudicator: _Adjudicator
    committer: _Committer
    projection: _Projection


def _fixture(
    api: _Api,
    *,
    task_count: int = 1,
    recordings: Mapping[str, _SourceDocument] | None = None,
) -> _Fixture:
    trace: list[str] = []
    tasks = tuple(
        {
            "task_id": f"{TASK_ID[:-1]}{index + 1}",
            "entity_id": ENTITY_ID,
            "source_id": SOURCE_ID,
            "request_hash": _request_hash(index),
            "question": "Find current direct ownership.",
        }
        for index in range(task_count)
    )
    planner = _Planner(trace, tasks)
    source = _Source(trace, api.replay_error, dict(recordings or {}))
    documents = _Documents(trace)
    extractor = _Extractor(trace, documents)
    signer = _Signer(trace)
    verifier = _Verifier(trace, signer)
    adjudicator = _Adjudicator(trace)
    committer = _Committer(trace)
    projection = _Projection(trace)
    pipeline = api.pipeline(
        planner=planner,
        source=source,
        documents=documents,
        extractor=extractor,
        signer=signer,
        verifier=verifier,
        adjudicator=adjudicator,
        committer=committer,
        projection=projection,
        max_research_tasks=1,
        max_source_requests=1,
    )
    return _Fixture(
        pipeline,
        trace,
        planner,
        source,
        documents,
        signer,
        adjudicator,
        committer,
        projection,
    )


def _request(*, run_id: str, mode: str) -> Mapping[str, object]:
    return {
        "run_id": run_id,
        "entity_id": ENTITY_ID,
        "as_of": AS_OF,
        "mode": mode,
        "seed": 104729,
        "accepted_context": {
            "fact_ids": [],
            "open_questions": [],
        },
    }


def _request_hash(index: int = 0) -> str:
    body = {
        "as_of": AS_OF,
        "entity_id": ENTITY_ID,
        "source_id": SOURCE_ID,
        "task_index": index,
    }
    return f"sha256:{hashlib.sha256(_canonical(body)).hexdigest()}"


def _canonical(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode()


def test_capture_runs_the_bounded_trust_order_to_a_projection_checkpoint() -> None:
    api = _public_api()
    fixture = _fixture(api)

    result = fixture.pipeline.run_one_day(_request(run_id=CAPTURE_RUN_ID, mode="capture"))

    assert result.run_id == CAPTURE_RUN_ID
    assert result.state == "checkpointing"
    assert result.state != "completed"
    assert result.task_count == 1
    assert tuple(result.document_version_ids) == (DOCUMENT_VERSION_ID,)
    assert tuple(result.evidence_ids) == (EVIDENCE_ID,)
    assert tuple(result.fact_ids) == (FACT_ID,)
    assert result.projection_checkpoint == 2
    assert result.semantic_digest is not None
    assert tuple(result.failure_codes) == ()
    assert fixture.trace == [
        "plan",
        "source:capture",
        "retain-document",
        "extract",
        "sign-detached",
        "verify-envelope",
        "verify-signature",
        "verify-payload-digest",
        "parse-payload",
        "verify-semantic-digest",
        "adjudicate",
        "commit:security-definer",
        "project:1",
        "checkpoint:1",
        "project:2",
        "checkpoint:2",
    ]
    assert fixture.planner.calls[0][1] == 1
    assert fixture.source.live_calls == 1
    assert fixture.documents.retained[DOCUMENT_VERSION_ID] == SOURCE_TEXT
    assert len(fixture.signer.references) == 1
    signed_reference = fixture.signer.references[0]
    assert not hasattr(signed_reference, "payload")
    retained_claimset = fixture.signer.artifacts[signed_reference.address].claimset
    assert retained_claimset["document_version_ids"] == [DOCUMENT_VERSION_ID]
    retained_evidence = cast(
        Sequence[Mapping[str, object]],
        retained_claimset["evidence"],
    )
    assert [item["evidence_id"] for item in retained_evidence] == [EVIDENCE_ID]
    assert len(fixture.adjudicator.calls) == len(fixture.committer.calls) == 1


def test_exact_replay_is_network_free_and_semantically_deterministic() -> None:
    api = _public_api()
    fixture = _fixture(api)

    captured = fixture.pipeline.run_one_day(_request(run_id=CAPTURE_RUN_ID, mode="capture"))
    replayed = fixture.pipeline.run_one_day(_request(run_id=REPLAY_RUN_ID, mode="replay"))

    assert captured.run_id != replayed.run_id
    assert captured.semantic_digest == replayed.semantic_digest
    assert tuple(captured.document_version_ids) == tuple(replayed.document_version_ids)
    assert tuple(captured.evidence_ids) == tuple(replayed.evidence_ids)
    assert tuple(captured.fact_ids) == tuple(replayed.fact_ids)
    assert captured.projection_checkpoint == replayed.projection_checkpoint == 2
    assert captured.state == replayed.state == "checkpointing"
    assert fixture.source.live_calls == 1
    assert fixture.source.replay_calls == 1
    assert fixture.projection.applied == {
        1: f"entity:{ENTITY_ID}",
        2: f"fact:{FACT_ID}",
    }


def test_recording_miss_is_partial_actionable_and_never_falls_back_live() -> None:
    api = _public_api()
    fixture = _fixture(api)

    result = fixture.pipeline.run_one_day(_request(run_id=REPLAY_RUN_ID, mode="replay"))

    assert result.state == "partial"
    assert result.state != "completed"
    assert result.semantic_digest is None
    assert result.projection_checkpoint is None
    assert "recording-miss" in result.failure_codes
    assert OPEN_QUESTION in result.open_questions
    assert all(option in result.next_options for option in SAFE_RECORDING_OPTIONS)
    assert fixture.source.live_calls == 0
    assert fixture.source.replay_calls == 1
    assert fixture.trace == ["plan", "source:replay"]
    assert fixture.documents.retained == {}
    assert fixture.signer.artifacts == {}
    assert fixture.adjudicator.calls == []
    assert fixture.committer.calls == []
    assert fixture.projection.applied == {}


def test_over_budget_plan_is_partial_before_any_source_or_write_capability() -> None:
    api = _public_api()
    fixture = _fixture(api, task_count=2)

    result = fixture.pipeline.run_one_day(_request(run_id=CAPTURE_RUN_ID, mode="capture"))

    assert result.state == "partial"
    assert result.task_count == 0
    assert "plan-budget-exceeded" in result.failure_codes
    assert result.open_questions
    assert any(
        marker in option.casefold()
        for option in result.next_options
        for marker in ("defer", "split", "reduce")
    )
    assert fixture.trace == ["plan"]
    assert fixture.source.live_calls == 0
    assert fixture.documents.retained == {}
    assert fixture.committer.calls == []
    assert fixture.projection.applied == {}
