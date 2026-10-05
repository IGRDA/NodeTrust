"""ARC-010 acceptance tests for one-artifact Producer/Committer role steps."""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast
from uuid import UUID

import pytest
from nodetrust_contracts import ClaimSetPayload, EvidencePack, ResearchTask
from nodetrust_orchestration import (
    ArtifactLease,
    ArtifactMailbox,
    ArtifactReference,
    SignedClaimSetReference,
    VerifiedClaimSet,
)

ENTITY_ID = UUID("91000000-0000-4000-8000-000000000001")
RUN_ID = UUID("91000000-0000-4000-8000-000000000002")
TASK_ID = UUID("91000000-0000-4000-8000-000000000003")
CLAIMSET_ID = UUID("91000000-0000-4000-8000-000000000004")
RECORDED_FROM = "2026-09-08T12:13:14Z"
SIGNED_ADDRESS = f"sha256:{'a' * 64}"
FAILURE_MARKER = "untrusted-payload-must-not-appear-in-an-outcome"

type _JsonValue = None | bool | int | float | str | list["_JsonValue"] | dict[str, "_JsonValue"]
type _JsonObject = dict[str, _JsonValue]


class _RoleStepResult(Protocol):
    actor: str
    state: str
    input_message_type: str | None
    output_message_type: str | None
    failure_codes: Sequence[str]
    next_options: Sequence[str]


class _RoleStep(Protocol):
    def run_once(self) -> _RoleStepResult: ...


class _ResearchPort(Protocol):
    def research(self, task: ResearchTask) -> EvidencePack: ...


class _ExtractionPort(Protocol):
    def extract(self, evidence: EvidencePack) -> ClaimSetPayload: ...


class _SignerPort(Protocol):
    def sign(
        self,
        payload: Mapping[str, object],
        *,
        recorded_from: str,
    ) -> SignedClaimSetReference: ...


class _VerifierPort(Protocol):
    def verify(self, artifact_address: str) -> VerifiedClaimSet: ...


class _CommitPort(Protocol):
    def commit(self, claimset: VerifiedClaimSet) -> object: ...


class _RoleMailbox(Protocol):
    def publish(
        self,
        *,
        message_type: str,
        payload: bytes,
        producer_id: str,
        target_actor: str,
        entity_id: str,
        ordering_key: str,
    ) -> ArtifactReference: ...

    def claim_next(self, *, target_actor: str, owner_id: str) -> ArtifactLease | None: ...

    def read_payload(self, lease: object, *, owner_id: str) -> bytes: ...

    def complete(self, lease: object, *, owner_id: str) -> None: ...

    def release(self, lease: object, *, owner_id: str) -> None: ...


class _ResearcherFactory(Protocol):
    def __call__(
        self,
        mailbox: _RoleMailbox,
        research: _ResearchPort,
        *,
        owner_id: str,
    ) -> _RoleStep: ...


class _ExtractorFactory(Protocol):
    def __call__(
        self,
        mailbox: _RoleMailbox,
        extractor: _ExtractionPort,
        *,
        owner_id: str,
    ) -> _RoleStep: ...


class _SignerFactory(Protocol):
    def __call__(
        self,
        mailbox: _RoleMailbox,
        signer: _SignerPort,
        *,
        owner_id: str,
        recorded_from: Callable[[], str],
    ) -> _RoleStep: ...


class _CommitterFactory(Protocol):
    def __call__(
        self,
        mailbox: _RoleMailbox,
        verifier: _VerifierPort,
        committer: _CommitPort,
        *,
        owner_id: str,
    ) -> _RoleStep: ...


@dataclass(frozen=True, slots=True)
class _Publication:
    reference: ArtifactReference
    payload: bytes


