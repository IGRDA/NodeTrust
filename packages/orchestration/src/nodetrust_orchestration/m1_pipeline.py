"""Finite MIL-1 application pipeline over capability-minimal Protocol ports."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Protocol

from .replay import ReplayError


class PlannerPort(Protocol):
    """Plan bounded research without receiving fetched document content."""

    def plan(
        self,
        context: Mapping[str, object],
        *,
        max_tasks: int,
    ) -> Sequence[Mapping[str, object]]: ...


class SourceDocument(Protocol):
    """Reference-bearing document returned only through the Source capability."""

    @property
    def document_version_id(self) -> str: ...


class SourcePort(Protocol):
    """Acquire a time-gated document or an exact retained recording."""

    def acquire(
        self,
        task: Mapping[str, object],
        *,
        mode: str,
    ) -> SourceDocument: ...


class DocumentRetentionPort(Protocol):
    """Retain Source output before extraction sees its identifier."""

    def retain(self, document: SourceDocument) -> str: ...


class ExtractorPort(Protocol):
    """Produce an unjudged ClaimSet payload from a retained document reference."""

    def extract(
        self,
        document_version_id: str,
        *,
        run_id: str,
    ) -> Mapping[str, object]: ...


class ArtifactReference(Protocol):
    """Content address crossing from the mechanical signer to the verifier."""

    @property
    def address(self) -> str: ...


class SignerPort(Protocol):
    """Publish a detached, signed ClaimSet artifact."""

    def publish(self, claimset: Mapping[str, object]) -> ArtifactReference: ...


class VerifiedClaimSet(Protocol):
    """Authenticated ClaimSet exposed only after ordered verification."""

    @property
    def payload(self) -> Mapping[str, object]: ...

    @property
    def semantic_digest(self) -> str: ...


class VerifierPort(Protocol):
    """Resolve and verify a detached ClaimSet before payload use."""

    def verify(self, artifact_address: str) -> VerifiedClaimSet: ...


class AdjudicatorPort(Protocol):
    """Decide a verified ClaimSet without acquiring third-party content."""

    def adjudicate(self, claimset: VerifiedClaimSet) -> Mapping[str, object]: ...


class CommitReceipt(Protocol):
    """Authoritative commit result and its ordered outbox events."""

    @property
    def fact_ids(self) -> Sequence[str]: ...


class SecurityDefinerCommitPort(Protocol):
    """Commit through the storage-owned SECURITY DEFINER boundary."""

    def commit(
        self,
        claimset: VerifiedClaimSet,
        decision: Mapping[str, object],
    ) -> CommitReceipt: ...


class ProjectionOutcome(Protocol):
    """Monotonic derived-graph projection position."""

    @property
    def checkpoint_position(self) -> int: ...


class ProjectionPort(Protocol):
    """Project committed outbox events without becoming authority."""

    def project(self, receipt: CommitReceipt) -> ProjectionOutcome: ...


@dataclass(frozen=True, slots=True)
class M1RunResult:
    """Small truthful outcome of one bounded M1 entity-day pipeline run."""

    run_id: str
    state: str
    semantic_digest: str | None
    task_count: int
    document_version_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    fact_ids: tuple[str, ...]
    projection_checkpoint: int | None
    failure_codes: tuple[str, ...]
    open_questions: tuple[str, ...]
    next_options: tuple[str, ...]


class M1ApplicationPipeline:
    """Sequence one finite entity-day while preserving capability boundaries."""

    def __init__(
        self,
        *,
        planner: PlannerPort,
        source: SourcePort,
        documents: DocumentRetentionPort,
        extractor: ExtractorPort,
        signer: SignerPort,
        verifier: VerifierPort,
        adjudicator: AdjudicatorPort,
        committer: SecurityDefinerCommitPort,
        projection: ProjectionPort,
        max_research_tasks: int,
        max_source_requests: int,
    ) -> None:
        _positive_budget(max_research_tasks, name="max_research_tasks")
        _positive_budget(max_source_requests, name="max_source_requests")
        _reject_collapsed_capabilities(
            producer=(planner, source, documents, extractor, signer),
            committer=(verifier, adjudicator, committer, projection),
        )
        self._planner = planner
        self._source = source
        self._documents = documents
        self._extractor = extractor
        self._signer = signer
        self._verifier = verifier
        self._adjudicator = adjudicator
        self._committer = committer
        self._projection = projection
        self._max_research_tasks = max_research_tasks
        self._max_source_requests = max_source_requests

    def run_one_day(self, request: Mapping[str, object]) -> M1RunResult:
        """Run the bounded trust sequence, stopping with actionable partial state."""

        run_id = _nonblank(request.get("run_id"), name="run_id")
        mode = _nonblank(request.get("mode"), name="mode")
        if mode not in {"capture", "replay"}:
            raise ValueError("mode must be capture or replay")

        plan_context = _planner_context(request, run_id=run_id)
        planned = self._planner.plan(
            plan_context,
            max_tasks=self._max_research_tasks,
        )
        tasks = _detached_tasks(planned)
        if len(tasks) > self._max_research_tasks:
            return _partial_result(
                run_id,
                code="plan-budget-exceeded",
                question="Reduce the day plan to the accepted research-task budget.",
                options=(
                    "reduce the plan to the accepted bounded task budget",
                    "split deferred research into a later bounded run",
                ),
            )
        if len(tasks) > self._max_source_requests:
            return _partial_result(
                run_id,
                code="source-budget-exceeded",
                question="The accepted plan exceeds the source-request budget.",
                options=(
                    "reduce the plan to the accepted source-request budget",
                    "defer remaining source requests to a later bounded run",
                ),
            )

        document_version_ids: list[str] = []
        evidence_ids: list[str] = []
        fact_ids: list[str] = []
        semantic_digests: list[str] = []
        checkpoint: int | None = None

        for task in tasks:
            try:
                document = self._source.acquire(deepcopy(task), mode=mode)
            except ReplayError as error:
                return M1RunResult(
                    run_id=run_id,
                    state="partial",
                    semantic_digest=_combined_digest(semantic_digests),
                    task_count=len(semantic_digests),
                    document_version_ids=tuple(document_version_ids),
                    evidence_ids=tuple(evidence_ids),
                    fact_ids=tuple(fact_ids),
                    projection_checkpoint=checkpoint,
                    failure_codes=(error.code,),
                    open_questions=(
                        "Obtain the exact retained recording for the approved ownership source.",
                    ),
                    next_options=(
                        "capture the missing request through the allowlisted Source port",
                        "attach the exact content-addressed recording and retry replay",
                    ),
                )

            document_version_id = self._documents.retain(document)
            claimset = self._extractor.extract(document_version_id, run_id=run_id)
            artifact = self._signer.publish(claimset)
            verified = self._verifier.verify(artifact.address)
            decision = self._adjudicator.adjudicate(verified)
            receipt = self._committer.commit(verified, decision)
            projected = self._projection.project(receipt)

            _append_unique(document_version_ids, document_version_id)
            for evidence_id in _evidence_ids(verified.payload):
                _append_unique(evidence_ids, evidence_id)
            for fact_id in receipt.fact_ids:
                _append_unique(fact_ids, fact_id)
            semantic_digests.append(verified.semantic_digest)
            checkpoint = projected.checkpoint_position

        return M1RunResult(
            run_id=run_id,
            state="checkpointing",
            semantic_digest=_combined_digest(semantic_digests),
            task_count=len(tasks),
            document_version_ids=tuple(document_version_ids),
            evidence_ids=tuple(evidence_ids),
            fact_ids=tuple(fact_ids),
            projection_checkpoint=checkpoint,
            failure_codes=(),
            open_questions=(),
            next_options=(),
        )


def _planner_context(
    request: Mapping[str, object],
    *,
    run_id: str,
) -> dict[str, object]:
    allowed = ("entity_id", "as_of", "seed", "accepted_context")
    context = {key: deepcopy(request[key]) for key in allowed if key in request}
    context["run_id"] = run_id
    return context


def _detached_tasks(
    planned: Sequence[Mapping[str, object]],
) -> tuple[dict[str, object], ...]:
    if isinstance(planned, (str, bytes, bytearray)):
        raise TypeError("planned tasks must be a sequence of mappings")
    tasks: list[dict[str, object]] = []
    for index, task in enumerate(planned):
        if not isinstance(task, Mapping):
            raise TypeError(f"planned task {index} must be a mapping")
        tasks.append(deepcopy(dict(task)))
    return tuple(tasks)


def _evidence_ids(payload: Mapping[str, object]) -> tuple[str, ...]:
    raw_evidence = payload.get("evidence", ())
    if not isinstance(raw_evidence, Sequence) or isinstance(raw_evidence, (str, bytes, bytearray)):
        raise ValueError("verified ClaimSet evidence must be a sequence")
    identifiers: list[str] = []
    for index, evidence in enumerate(raw_evidence):
        if not isinstance(evidence, Mapping):
            raise ValueError(f"verified ClaimSet evidence {index} must be a mapping")
        evidence_id = _nonblank(evidence.get("evidence_id"), name="evidence_id")
        _append_unique(identifiers, evidence_id)
    return tuple(identifiers)


def _combined_digest(digests: Sequence[str]) -> str | None:
    if not digests:
        return None
    if len(digests) == 1:
        return digests[0]
    framed = b"".join(
        len(value.encode("utf-8")).to_bytes(8, "big") + value.encode("utf-8") for value in digests
    )
    return f"sha256:{hashlib.sha256(framed).hexdigest()}"


def _partial_result(
    run_id: str,
    *,
    code: str,
    question: str,
    options: tuple[str, ...],
) -> M1RunResult:
    return M1RunResult(
        run_id=run_id,
        state="partial",
        semantic_digest=None,
        task_count=0,
        document_version_ids=(),
        evidence_ids=(),
        fact_ids=(),
        projection_checkpoint=None,
        failure_codes=(code,),
        open_questions=(question,),
        next_options=options,
    )


def _append_unique(values: list[str], value: object) -> None:
    normalized = _nonblank(value, name="identifier")
    if normalized not in values:
        values.append(normalized)


def _nonblank(value: object, *, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonblank string")
    return value


def _positive_budget(value: object, *, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _reject_collapsed_capabilities(
    *,
    producer: Sequence[object],
    committer: Sequence[object],
) -> None:
    producer_ids = {id(capability) for capability in producer}
    if any(id(capability) in producer_ids for capability in committer):
        raise ValueError("Producer and Committer capabilities must be distinct objects")


__all__ = [
    "AdjudicatorPort",
    "DocumentRetentionPort",
    "ExtractorPort",
    "M1ApplicationPipeline",
    "M1RunResult",
    "PlannerPort",
    "ProjectionPort",
    "SecurityDefinerCommitPort",
    "SignerPort",
    "SourcePort",
    "VerifierPort",
]
