"""One-artifact role executors for the ARC-010 mailbox handoffs."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Protocol, cast

from nodetrust_contracts import ClaimSetPayload, EvidencePack, ResearchTask

from .artifact_mailbox import ArtifactLease, ArtifactReference
from .signing import SignedClaimSetReference, VerificationError, VerifiedClaimSet

type JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
type JsonObject = dict[str, JsonValue]

_CONTENT_ADDRESS = re.compile(r"^sha256:[0-9a-f]{64}$")


class _RoleMailbox(Protocol):
    """The only mailbox capabilities a bounded role step receives."""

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


class RoleStep(Protocol):
    """One bounded attempt to service a fixed actor queue."""

    def run_once(self) -> RoleStepResult: ...


@dataclass(frozen=True, slots=True)
class RoleStepResult:
    """Payload-safe outcome with an explicit bounded recovery option."""

    actor: str
    state: str
    input_message_type: str | None
    output_message_type: str | None
    failure_codes: tuple[str, ...]
    next_options: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Publication:
    message_type: str
    payload: bytes
    producer_id: str
    target_actor: str


class _StepFailure(Exception):
    def __init__(self, code: str, next_option: str) -> None:
        self.code = code
        self.next_option = next_option
        super().__init__(code)


class _BoundedRoleStep:
    """Delegate one leased artifact without broadening any role capability."""

    __slots__ = (
        "_actor",
        "_expected_message_type",
        "_expected_producer_id",
        "_mailbox",
        "_owner_id",
        "_processor",
    )

    def __init__(
        self,
        *,
        mailbox: _RoleMailbox,
        actor: str,
        expected_message_type: str,
        expected_producer_id: str,
        owner_id: str,
        processor: Callable[[bytes], _Publication | None],
    ) -> None:
        self._mailbox = mailbox
        self._actor = actor
        self._expected_message_type = expected_message_type
        self._expected_producer_id = expected_producer_id
        self._owner_id = owner_id
        self._processor = processor

    def run_once(self) -> RoleStepResult:
        try:
            lease = self._mailbox.claim_next(
                target_actor=self._actor,
                owner_id=self._owner_id,
            )
        except Exception:
            return self._partial(
                input_message_type=None,
                code="mailbox-claim-failed",
                next_option="retry the bounded mailbox claim",
            )
        if lease is None:
            return RoleStepResult(
                actor=self._actor,
                state="idle",
                input_message_type=None,
                output_message_type=None,
                failure_codes=(),
                next_options=(),
            )

        try:
            self._validate_handoff(lease)
            payload = self._read_payload(lease)
            publication = self._processor(payload)
            output_message_type = self._publish(lease, publication)
            self._complete(lease)
        except _StepFailure as failure:
            return self._release_partial(lease, failure)
        except Exception:
            generic_failure = _StepFailure(
                "role-step-failed",
                "retry the bounded role step from its retained input",
            )
            return self._release_partial(lease, generic_failure)

        return RoleStepResult(
            actor=self._actor,
            state="processed",
            input_message_type=self._expected_message_type,
            output_message_type=output_message_type,
            failure_codes=(),
            next_options=(),
        )

    def _validate_handoff(self, lease: ArtifactLease) -> None:
        if (
            lease.target_actor != self._actor
            or lease.message_type != self._expected_message_type
            or lease.producer_id != self._expected_producer_id
        ):
            raise _StepFailure(
                "noncanonical-role-handoff",
                "republish the canonical message from its sole producer",
            )

    def _read_payload(self, lease: ArtifactLease) -> bytes:
        try:
            return self._mailbox.read_payload(lease, owner_id=self._owner_id)
        except Exception as error:
            raise _StepFailure(
                "leased-input-unreadable",
                "repair or republish the digest-valid leased input",
            ) from error

    def _publish(
        self,
        lease: ArtifactLease,
        publication: _Publication | None,
    ) -> str | None:
        if publication is None:
            return None
        try:
            self._mailbox.publish(
                message_type=publication.message_type,
                payload=publication.payload,
                producer_id=publication.producer_id,
                target_actor=publication.target_actor,
                entity_id=lease.entity_id,
                ordering_key=lease.ordering_key,
            )
        except Exception as error:
            raise _StepFailure(
                "downstream-publication-failed",
                "retry publication from the retained canonical input",
            ) from error
        return publication.message_type

    def _complete(self, lease: ArtifactLease) -> None:
        try:
            self._mailbox.complete(lease, owner_id=self._owner_id)
        except Exception as error:
            raise _StepFailure(
                "lease-completion-failed",
                "recover the lease and retry its idempotent completion",
            ) from error

    def _release_partial(
        self,
        lease: ArtifactLease,
        failure: _StepFailure,
    ) -> RoleStepResult:
        failure_codes = [failure.code]
        next_options = [failure.next_option]
        try:
            self._mailbox.release(lease, owner_id=self._owner_id)
        except Exception:
            failure_codes.append("lease-release-failed")
            next_options.append("recover the retained mailbox lease before retrying")
        return RoleStepResult(
            actor=self._actor,
            state="partial",
            input_message_type=lease.message_type,
            output_message_type=None,
            failure_codes=tuple(failure_codes),
            next_options=tuple(next_options),
        )

    def _partial(
        self,
        *,
        input_message_type: str | None,
        code: str,
        next_option: str,
    ) -> RoleStepResult:
        return RoleStepResult(
            actor=self._actor,
            state="partial",
            input_message_type=input_message_type,
            output_message_type=None,
            failure_codes=(code,),
            next_options=(next_option,),
        )


def create_researcher_role_step(
    mailbox: _RoleMailbox,
    research: _ResearchPort,
    *,
    owner_id: str,
) -> RoleStep:
    """Create the database-free ResearchTask-to-EvidencePack actor step."""

    def process(payload: bytes) -> _Publication:
        task = _research_task(payload)
        try:
            output = research.research(task)
        except Exception as error:
            raise _StepFailure(
                "research-failed",
                "retry research within the accepted task bounds",
            ) from error
        evidence = _evidence_pack_output(output)
        if evidence.task_id != task.task_id:
            raise _StepFailure(
                "research-output-task-mismatch",
                "regenerate evidence for the leased research task",
            )
        return _Publication(
            message_type="EvidencePack",
            payload=evidence.model_dump_json(exclude_none=True).encode("utf-8"),
            producer_id="researcher",
            target_actor="extractor",
        )

    return _BoundedRoleStep(
        mailbox=mailbox,
        actor="researcher",
        expected_message_type="ResearchTask",
        expected_producer_id="planner",
        owner_id=owner_id,
        processor=process,
    )


def create_extractor_role_step(
    mailbox: _RoleMailbox,
    extractor: _ExtractionPort,
    *,
    owner_id: str,
) -> RoleStep:
    """Create the database-free EvidencePack-to-ClaimSetPayload actor step."""

    def process(payload: bytes) -> _Publication:
        evidence = _evidence_pack(payload)
        try:
            output = extractor.extract(evidence)
        except Exception as error:
            raise _StepFailure(
                "extraction-failed",
                "retry extraction from the retained evidence pack",
            ) from error
        claimset = _claimset_payload_output(output)
        if claimset.producer_id != "extractor":
            raise _StepFailure(
                "claimset-producer-invalid",
                "regenerate the payload with the canonical extractor identity",
            )
        return _Publication(
            message_type="ClaimSetPayload",
            payload=claimset.model_dump_json(exclude_unset=True).encode("utf-8"),
            producer_id="extractor",
            target_actor="claimset-signer",
        )

    return _BoundedRoleStep(
        mailbox=mailbox,
        actor="extractor",
        expected_message_type="EvidencePack",
        expected_producer_id="researcher",
        owner_id=owner_id,
        processor=process,
    )


def create_claimset_signer_role_step(
    mailbox: _RoleMailbox,
    signer: _SignerPort,
    *,
    owner_id: str,
    recorded_from: Callable[[], str],
) -> RoleStep:
    """Create the no-network, no-database mechanical signing step."""

    def process(payload: bytes) -> _Publication:
        claimset = _claimset_payload(payload)
        signing_payload = cast(
            Mapping[str, object], claimset.model_dump(mode="json", exclude_unset=True)
        )
        try:
            reference = signer.sign(
                signing_payload,
                recorded_from=recorded_from(),
            )
        except Exception as error:
            raise _StepFailure(
                "claimset-signing-failed",
                "retry signing the retained validated payload",
            ) from error
        address = _content_address(reference.artifact_address, scope="signer-output")
        reference_payload = json.dumps(
            {"artifact_address": address},
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return _Publication(
            message_type="SignedClaimSetReference",
            payload=reference_payload,
            producer_id="claimset-signer",
            target_actor="committer",
        )

    return _BoundedRoleStep(
        mailbox=mailbox,
        actor="claimset-signer",
        expected_message_type="ClaimSetPayload",
        expected_producer_id="extractor",
        owner_id=owner_id,
        processor=process,
    )


_MAX_COMMIT_ATTEMPTS = 3


def create_committer_role_step(
    mailbox: _RoleMailbox,
    verifier: _VerifierPort,
    committer: _CommitPort,
    *,
    owner_id: str,
    on_rejection: Callable[[str, str], None] | None = None,
) -> RoleStep:
    """Create the Source-free signed-reference Committer step."""
    # A commit that keeps failing must not block every later preparation behind it forever.
    failed_attempts: dict[str, int] = {}

    def process(payload: bytes) -> None:
        reference = _signed_claimset_reference(payload)
        try:
            verified = verifier.verify(reference.artifact_address)
        except VerificationError as error:
            # These failures occur only after authenticating the envelope and payload digest.
            if on_rejection is not None and error.code in {
                "payload-schema-invalid",
                "payload-validation-failed",
            }:
                on_rejection(reference.artifact_address, error.code)
                return None
            raise _StepFailure(
                "claimset-verification-failed", "inspect the rejected artifact: " + error.code
            ) from error
        except Exception as error:
            raise _StepFailure(
                "claimset-verification-failed",
                "quarantine the rejected artifact and retry from its signer",
            ) from error
        safe_claimset = _verified_claimset_output(verified)
        try:
            committer.commit(safe_claimset)
        except Exception as error:
            if (
                on_rejection is not None
                and isinstance(error, ValueError)
                and str(error) == "document version identity is immutable"
            ):
                on_rejection(reference.artifact_address, "document-version-conflict")
                return None
            # The step result carries only a code; the operator needs the underlying reason.
            print(
                json.dumps(
                    {
                        "committer_error": type(error).__name__,
                        "reason": str(error)[:300],
                        "artifact": reference.artifact_address,
                    }
                ),
                file=sys.stderr,
                flush=True,
            )
            # A rejected login or exhausted subscription cannot improve on an immediate
            # retry. Record a terminal receipt so the analyst sees the actionable reason.
            kind = getattr(error, "kind", None)
            if on_rejection is not None and kind in {"quota", "unauthenticated"}:
                on_rejection(reference.artifact_address, f"judge-{kind}")
                return None
            attempts = failed_attempts.get(reference.artifact_address, 0) + 1
            failed_attempts[reference.artifact_address] = attempts
            if on_rejection is not None and attempts >= _MAX_COMMIT_ATTEMPTS:
                on_rejection(reference.artifact_address, "commit-retries-exhausted")
                return None
            raise _StepFailure(
                "claimset-commit-failed",
                "retry the verified idempotent commit within its transaction",
            ) from error
        return None

    return _BoundedRoleStep(
        mailbox=mailbox,
        actor="committer",
        expected_message_type="SignedClaimSetReference",
        expected_producer_id="claimset-signer",
        owner_id=owner_id,
        processor=process,
    )


def _research_task(payload: bytes) -> ResearchTask:
    try:
        return ResearchTask.model_validate_json(payload)
    except Exception as error:
        raise _StepFailure(
            "research-task-invalid",
            "repair and republish the canonical ResearchTask",
        ) from error


def _evidence_pack(payload: bytes) -> EvidencePack:
    try:
        return EvidencePack.model_validate_json(payload)
    except Exception as error:
        raise _StepFailure(
            "evidence-pack-invalid",
            "repair and republish the canonical EvidencePack",
        ) from error


def _claimset_payload(payload: bytes) -> ClaimSetPayload:
    try:
        return ClaimSetPayload.model_validate_json(payload)
    except Exception as error:
        raise _StepFailure(
            "claimset-payload-invalid",
            "repair and republish the canonical ClaimSetPayload",
        ) from error


def _evidence_pack_output(output: EvidencePack) -> EvidencePack:
    try:
        return EvidencePack.model_validate(output.model_dump(mode="json"))
    except Exception as error:
        raise _StepFailure(
            "evidence-pack-output-invalid",
            "repair the research adapter output before publication",
        ) from error


def _claimset_payload_output(output: ClaimSetPayload) -> ClaimSetPayload:
    try:
        return ClaimSetPayload.model_validate(output.model_dump(mode="json", exclude_unset=True))
    except Exception as error:
        raise _StepFailure(
            "claimset-payload-output-invalid",
            "repair the extractor output before publication",
        ) from error


def _signed_claimset_reference(payload: bytes) -> SignedClaimSetReference:
    try:
        parsed: object = json.loads(payload, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, UnicodeError, _StepFailure) as error:
        raise _StepFailure(
            "signed-claimset-reference-invalid",
            "repair and republish the canonical signed ClaimSet reference",
        ) from error
    if not isinstance(parsed, dict) or set(parsed) != {"artifact_address"}:
        raise _StepFailure(
            "signed-claimset-reference-invalid",
            "repair and republish the canonical signed ClaimSet reference",
        )
    address = _content_address(parsed.get("artifact_address"), scope="reference-input")
    return SignedClaimSetReference(address)


def _verified_claimset_output(output: VerifiedClaimSet) -> VerifiedClaimSet:
    if not isinstance(output, VerifiedClaimSet) or not (
        output.signature_verified
        and output.payload_digest_verified
        and output.semantic_digest_verified
    ):
        raise _StepFailure(
            "verified-claimset-invalid",
            "reject the artifact and retry ordered ClaimSet verification",
        )
    try:
        ClaimSetPayload.model_validate(output.payload)
        validated_payload = deepcopy(output.payload)
    except Exception as error:
        raise _StepFailure(
            "verified-claimset-payload-invalid",
            "reject the artifact and repair its signed ClaimSet payload",
        ) from error
    return VerifiedClaimSet(
        payload=validated_payload,
        signature_verified=True,
        payload_digest_verified=True,
        semantic_digest_verified=True,
    )


def _content_address(value: object, *, scope: str) -> str:
    if not isinstance(value, str) or _CONTENT_ADDRESS.fullmatch(value) is None:
        raise _StepFailure(
            f"{scope}-address-invalid",
            "repair the signed artifact content address before retrying",
        )
    return value


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _StepFailure(
                "signed-reference-duplicate-field",
                "repair the closed signed ClaimSet reference",
            )
        result[key] = value
    return result