class _RecordingMailbox:
    def __init__(self, root: Path, *, max_artifact_bytes: int = 1_000_000) -> None:
        self._mailbox = ArtifactMailbox(root, max_artifact_bytes=max_artifact_bytes)
        self.trace: list[str] = []
        self.publications: list[_Publication] = []
        self.fail_publication_type: str | None = None

    def publish(
        self,
        *,
        message_type: str,
        payload: bytes,
        producer_id: str,
        target_actor: str,
        entity_id: str,
        ordering_key: str,
    ) -> ArtifactReference:
        if message_type == self.fail_publication_type:
            self.trace.append(f"publish-failed:{message_type}:{target_actor}")
            raise RuntimeError(FAILURE_MARKER)
        reference = self._mailbox.publish(
            message_type=message_type,
            payload=payload,
            producer_id=producer_id,
            target_actor=target_actor,
            entity_id=entity_id,
            ordering_key=ordering_key,
        )
        self.trace.append(f"publish:{message_type}:{target_actor}")
        self.publications.append(_Publication(reference=reference, payload=payload))
        return reference

    def claim_next(self, *, target_actor: str, owner_id: str) -> ArtifactLease | None:
        lease = self._mailbox.claim_next(target_actor=target_actor, owner_id=owner_id)
        state = "leased" if lease is not None else "idle"
        self.trace.append(f"claim:{target_actor}:{state}")
        return lease

    def read_payload(self, lease: object, *, owner_id: str) -> bytes:
        message_type = lease.message_type if isinstance(lease, ArtifactLease) else "invalid"
        self.trace.append(f"read:{message_type}")
        return self._mailbox.read_payload(lease, owner_id=owner_id)

    def complete(self, lease: object, *, owner_id: str) -> None:
        self._mailbox.complete(lease, owner_id=owner_id)
        message_type = lease.message_type if isinstance(lease, ArtifactLease) else "invalid"
        self.trace.append(f"complete:{message_type}")

    def release(self, lease: object, *, owner_id: str) -> None:
        self._mailbox.release(lease, owner_id=owner_id)
        message_type = lease.message_type if isinstance(lease, ArtifactLease) else "invalid"
        self.trace.append(f"release:{message_type}")

    def list_ready(self, *, target_actor: str) -> tuple[ArtifactReference, ...]:
        return self._mailbox.list_ready(target_actor=target_actor)


@dataclass(slots=True)
class _Research:
    output: EvidencePack
    failure: Exception | None = None
    calls: list[ResearchTask] = field(default_factory=list)

    def research(self, task: ResearchTask) -> EvidencePack:
        self.calls.append(task)
        if self.failure is not None:
            raise self.failure
        return self.output


@dataclass(slots=True)
class _Extractor:
    output: ClaimSetPayload
    failure: Exception | None = None
    calls: list[EvidencePack] = field(default_factory=list)

    def extract(self, evidence: EvidencePack) -> ClaimSetPayload:
        self.calls.append(evidence)
        if self.failure is not None:
            raise self.failure
        return self.output


@dataclass(slots=True)
class _Signer:
    output: SignedClaimSetReference
    failure: Exception | None = None
    calls: list[tuple[Mapping[str, object], str]] = field(default_factory=list)

    def sign(
        self,
        payload: Mapping[str, object],
        *,
        recorded_from: str,
    ) -> SignedClaimSetReference:
        self.calls.append((payload, recorded_from))
        if self.failure is not None:
            raise self.failure
        return self.output


@dataclass(slots=True)
class _Verifier:
    output: VerifiedClaimSet
    trace: list[str]
    failure: Exception | None = None
    calls: list[str] = field(default_factory=list)

    def verify(self, artifact_address: str) -> VerifiedClaimSet:
        self.trace.append("verify:signature")
        self.calls.append(artifact_address)
        if self.failure is not None:
            raise self.failure
        return self.output


@dataclass(slots=True)
class _Committer:
    trace: list[str]
    failure: Exception | None = None
    calls: list[VerifiedClaimSet] = field(default_factory=list)

    def commit(self, claimset: VerifiedClaimSet) -> object:
        assert claimset.signature_verified
        assert claimset.payload_digest_verified
        assert claimset.semantic_digest_verified
        self.trace.append("commit:payload-access")
        self.calls.append(claimset)
        assert claimset.payload["run_id"] == str(RUN_ID)
        if self.failure is not None:
            raise self.failure
        return {"state": "checkpointing"}


@dataclass(slots=True)
class _FixedRecordedFrom:
    value: str
    calls: int = 0

    def __call__(self) -> str:
        self.calls += 1
        return self.value


@dataclass(frozen=True, slots=True)
class _MailboxInput:
    message_type: str
    producer_id: str
    target_actor: str
    payload: bytes


@dataclass(frozen=True, slots=True)
class _StepHarness:
    step: _RoleStep
    service_call_count: Callable[[], int]
    secondary_call_count: Callable[[], int]


def _public_operation(name: str) -> Callable[..., Any]:
    public = import_module("nodetrust_orchestration")
    operation = getattr(public, name, None)
    assert callable(operation), f"ARC-010 requires public {name}"
    return cast(Callable[..., Any], operation)


def _researcher_factory() -> _ResearcherFactory:
    return cast(_ResearcherFactory, _public_operation("create_researcher_role_step"))


def _extractor_factory() -> _ExtractorFactory:
    return cast(_ExtractorFactory, _public_operation("create_extractor_role_step"))


def _signer_factory() -> _SignerFactory:
    return cast(_SignerFactory, _public_operation("create_claimset_signer_role_step"))


def _committer_factory() -> _CommitterFactory:
    return cast(_CommitterFactory, _public_operation("create_committer_role_step"))


def _research_task(index: int = 1) -> ResearchTask:
    return ResearchTask.model_validate(
        {
            "task_id": str(UUID(int=TASK_ID.int + index - 1)),
            "question": "Check the approved primary source for the current controller.",
            "entity_id": str(ENTITY_ID),
            "predicate_scope": ["HAS_CONTROLLER"],
            "as_of": "2026-09-08",
            "allowed_sources": ["synthetic"],
            "freshness_target_days": 7,
            "reason": "overdue",
            "budget": {
                "max_tokens_in": 100,
                "max_tokens_out": 100,
                "max_cost_usd": 0.10,
                "max_tool_calls": 2,
                "max_wall_seconds": 30,
            },
            "run_id": str(RUN_ID),
            "seed": 17,
        }
    )


def _evidence_pack(index: int = 1) -> EvidencePack:
    return EvidencePack.model_validate(
        {
            "task_id": str(UUID(int=TASK_ID.int + index - 1)),
            "adapter": "langgraph",
            "adapter_version": "1.0.0",
            "document_version_ids": [],
            "evidence_span_ids": [],
            "leads_followed": [],
            "leads_rejected": [],
            "coverage": {
                "sources_checked": ["synthetic"],
                "sources_failed": [],
                "open_questions": [],
                "budget_exhausted": False,
            },
            "budget_report": {
                "tokens_in": 10,
                "tokens_out": 5,
                "cost_usd": 0.01,
                "tool_calls": 1,
                "wall_seconds": 1.0,
                "redundant_fetches": 0,
                "recovered_from_failures": 0,
            },
            "trace_id": f"trace-{index}",
        }
    )


def _claimset_payload(index: int = 1) -> ClaimSetPayload:
    return ClaimSetPayload.model_validate(
        {
            "claimset_id": str(UUID(int=CLAIMSET_ID.int + index - 1)),
            "run_id": str(RUN_ID),
            "producer_id": "extractor",
            "producer_config_hash": "1" * 64,
            "as_of": date(2026, 9, 8).isoformat(),
            "claims": [],
            "evidence": [],
            "document_versions": [],
        }
    )


def _verified_claimset(*, signature_verified: bool = True) -> VerifiedClaimSet:
    payload = cast(_JsonObject, _claimset_payload().model_dump(mode="json"))
    return VerifiedClaimSet(
        payload=payload,
        signature_verified=signature_verified,
        payload_digest_verified=signature_verified,
        semantic_digest_verified=signature_verified,
    )


def _model_bytes(value: ResearchTask | EvidencePack | ClaimSetPayload) -> bytes:
    return value.model_dump_json(exclude_none=True).encode("utf-8")


def _reference_bytes(address: str = SIGNED_ADDRESS) -> bytes:
    return json.dumps(
        {"artifact_address": address},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _input_for(role: str, index: int = 1) -> _MailboxInput:
    if role == "researcher":
        return _MailboxInput(
            "ResearchTask", "planner", "researcher", _model_bytes(_research_task(index))
        )
    if role == "extractor":
        return _MailboxInput(
            "EvidencePack", "researcher", "extractor", _model_bytes(_evidence_pack(index))
        )
    if role == "claimset-signer":
        return _MailboxInput(
            "ClaimSetPayload",
            "extractor",
            "claimset-signer",
            _model_bytes(_claimset_payload(index)),
        )
    if role == "committer":
        address = f"sha256:{index:064x}"
        return _MailboxInput(
            "SignedClaimSetReference",
            "claimset-signer",
            "committer",
            _reference_bytes(address),
        )
    raise AssertionError(f"unknown test role: {role}")


def _publish_input(
    mailbox: _RoleMailbox,
    item: _MailboxInput,
    *,
    index: int = 1,
    message_type: str | None = None,
    producer_id: str | None = None,
    target_actor: str | None = None,
) -> ArtifactReference:
    return mailbox.publish(
        message_type=message_type or item.message_type,
        payload=item.payload,
        producer_id=producer_id or item.producer_id,
        target_actor=target_actor or item.target_actor,
        entity_id=str(ENTITY_ID),
        ordering_key=f"{index:06d}",
    )


def _step_harness(
    role: str,
    mailbox: _RoleMailbox,
    *,
    failure: Exception | None = None,
    invalid_output: bool = False,
    verifier_failure: Exception | None = None,
) -> _StepHarness:
    if role == "researcher":
        research_output = _evidence_pack()
        if invalid_output:
            research_output = EvidencePack.model_construct(task_id=TASK_ID)
        research = _Research(research_output, failure=failure)
        step = _researcher_factory()(mailbox, research, owner_id="researcher-worker-1")
        return _StepHarness(step, lambda: len(research.calls), lambda: 0)
    if role == "extractor":
        extraction_output = _claimset_payload()
        if invalid_output:
            extraction_output = ClaimSetPayload.model_construct(claimset_id=CLAIMSET_ID)
        extractor = _Extractor(extraction_output, failure=failure)
        step = _extractor_factory()(mailbox, extractor, owner_id="extractor-worker-1")
        return _StepHarness(step, lambda: len(extractor.calls), lambda: 0)
    if role == "claimset-signer":
        address = "not-a-content-address" if invalid_output else SIGNED_ADDRESS
        signer = _Signer(SignedClaimSetReference(address), failure=failure)
        clock = _FixedRecordedFrom(RECORDED_FROM)
        step = _signer_factory()(
            mailbox,
            signer,
            owner_id="claimset-signer-worker-1",
            recorded_from=clock,
        )
        return _StepHarness(step, lambda: len(signer.calls), lambda: clock.calls)
    if role == "committer":
        trace: list[str] = []
        verified = _verified_claimset(signature_verified=not invalid_output)
        verifier = _Verifier(verified, trace, failure=verifier_failure)
        committer = _Committer(trace, failure=failure)
        step = _committer_factory()(
            mailbox,
            verifier,
            committer,
            owner_id="committer-worker-1",
        )
        return _StepHarness(step, lambda: len(verifier.calls), lambda: len(committer.calls))
    raise AssertionError(f"unknown test role: {role}")


def _assert_step_surface(step: _RoleStep) -> None:
    public_operations = {
        name for name in dir(step) if not name.startswith("_") and callable(getattr(step, name))
    }
    assert public_operations == {"run_once"}


def _assert_processed(
    result: _RoleStepResult,
    *,
    actor: str,
    input_type: str,
    output_type: str | None,
) -> None:
    assert not isinstance(result, Mapping)
    assert result.actor == actor
    assert result.state == "processed"
    assert result.state != "completed"
    assert result.input_message_type == input_type
    assert result.output_message_type == output_type
    assert tuple(result.failure_codes) == ()
    assert tuple(result.next_options) == ()


def _assert_partial(result: _RoleStepResult, *, actor: str) -> None:
    assert not isinstance(result, Mapping)
    assert result.actor == actor
    assert result.state == "partial"
    assert result.state != "completed"
    assert tuple(result.failure_codes)
    assert tuple(result.next_options)
    assert FAILURE_MARKER not in repr(result)


def _assert_idle(result: _RoleStepResult, *, actor: str) -> None:
    assert result.actor == actor
    assert result.state == "idle"
    assert result.state != "completed"
    assert result.input_message_type is None
    assert result.output_message_type is None
    assert tuple(result.failure_codes) == ()


def _content_path(root: Path, content_digest: str) -> Path:
    algorithm, separator, address = content_digest.partition(":")
    assert (algorithm, separator) == ("sha256", ":")
    candidates = [path for path in root.rglob(address) if path.is_file()]
    assert len(candidates) == 1
    return candidates[0]


@pytest.mark.parametrize(
    ("factory_name", "parameter_names"),
    [
        ("create_researcher_role_step", ("mailbox", "research", "owner_id")),
        ("create_extractor_role_step", ("mailbox", "extractor", "owner_id")),
        (
            "create_claimset_signer_role_step",
            ("mailbox", "signer", "owner_id", "recorded_from"),
        ),
        (
            "create_committer_role_step",
            ("mailbox", "verifier", "committer", "owner_id", "on_rejection"),
        ),
    ],
)
def test_arc_010_role_step_factories_are_capability_minimal(
    factory_name: str,
    parameter_names: tuple[str, ...],
) -> None:
    factory = _public_operation(factory_name)

    parameters = inspect.signature(factory).parameters

    assert tuple(parameters) == parameter_names
    assert all(
        parameter.kind not in {inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD}
        for parameter in parameters.values()
    )
    assert not {
        "database",
        "db",
        "dsn",
        "postgres",
        "source",
        "source_port",
        "network",
    }.intersection(parameters)


def test_arc_010_researcher_processes_one_task_through_a_real_lease(
    tmp_path: Path,
) -> None:
    mailbox = _RecordingMailbox(tmp_path)
    first = _research_task(1)
    research = _Research(_evidence_pack(1))
    _publish_input(mailbox, _input_for("researcher", 1), index=1)
    _publish_input(mailbox, _input_for("researcher", 2), index=2)
    mailbox.trace.clear()
    mailbox.publications.clear()
    step = _researcher_factory()(mailbox, research, owner_id="researcher-worker-1")
    _assert_step_surface(step)

    result = step.run_once()

    _assert_processed(
        result,
        actor="researcher",
        input_type="ResearchTask",
        output_type="EvidencePack",
    )
    assert research.calls == [first]
    assert mailbox.trace == [
        "claim:researcher:leased",
        "read:ResearchTask",
        "publish:EvidencePack:extractor",
        "complete:ResearchTask",
    ]
    assert len(mailbox.list_ready(target_actor="researcher")) == 1
    assert len(mailbox.publications) == 1
    publication = mailbox.publications[0]
    assert publication.reference.message_type == "EvidencePack"
    assert publication.reference.producer_id == "researcher"
    assert publication.reference.target_actor == "extractor"
    assert publication.reference.entity_id == str(ENTITY_ID)
    assert publication.reference.ordering_key == "000001"
    assert EvidencePack.model_validate_json(publication.payload) == _evidence_pack(1)


def test_arc_010_extractor_processes_one_evidence_pack_through_a_real_lease(
    tmp_path: Path,
) -> None:
    mailbox = _RecordingMailbox(tmp_path)
    first = _evidence_pack(1)
    extractor = _Extractor(_claimset_payload(1))
    _publish_input(mailbox, _input_for("extractor", 1), index=1)
    _publish_input(mailbox, _input_for("extractor", 2), index=2)
    mailbox.trace.clear()
    mailbox.publications.clear()
    step = _extractor_factory()(mailbox, extractor, owner_id="extractor-worker-1")
    _assert_step_surface(step)

    result = step.run_once()

    _assert_processed(
        result,
        actor="extractor",
        input_type="EvidencePack",
        output_type="ClaimSetPayload",
    )
    assert extractor.calls == [first]
    assert mailbox.trace == [
        "claim:extractor:leased",
        "read:EvidencePack",
        "publish:ClaimSetPayload:claimset-signer",
        "complete:EvidencePack",
    ]
    assert len(mailbox.list_ready(target_actor="extractor")) == 1
    assert len(mailbox.publications) == 1
    publication = mailbox.publications[0]
    assert publication.reference.message_type == "ClaimSetPayload"
    assert publication.reference.producer_id == "extractor"
    assert publication.reference.target_actor == "claimset-signer"
    assert publication.reference.entity_id == str(ENTITY_ID)
    assert publication.reference.ordering_key == "000001"
    assert ClaimSetPayload.model_validate_json(publication.payload) == _claimset_payload(1)


def test_arc_010_signer_processes_one_payload_and_publishes_only_a_reference(
    tmp_path: Path,
) -> None:
    mailbox = _RecordingMailbox(tmp_path)
    signer = _Signer(SignedClaimSetReference(SIGNED_ADDRESS))
    clock = _FixedRecordedFrom(RECORDED_FROM)
    _publish_input(mailbox, _input_for("claimset-signer", 1), index=1)
    _publish_input(mailbox, _input_for("claimset-signer", 2), index=2)
    mailbox.trace.clear()
    mailbox.publications.clear()
    step = _signer_factory()(
        mailbox,
        signer,
        owner_id="claimset-signer-worker-1",
        recorded_from=clock,
    )
    _assert_step_surface(step)

    result = step.run_once()

    _assert_processed(
        result,
        actor="claimset-signer",
        input_type="ClaimSetPayload",
        output_type="SignedClaimSetReference",
    )
    assert len(signer.calls) == 1
    payload, recorded_from = signer.calls[0]
    assert payload == json.loads(_input_for("claimset-signer", 1).payload)
    assert recorded_from == RECORDED_FROM
    assert clock.calls == 1
    assert mailbox.trace == [
        "claim:claimset-signer:leased",
        "read:ClaimSetPayload",
        "publish:SignedClaimSetReference:committer",
        "complete:ClaimSetPayload",
    ]
    assert len(mailbox.list_ready(target_actor="claimset-signer")) == 1
    assert len(mailbox.publications) == 1
    publication = mailbox.publications[0]
    assert publication.reference.message_type == "SignedClaimSetReference"
    assert publication.reference.producer_id == "claimset-signer"
    assert publication.reference.target_actor == "committer"
    assert publication.reference.entity_id == str(ENTITY_ID)
    assert publication.reference.ordering_key == "000001"
    assert publication.payload == _reference_bytes()
    assert set(json.loads(publication.payload)) == {"artifact_address"}


def test_arc_010_committer_verifies_before_any_payload_access_and_processes_one(
    tmp_path: Path,
) -> None:
    mailbox = _RecordingMailbox(tmp_path)
    security_trace: list[str] = []
    verifier = _Verifier(_verified_claimset(), security_trace)
    committer = _Committer(security_trace)
    _publish_input(mailbox, _input_for("committer", 1), index=1)
    _publish_input(mailbox, _input_for("committer", 2), index=2)
    mailbox.trace.clear()
    mailbox.publications.clear()
    step = _committer_factory()(
        mailbox,
        verifier,
        committer,
        owner_id="committer-worker-1",
    )
    _assert_step_surface(step)

    result = step.run_once()

    _assert_processed(
        result,
        actor="committer",
        input_type="SignedClaimSetReference",
        output_type=None,
    )
    assert verifier.calls == [f"sha256:{1:064x}"]
    assert len(committer.calls) == 1
    assert security_trace == ["verify:signature", "commit:payload-access"]
    assert mailbox.trace == [
        "claim:committer:leased",
        "read:SignedClaimSetReference",
        "complete:SignedClaimSetReference",
    ]
    assert len(mailbox.list_ready(target_actor="committer")) == 1
    assert mailbox.publications == []


def test_arc_010_step_is_idle_when_only_another_actor_has_work(tmp_path: Path) -> None:
    mailbox = _RecordingMailbox(tmp_path)
    research = _Research(_evidence_pack())
    item = _input_for("researcher")
    _publish_input(mailbox, item, target_actor="extractor")
    mailbox.trace.clear()
    mailbox.publications.clear()
    step = _researcher_factory()(mailbox, research, owner_id="researcher-worker-1")

    result = step.run_once()

    _assert_idle(result, actor="researcher")
    assert research.calls == []
    assert mailbox.trace == ["claim:researcher:idle"]
    assert len(mailbox.list_ready(target_actor="extractor")) == 1
    assert mailbox.publications == []


@pytest.mark.parametrize(
    "role",
    ["researcher", "extractor", "claimset-signer", "committer"],
)
@pytest.mark.parametrize("metadata_violation", ["message_type", "producer_id"])
def test_arc_010_noncanonical_handoff_is_released_without_role_execution(
    tmp_path: Path,
    role: str,
    metadata_violation: str,
) -> None:
    mailbox = _RecordingMailbox(tmp_path)
    item = _input_for(role)
    message_type = "RunEnvelope" if metadata_violation == "message_type" else None
    producer_id = "untrusted-role" if metadata_violation == "producer_id" else None
    _publish_input(
        mailbox,
        item,
        message_type=message_type,
        producer_id=producer_id,
    )
    mailbox.trace.clear()
    mailbox.publications.clear()
    harness = _step_harness(role, mailbox)

    result = harness.step.run_once()

    _assert_partial(result, actor=role)
    assert harness.service_call_count() == 0
    assert harness.secondary_call_count() == 0
    assert any(event.startswith("release:") for event in mailbox.trace)
    assert len(mailbox.list_ready(target_actor=item.target_actor)) == 1
    assert mailbox.publications == []


@pytest.mark.parametrize(
    "role",
    ["researcher", "extractor", "claimset-signer", "committer"],
)
def test_arc_010_malformed_leased_input_is_released_with_actionable_outcome(
    tmp_path: Path,
    role: str,
) -> None:
    mailbox = _RecordingMailbox(tmp_path)
    item = _input_for(role)
    malformed = _MailboxInput(
        item.message_type,
        item.producer_id,
        item.target_actor,
        json.dumps({"secret_marker": FAILURE_MARKER}).encode("utf-8"),
    )
    _publish_input(mailbox, malformed)
    mailbox.trace.clear()
    mailbox.publications.clear()
    harness = _step_harness(role, mailbox)

    result = harness.step.run_once()

    _assert_partial(result, actor=role)
    assert harness.service_call_count() == 0
    assert harness.secondary_call_count() == 0
    assert f"read:{item.message_type}" in mailbox.trace
    assert f"release:{item.message_type}" in mailbox.trace
    assert len(mailbox.list_ready(target_actor=item.target_actor)) == 1
    assert mailbox.publications == []


@pytest.mark.parametrize(
    "role",
    ["researcher", "extractor", "claimset-signer", "committer"],
)
def test_arc_010_digest_invalid_content_is_never_given_to_a_role_port(
    tmp_path: Path,
    role: str,
) -> None:
    mailbox = _RecordingMailbox(tmp_path)
    item = _input_for(role)
    reference = _publish_input(mailbox, item)
    content_path = _content_path(tmp_path, reference.content_digest)
    content_path.write_bytes(b"x" * len(item.payload))
    mailbox.trace.clear()
    mailbox.publications.clear()
    harness = _step_harness(role, mailbox)

    result = harness.step.run_once()

    _assert_partial(result, actor=role)
    assert harness.service_call_count() == 0
    assert harness.secondary_call_count() == 0
    assert f"read:{item.message_type}" in mailbox.trace
    assert f"release:{item.message_type}" in mailbox.trace
    assert mailbox.publications == []


@pytest.mark.parametrize(
    "role",
    ["researcher", "extractor", "claimset-signer", "committer"],
)
def test_arc_010_invalid_role_output_is_released_before_downstream_use(
    tmp_path: Path,
    role: str,
) -> None:
    mailbox = _RecordingMailbox(tmp_path)
    item = _input_for(role)
    _publish_input(mailbox, item)
    mailbox.trace.clear()
    mailbox.publications.clear()
    harness = _step_harness(role, mailbox, invalid_output=True)

    result = harness.step.run_once()

    _assert_partial(result, actor=role)
    assert harness.service_call_count() == 1
    if role == "committer":
        assert harness.secondary_call_count() == 0
    assert f"release:{item.message_type}" in mailbox.trace
    assert len(mailbox.list_ready(target_actor=item.target_actor)) == 1
    assert mailbox.publications == []


@pytest.mark.parametrize(
    "role",
    ["researcher", "extractor", "claimset-signer", "committer"],
)
def test_arc_010_role_port_failure_releases_the_lease_for_bounded_retry(
    tmp_path: Path,
    role: str,
) -> None:
    mailbox = _RecordingMailbox(tmp_path)
    item = _input_for(role)
    _publish_input(mailbox, item)
    mailbox.trace.clear()
    mailbox.publications.clear()
    failure = RuntimeError(FAILURE_MARKER)
    harness = _step_harness(role, mailbox, failure=failure)

    result = harness.step.run_once()

    _assert_partial(result, actor=role)
    assert harness.service_call_count() == 1
    if role == "committer":
        assert harness.secondary_call_count() == 1
    assert f"release:{item.message_type}" in mailbox.trace
    assert len(mailbox.list_ready(target_actor=item.target_actor)) == 1
    assert mailbox.publications == []


@pytest.mark.parametrize(
    ("role", "output_type"),
    [
        ("researcher", "EvidencePack"),
        ("extractor", "ClaimSetPayload"),
        ("claimset-signer", "SignedClaimSetReference"),
    ],
)
def test_arc_010_downstream_publication_failure_releases_the_input_lease(
    tmp_path: Path,
    role: str,
    output_type: str,
) -> None:
    mailbox = _RecordingMailbox(tmp_path)
    item = _input_for(role)
    _publish_input(mailbox, item)
    mailbox.trace.clear()
    mailbox.publications.clear()
    mailbox.fail_publication_type = output_type
    harness = _step_harness(role, mailbox)

    result = harness.step.run_once()

    _assert_partial(result, actor=role)
    assert harness.service_call_count() == 1
    assert any(event.startswith(f"publish-failed:{output_type}:") for event in mailbox.trace)
    assert f"release:{item.message_type}" in mailbox.trace
    assert len(mailbox.list_ready(target_actor=item.target_actor)) == 1
    assert mailbox.publications == []


def test_arc_010_signature_rejection_prevents_committer_payload_access(
    tmp_path: Path,
) -> None:
    mailbox = _RecordingMailbox(tmp_path)
    item = _input_for("committer")
    _publish_input(mailbox, item)
    mailbox.trace.clear()
    mailbox.publications.clear()
    harness = _step_harness(
        "committer",
        mailbox,
        verifier_failure=ValueError(FAILURE_MARKER),
    )

    result = harness.step.run_once()

    _assert_partial(result, actor="committer")
    assert harness.service_call_count() == 1
    assert harness.secondary_call_count() == 0
    assert f"release:{item.message_type}" in mailbox.trace
    assert len(mailbox.list_ready(target_actor="committer")) == 1
    assert mailbox.publications == []


@pytest.mark.parametrize("receipt_fails", [False, True])
def test_invalid_claim_rejection_is_durable_before_consuming_mailbox(
    tmp_path: Path, receipt_fails: bool
) -> None:
    from nodetrust_orchestration import create_committer_role_step
    from nodetrust_orchestration.signing import VerificationError

    mailbox = _RecordingMailbox(tmp_path)
    _publish_input(mailbox, _input_for("committer"))
    rejections: list[tuple[str, str]] = []

    class Verifier:
        def verify(self, artifact_address: str) -> VerifiedClaimSet:
            raise VerificationError("payload-schema-invalid")

    class Committer:
        def commit(self, claimset: VerifiedClaimSet) -> None:
            pytest.fail("Rejected payload must never reach adjudication or the database")

    def rejected(address: str, code: str) -> None:
        if receipt_fails:
            raise OSError("Storage unavailable")
        rejections.append((address, code))

    step = create_committer_role_step(
        mailbox, Verifier(), Committer(), owner_id="committer", on_rejection=rejected
    )
    result = step.run_once()
    if receipt_fails:
        assert result.failure_codes
        assert len(mailbox.list_ready(target_actor="committer")) == 1
        assert not rejections
    else:
        assert not result.failure_codes
        assert rejections == [
            (
                json.loads(_input_for("committer").payload)["artifact_address"],
                "payload-schema-invalid",
            )
        ]
        assert not mailbox.list_ready(target_actor="committer")
        assert step.run_once().state == "idle"


def test_immutable_capture_conflict_is_reported_before_consuming_the_verified_batch(
    tmp_path: Path,
) -> None:
    from nodetrust_orchestration import create_committer_role_step

    mailbox = _RecordingMailbox(tmp_path)
    _publish_input(mailbox, _input_for("committer"))
    trace: list[str] = []
    rejections: list[tuple[str, str]] = []
    step = create_committer_role_step(
        mailbox,
        _Verifier(_verified_claimset(), trace),
        _Committer(trace, failure=ValueError("document version identity is immutable")),
        owner_id="committer",
        on_rejection=lambda address, code: rejections.append((address, code)),
    )
    step.run_once()
    assert trace == ["verify:signature", "commit:payload-access"]
    assert rejections == [
        (
            json.loads(_input_for("committer").payload)["artifact_address"],
            "document-version-conflict",
        )
    ]
    assert not mailbox.list_ready(target_actor="committer")


@pytest.mark.parametrize("kind", ["quota", "unauthenticated"])
def test_judge_access_failure_is_rejected_once_without_retry(tmp_path: Path, kind: str) -> None:
    """Regression: Claude's session limit made the same signed batch fail three times."""
    from nodetrust_orchestration import create_committer_role_step

    class JudgeAccessFailure(RuntimeError):
        def __init__(self) -> None:
            self.kind = kind
            super().__init__("secret-free model failure")

    mailbox = _RecordingMailbox(tmp_path)
    _publish_input(mailbox, _input_for("committer"))
    trace: list[str] = []
    rejected: list[tuple[str, str]] = []
    step = create_committer_role_step(
        mailbox,
        _Verifier(_verified_claimset(), trace),
        _Committer(trace, failure=JudgeAccessFailure()),
        owner_id="committer",
        on_rejection=lambda address, code: rejected.append((address, code)),
    )
    assert not step.run_once().failure_codes
    assert rejected == [(json.loads(_input_for("committer").payload)["artifact_address"], f"judge-{kind}")]
    assert trace.count("commit:payload-access") == 1
    assert step.run_once().state == "idle"
