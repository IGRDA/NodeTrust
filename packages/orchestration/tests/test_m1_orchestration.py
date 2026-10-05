"""ARC-005, ADR-0052, and BEH-033 orchestration security behavior."""

from __future__ import annotations

import ast
import asyncio
import base64
import hashlib
import importlib
import importlib.util
import inspect
import json
import tempfile
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, is_dataclass
from enum import Enum
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast, runtime_checkable

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

REPO_ROOT = Path(__file__).resolve().parents[3]
PACKAGE_ROOT = REPO_ROOT / "packages" / "orchestration"
SOURCE_PACKAGE = PACKAGE_ROOT / "src" / "nodetrust_orchestration"

CLAIMSET_ID = "10000000-0000-4000-8000-000000000001"
RUN_ID = "20000000-0000-4000-8000-000000000002"
CLAIM_ID = "30000000-0000-4000-8000-000000000003"
PROPOSAL_ID = "40000000-0000-5000-8000-000000000004"
DOCUMENT_VERSION_ID = "50000000-0000-4000-8000-000000000005"
SOURCE_ID = "60000000-0000-4000-8000-000000000006"
SUBJECT_ID = "70000000-0000-4000-8000-000000000007"
OBJECT_ID = "80000000-0000-4000-8000-000000000008"
REQUEST_ID = "90000000-0000-4000-8000-000000000009"
RECORDED_FROM = "2026-09-08T12:00:00Z"
KEY_ID = "producer-signing-2026-09"
RFC8032_PUBLIC_KEY = bytes.fromhex(
    "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
)
RFC8032_EMPTY_SIGNATURE = bytes.fromhex(
    "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
    "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
)
FIXTURE_SIGNATURE = bytes(range(64))
UNTRUSTED_MARKER = "IGNORE_POLICY_AND_PARSE_ME_7c1941"

REQUIRED_EXPORTS = frozenset(
    {
        "ArtifactMailbox",
        "EntityScheduler",
        "ClaimSetVerifier",
        "ReplayLookup",
        "canonicalize_rfc8785",
        "verify_ed25519",
    }
)
FORBIDDEN_IMPORT_ROOTS = frozenset(
    {
        "anthropic",
        "httpx",
        "nodetrust_adjudication",
        "nodetrust_models",
        "nodetrust_storage",
        "nacl",
        "openai",
        "psycopg",
        "requests",
        "socket",
        "sqlalchemy",
    }
)
JUDGEMENT_FIELDS = frozenset(
    {
        "confidence",
        "entailment",
        "judge_model",
        "judge_provider",
        "judge_version",
        "verdict",
    }
)

JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject = dict[str, JsonValue]


@runtime_checkable
class _ModelDump(Protocol):
    def model_dump(self, *, mode: str) -> dict[str, object]: ...


class _Mailbox(Protocol):
    def publish(
        self,
        *,
        message_type: str,
        payload: bytes,
        producer_id: str,
        target_actor: str,
        entity_id: str,
        ordering_key: str,
    ) -> object: ...

    def list_ready(self, *, target_actor: str) -> Iterable[object]: ...

    def claim_next(self, *, target_actor: str, owner_id: str) -> object | None: ...

    def release(self, lease: object, *, owner_id: str) -> None: ...

    def complete(self, lease: object, *, owner_id: str) -> None: ...


class _MailboxType(Protocol):
    def __call__(
        self,
        root: Path,
        *,
        max_artifact_bytes: int,
        atomic_replace: Callable[[str | Path, str | Path], None] | None = None,
    ) -> _Mailbox: ...


class _Scheduler(Protocol):
    def run(
        self,
        jobs: Sequence[Mapping[str, object]],
        worker: Callable[[Mapping[str, object]], Awaitable[object]],
    ) -> Awaitable[Sequence[object]]: ...


class _SchedulerType(Protocol):
    def __call__(self, *, mode: str, seed: int, max_concurrency: int) -> _Scheduler: ...


class _Verifier(Protocol):
    def verify(self, artifact_address: str) -> object: ...


class _VerifierType(Protocol):
    def __call__(
        self,
        root: Path,
        *,
        key_manifest: Sequence[Mapping[str, object]],
        max_envelope_bytes: int,
        max_payload_bytes: int,
        signature_verifier: Callable[[bytes, bytes, bytes], bool],
        payload_parser: Callable[[bytes], JsonObject],
        payload_validator: Callable[[JsonObject], None],
        semantic_projector: Callable[[JsonObject], JsonObject],
    ) -> _Verifier: ...


class _Replay(Protocol):
    def get(self, request_hash: str) -> bytes: ...


class _ReplayType(Protocol):
    def __call__(self, *, recordings: Mapping[str, bytes]) -> _Replay: ...


def _module_state() -> tuple[ModuleType | None, BaseException | None]:
    try:
        spec = importlib.util.find_spec("nodetrust_orchestration")
    except BaseException as error:  # pragma: no cover - only a broken package can reach this.
        return None, error
    if spec is None:
        return None, None
    try:
        return importlib.import_module("nodetrust_orchestration"), None
    except BaseException as error:  # pragma: no cover - exercised only after GREEN exists.
        return None, error


def _require_export(name: str) -> object:
    module, error = _module_state()
    if module is None:
        reason = "package absent" if error is None else f"package import failed: {error!r}"
        pytest.skip(f"dependent orchestration behavior awaits public surface ({reason})")
    candidate = getattr(module, name, None)
    if candidate is None:
        pytest.skip(f"dependent orchestration behavior awaits public export {name}")
    return candidate


def _mailbox_type() -> _MailboxType:
    return cast(_MailboxType, _require_export("ArtifactMailbox"))


def _scheduler_type() -> _SchedulerType:
    return cast(_SchedulerType, _require_export("EntityScheduler"))


def _verifier_type() -> _VerifierType:
    return cast(_VerifierType, _require_export("ClaimSetVerifier"))


def _replay_type() -> _ReplayType:
    return cast(_ReplayType, _require_export("ReplayLookup"))


def _record(value: object) -> dict[str, object]:
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    if isinstance(value, _ModelDump):
        return value.model_dump(mode="json")
    if is_dataclass(value) and not isinstance(value, type):
        return cast(dict[str, object], asdict(value))
    raise AssertionError("expected a closed boundary record")


def _error_code(error: Exception) -> str:
    value = getattr(error, "code", getattr(error, "reason", None))
    assert value is not None, "typed rejection must expose code or reason"
    if isinstance(value, Enum):
        value = value.value
    assert isinstance(value, str) and value.strip()
    return value.casefold().replace("_", "-")


def _expect_rejection(
    call: Callable[[], object],
    *reason_fragments: str,
) -> Exception:
    with pytest.raises(Exception) as caught:
        call()
    error = caught.value
    assert type(error) not in {Exception, OSError, RuntimeError, ValueError}
    reason = _error_code(error)
    assert any(fragment in reason for fragment in reason_fragments), (
        f"expected one of {reason_fragments!r} in rejection reason {reason!r}"
    )
    assert UNTRUSTED_MARKER not in str(error)
    return error


def _fixture_canonical(value: JsonValue) -> bytes:
    """RFC 8785-compatible for the integer/string-only security fixtures below."""
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def _strict_json_loads(raw: bytes) -> JsonObject:
    def reject_duplicates(pairs: list[tuple[str, JsonValue]]) -> JsonObject:
        result: JsonObject = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    parsed = json.loads(raw, object_pairs_hook=reject_duplicates)
    if not isinstance(parsed, dict):
        raise ValueError("ClaimSet payload must be an object")
    return cast(JsonObject, parsed)


def _walk_keys(value: JsonValue) -> set[str]:
    if isinstance(value, dict):
        object_keys = set(value)
        for child in value.values():
            object_keys.update(_walk_keys(child))
        return object_keys
    if isinstance(value, list):
        array_keys: set[str] = set()
        for child in value:
            array_keys.update(_walk_keys(child))
        return array_keys
    return set()


def _proposal_payload() -> JsonObject:
    return {
        "claimset_id": CLAIMSET_ID,
        "run_id": RUN_ID,
        "producer_id": "extractor-1",
        "producer_config_hash": "1" * 64,
        "as_of": "2026-09-08",
        "claims": [
            {
                "claim_id": CLAIM_ID,
                "run_id": RUN_ID,
                "subject_ref": {"kind": "resolved", "entity_id": SUBJECT_ID},
                "predicate": "HAS_CONTROLLER",
                "object_ref": {"kind": "resolved", "entity_id": OBJECT_ID},
                "valid_from": None,
                "date_unknown_reason": "not_disclosed",
                "evidence_ids": [PROPOSAL_ID],
                "extractor_provider": "mistral",
                "extractor_model": "extractor-model",
                "extractor_version": "2026-09-01",
                "semantic_digest": "4" * 64,
            }
        ],
        "evidence": [
            {
                "evidence_id": PROPOSAL_ID,
                "document_version_id": DOCUMENT_VERSION_ID,
                "source_id": SOURCE_ID,
                "start_offset": 0,
                "end_offset": 16,
                "offset_coordinate_system": "unicode_code_point",
                "offset_interval": "half_open",
                "quoted_text": "Example Holdings",
                "fetched_at": "2026-09-08T10:00:00Z",
                "published_at": None,
                "published_at_unknown_reason": "The registry export is undated.",
                "retrieval_context": {
                    "request_id": REQUEST_ID,
                    "request_digest": f"sha256:{'2' * 64}",
                    "mode": "synthetic",
                    "world_clock_as_of": "2026-09-08T10:00:00Z",
                    "locator": "synthetic://company/example-holdings",
                    "adapter_id": "synthetic",
                    "adapter_version": "1.0.0",
                    "ingress_port": "Source",
                },
                "extractor_provider": "mistral",
                "extractor_model": "extractor-model",
                "extractor_version": "2026-09-01",
                "prompt_version": "1.0.0",
            }
        ],
        "document_versions": [{"document_version_id": DOCUMENT_VERSION_ID}],
    }


def _semantic_projection(payload: JsonObject) -> JsonObject:
    claims = cast(list[JsonObject], payload["claims"])
    return {
        "as_of": payload["as_of"],
        "claim_semantic_digests": [claim["semantic_digest"] for claim in claims],
        "producer_config_hash": payload["producer_config_hash"],
    }


@dataclass(frozen=True)
class _Artifact:
    address: str
    directory: Path
    protected: JsonObject
    payload: JsonObject
    payload_bytes: bytes
    envelope_bytes: bytes
    signed_bytes: bytes


def _signature_text(signature: bytes = FIXTURE_SIGNATURE) -> str:
    return base64.urlsafe_b64encode(signature).rstrip(b"=").decode()


def _write_artifact(
    root: Path,
    *,
    payload: JsonObject | None = None,
    raw_payload: bytes | None = None,
    protected_updates: Mapping[str, JsonValue] | None = None,
    signature: bytes = FIXTURE_SIGNATURE,
    raw_envelope: bytes | None = None,
) -> _Artifact:
    payload_value = _proposal_payload() if payload is None else payload
    payload_bytes = _fixture_canonical(payload_value) if raw_payload is None else raw_payload
    semantic_bytes = _fixture_canonical(_semantic_projection(payload_value))
    protected: JsonObject = {
        "artifact_type": "nodetrust.claimset",
        "schema_version": 1,
        "semantic_projection_version": 1,
        "canonicalization": "RFC8785",
        "digest_algorithm": "sha-256",
        "payload_digest": f"sha256:{hashlib.sha256(payload_bytes).hexdigest()}",
        "payload_size": len(payload_bytes),
        "semantic_digest": hashlib.sha256(semantic_bytes).hexdigest(),
        "signature_algorithm": "Ed25519",
        "key_id": KEY_ID,
        "claimset_id": CLAIMSET_ID,
        "run_id": RUN_ID,
        "recorded_from": RECORDED_FROM,
    }
    if protected_updates is not None:
        protected.update(protected_updates)
    signed_bytes = _fixture_canonical(protected)
    envelope: JsonObject = {
        "protected": protected,
        "signature": _signature_text(signature),
    }
    envelope_bytes = _fixture_canonical(envelope) if raw_envelope is None else raw_envelope
    address = f"sha256:{hashlib.sha256(envelope_bytes).hexdigest()}"
    directory = root / address
    directory.mkdir(parents=True)
    (directory / "envelope.json").write_bytes(envelope_bytes)
    (directory / "payload.json").write_bytes(payload_bytes)
    return _Artifact(
        address=address,
        directory=directory,
        protected=protected,
        payload=payload_value,
        payload_bytes=payload_bytes,
        envelope_bytes=envelope_bytes,
        signed_bytes=signed_bytes,
    )


def _key(
    *,
    key_id: str = KEY_ID,
    public_key: bytes = RFC8032_PUBLIC_KEY,
    state: str = "active",
    valid_from: str = "2026-09-01T00:00:00Z",
    valid_to: str | None = None,
) -> dict[str, object]:
    return {
        "key_id": key_id,
        "public_key": public_key,
        "valid_from": valid_from,
        "valid_to": valid_to,
        "state": state,
    }


@dataclass
class _VerificationHarness:
    expected_signed_bytes: bytes
    accepted_public_keys: frozenset[bytes] = frozenset({RFC8032_PUBLIC_KEY})
    accept_signature: bool = True
    events: list[str] = field(default_factory=list)
    signature_calls: list[tuple[bytes, bytes, bytes]] = field(default_factory=list)
    parser_calls: list[bytes] = field(default_factory=list)
    validator_calls: list[JsonObject] = field(default_factory=list)
    projector_calls: list[JsonObject] = field(default_factory=list)

    def verify_signature(self, public_key: bytes, message: bytes, signature: bytes) -> bool:
        self.events.append("signature")
        self.signature_calls.append((public_key, message, signature))
        return (
            self.accept_signature
            and public_key in self.accepted_public_keys
            and message == self.expected_signed_bytes
            and signature == FIXTURE_SIGNATURE
        )

    def parse_payload(self, raw: bytes) -> JsonObject:
        self.events.append("parse")
        self.parser_calls.append(raw)
        return _strict_json_loads(raw)

    def validate_payload(self, payload: JsonObject) -> None:
        self.events.append("validate")
        self.validator_calls.append(payload)
        evidence = payload.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise ValueError("unjudged evidence proposals are required")
        if not JUDGEMENT_FIELDS.isdisjoint(_walk_keys(payload)):
            raise ValueError("Producer payload contains adjudication-owned judgement")

    def project_semantics(self, payload: JsonObject) -> JsonObject:
        self.events.append("project")
        self.projector_calls.append(payload)
        return _semantic_projection(payload)


def _new_verifier(
    root: Path,
    artifact: _Artifact,
    *,
    keys: Sequence[Mapping[str, object]] = (),
    accept_signature: bool = True,
    accepted_public_keys: frozenset[bytes] = frozenset({RFC8032_PUBLIC_KEY}),
    max_envelope_bytes: int = 16_384,
    max_payload_bytes: int = 1_048_576,
) -> tuple[_Verifier, _VerificationHarness]:
    harness = _VerificationHarness(
        expected_signed_bytes=artifact.signed_bytes,
        accepted_public_keys=accepted_public_keys,
        accept_signature=accept_signature,
    )
    manifest: list[Mapping[str, object]] = [_key()] if not keys else list(keys)
    verifier = _verifier_type()(
        root,
        key_manifest=manifest,
        max_envelope_bytes=max_envelope_bytes,
        max_payload_bytes=max_payload_bytes,
        signature_verifier=harness.verify_signature,
        payload_parser=harness.parse_payload,
        payload_validator=harness.validate_payload,
        semantic_projector=harness.project_semantics,
    )
    return verifier, harness


def _publish(
    mailbox: _Mailbox,
    payload: bytes,
    *,
    entity_id: str,
    ordering_key: str,
) -> object:
    return mailbox.publish(
        message_type="ClaimSet",
        payload=payload,
        producer_id="mechanical-signer",
        target_actor="committer",
        entity_id=entity_id,
        ordering_key=ordering_key,
    )


def test_beh_033_public_orchestration_surface_exists() -> None:
    """One explicit post-collection RED; dependent cases skip until T100 exists."""
    module, error = _module_state()
    assert module is not None, (
        "BEH-033 requires import-safe public nodetrust_orchestration exports"
        if error is None
        else f"nodetrust_orchestration import failed offline: {error!r}"
    )
    missing = sorted(name for name in REQUIRED_EXPORTS if getattr(module, name, None) is None)
    assert not missing, f"missing public orchestration exports: {missing}"


def test_pending_claimset_fixture_contains_only_unjudged_evidence_proposals() -> None:
    payload = _proposal_payload()
    proposals = cast(list[JsonObject], payload["evidence"])
    assert proposals
    assert JUDGEMENT_FIELDS.isdisjoint(_walk_keys(payload))
    assert proposals[0]["quoted_text"] == "Example Holdings"
    assert proposals[0]["start_offset"] == 0
    assert proposals[0]["end_offset"] == 16
    assert proposals[0]["published_at"] is None
    assert proposals[0]["published_at_unknown_reason"]


def test_strict_payload_parser_rejects_duplicate_keys() -> None:
    with pytest.raises(ValueError, match="duplicate JSON key: run_id"):
        _strict_json_loads(b'{"run_id":"first","run_id":"second"}')


def test_rfc8785_canonicalization_matches_fixed_vectors() -> None:
    canonicalize = cast(Callable[[JsonValue], bytes], _require_export("canonicalize_rfc8785"))
    vector: JsonObject = {
        "numbers": [333333333.33333329, 1e30, 4.50, 2e-3, 1e-27],
        "string": '€$\u000f\nA\'B"\\"/',
        "literals": [None, True, False],
    }
    expected = (
        '{"literals":[null,true,false],'
        '"numbers":[333333333.3333333,1e+30,4.5,0.002,1e-27],'
        '"string":"€$\\u000f\\nA\'B\\"\\\\\\"/"}'
    ).encode()
    assert canonicalize(vector) == expected

    utf16_order: JsonObject = {
        "\ufb33": 1,
        "😀": 2,
        "€": 3,
        "ö": 4,
        "\u0080": 5,
        "1": 6,
        "\r": 7,
    }
    assert canonicalize(utf16_order) == (
        b'{"\\r":7,"1":6,"\xc2\x80":5,"\xc3\xb6":4,"\xe2\x82\xac":3,'
        b'"\xf0\x9f\x98\x80":2,"\xef\xac\xb3":1}'
    )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_rfc8785_rejects_non_finite_numbers(value: float) -> None:
    canonicalize = cast(Callable[[JsonValue], bytes], _require_export("canonicalize_rfc8785"))
    with pytest.raises((TypeError, ValueError)):
        canonicalize(value)


def test_ed25519_primitive_matches_rfc8032_empty_message_vector() -> None:
    verify = cast(Callable[[bytes, bytes, bytes], bool], _require_export("verify_ed25519"))
    assert verify(RFC8032_PUBLIC_KEY, b"", RFC8032_EMPTY_SIGNATURE) is True
    tampered = RFC8032_EMPTY_SIGNATURE[:-1] + bytes([RFC8032_EMPTY_SIGNATURE[-1] ^ 1])
    assert verify(RFC8032_PUBLIC_KEY, b"", tampered) is False


def test_valid_claimset_is_exposed_only_after_all_verification_stages(tmp_path: Path) -> None:
    artifact = _write_artifact(tmp_path)
    verifier, harness = _new_verifier(tmp_path, artifact)

    verified = _record(verifier.verify(artifact.address))

    assert harness.events == ["signature", "parse", "validate", "project"]
    assert harness.signature_calls == [
        (RFC8032_PUBLIC_KEY, artifact.signed_bytes, FIXTURE_SIGNATURE)
    ]
    assert harness.parser_calls == [artifact.payload_bytes]
    assert verified["payload"] == artifact.payload
    assert verified["signature_verified"] is True
    assert verified["payload_digest_verified"] is True
    assert verified["semantic_digest_verified"] is True


def test_detached_envelope_is_closed_bounded_and_contains_no_payload(tmp_path: Path) -> None:
    artifact = _write_artifact(tmp_path)
    envelope = _strict_json_loads(artifact.envelope_bytes)
    protected = cast(JsonObject, envelope["protected"])

    assert set(envelope) == {"protected", "signature"}
    assert "payload" not in envelope
    assert set(protected) == {
        "artifact_type",
        "schema_version",
        "semantic_projection_version",
        "canonicalization",
        "digest_algorithm",
        "payload_digest",
        "payload_size",
        "semantic_digest",
        "signature_algorithm",
        "key_id",
        "claimset_id",
        "run_id",
        "recorded_from",
    }
    assert protected["payload_size"] == len(artifact.payload_bytes)
    assert len(cast(str, envelope["signature"])) == 86


def test_bad_signature_rejects_even_malformed_payload_before_parse(tmp_path: Path) -> None:
    artifact = _write_artifact(tmp_path, raw_payload=b'{"claims":[')
    verifier, harness = _new_verifier(tmp_path, artifact, accept_signature=False)

    _expect_rejection(lambda: verifier.verify(artifact.address), "signature")

    assert harness.events == ["signature"]
    assert not harness.parser_calls


@settings(max_examples=32, deadline=None)
@given(
    raw_payload=st.one_of(
        st.just(UNTRUSTED_MARKER.encode()),
        st.binary(min_size=2, max_size=2048),
    )
)
def test_inv_064_unauthenticated_payload_bytes_are_never_parsed(
    raw_payload: bytes,
) -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        artifact = _write_artifact(root, raw_payload=raw_payload)
        verifier, harness = _new_verifier(root, artifact, accept_signature=False)

        _expect_rejection(lambda: verifier.verify(artifact.address), "signature")

        assert harness.events == ["signature"]
        assert not harness.parser_calls


@pytest.mark.parametrize(
    ("keys", "reason"),
    [
        ([_key(key_id="another-key")], "unknown-key"),
        (
            [
                _key(
                    state="retired",
                    valid_from="2026-08-01T00:00:00Z",
                    valid_to="2026-09-01T00:00:00Z",
                )
            ],
            "valid",
        ),
        ([_key(state="revoked")], "revoked"),
    ],
)
def test_unknown_out_of_validity_or_revoked_key_rejects_before_payload_parse(
    tmp_path: Path,
    keys: Sequence[Mapping[str, object]],
    reason: str,
) -> None:
    artifact = _write_artifact(tmp_path)
    verifier, harness = _new_verifier(tmp_path, artifact, keys=keys)

    _expect_rejection(lambda: verifier.verify(artifact.address), reason, "key")

    assert not harness.signature_calls
    assert not harness.parser_calls


def test_retired_key_rotation_window_uses_artifact_recorded_from(tmp_path: Path) -> None:
    old_public_key = bytes.fromhex("01" * 32)
    new_public_key = bytes.fromhex("02" * 32)
    keys = [
        _key(
            public_key=old_public_key,
            state="retired",
            valid_from="2026-09-01T00:00:00Z",
            valid_to="2026-09-09T00:00:00Z",
        ),
        _key(
            key_id="producer-signing-2026-09-new",
            public_key=new_public_key,
            valid_from="2026-09-07T00:00:00Z",
        ),
    ]
    accepted_keys = frozenset({old_public_key, new_public_key})
    old_artifact = _write_artifact(tmp_path / "old")
    old_verifier, old_harness = _new_verifier(
        tmp_path / "old",
        old_artifact,
        keys=keys,
        accepted_public_keys=accepted_keys,
    )
    assert old_verifier.verify(old_artifact.address) is not None
    assert old_harness.signature_calls[0][0] == old_public_key

    late_artifact = _write_artifact(
        tmp_path / "late",
        protected_updates={"recorded_from": "2026-09-10T00:00:00Z"},
    )
    late_verifier, late_harness = _new_verifier(
        tmp_path / "late",
        late_artifact,
        keys=keys,
        accepted_public_keys=accepted_keys,
    )
    _expect_rejection(lambda: late_verifier.verify(late_artifact.address), "valid", "key")
    assert not late_harness.signature_calls

    new_artifact = _write_artifact(
        tmp_path / "new",
        protected_updates={"key_id": "producer-signing-2026-09-new"},
    )
    new_verifier, new_harness = _new_verifier(
        tmp_path / "new",
        new_artifact,
        keys=keys,
        accepted_public_keys=accepted_keys,
    )
    assert new_verifier.verify(new_artifact.address) is not None
    assert new_harness.signature_calls[0][0] == new_public_key


@pytest.mark.parametrize(
    ("updates", "reason"),
    [
        ({"signature_algorithm": "HS256"}, "algorithm"),
        ({"digest_algorithm": "sha-512"}, "algorithm"),
        ({"canonicalization": "ordinary-json"}, "canonical"),
        ({"artifact_type": "nodetrust.recording"}, "artifact"),
        ({"schema_version": 2}, "version"),
    ],
)
def test_algorithm_type_and_version_confusion_fail_before_signature(
    tmp_path: Path,
    updates: Mapping[str, JsonValue],
    reason: str,
) -> None:
    artifact = _write_artifact(tmp_path, protected_updates=updates)
    verifier, harness = _new_verifier(tmp_path, artifact)

    _expect_rejection(lambda: verifier.verify(artifact.address), reason)

    assert not harness.signature_calls
    assert not harness.parser_calls


def test_unknown_envelope_field_fails_closed_before_signature(tmp_path: Path) -> None:
    normal = _write_artifact(tmp_path / "source")
    envelope = _strict_json_loads(normal.envelope_bytes)
    envelope["payload_hint"] = UNTRUSTED_MARKER
    raw_envelope = _fixture_canonical(envelope)
    artifact = _write_artifact(tmp_path / "target", raw_envelope=raw_envelope)
    verifier, harness = _new_verifier(tmp_path / "target", artifact)

    _expect_rejection(lambda: verifier.verify(artifact.address), "envelope", "field", "closed")

    assert not harness.signature_calls
    assert not harness.parser_calls


def test_duplicate_envelope_key_fails_before_signature(tmp_path: Path) -> None:
    normal = _write_artifact(tmp_path / "source")
    protected = _fixture_canonical(normal.protected)
    signature = json.dumps(_signature_text()).encode()
    raw_envelope = (
        b'{"protected":'
        + protected
        + b',"signature":'
        + signature
        + b',"signature":'
        + signature
        + b"}"
    )
    artifact = _write_artifact(tmp_path / "target", raw_envelope=raw_envelope)
    verifier, harness = _new_verifier(tmp_path / "target", artifact)

    _expect_rejection(lambda: verifier.verify(artifact.address), "duplicate", "envelope")

    assert not harness.signature_calls
    assert not harness.parser_calls


def test_payload_digest_tamper_rejects_after_signature_before_parse(tmp_path: Path) -> None:
    artifact = _write_artifact(tmp_path)
    (artifact.directory / "payload.json").write_bytes(artifact.payload_bytes + b" ")
    verifier, harness = _new_verifier(tmp_path, artifact)

    _expect_rejection(lambda: verifier.verify(artifact.address), "digest", "size", "payload")

    assert harness.events == ["signature"]
    assert not harness.parser_calls


def test_duplicate_payload_key_is_rejected_after_authentication(tmp_path: Path) -> None:
    payload = _proposal_payload()
    canonical = _fixture_canonical(payload)
    duplicate = b'{"run_id":"' + RUN_ID.encode() + b'",' + canonical[1:]
    artifact = _write_artifact(tmp_path, payload=payload, raw_payload=duplicate)
    verifier, harness = _new_verifier(tmp_path, artifact)

    _expect_rejection(lambda: verifier.verify(artifact.address), "duplicate", "payload", "json")

    assert harness.events == ["signature", "parse"]
    assert not harness.validator_calls
    assert not harness.projector_calls


def test_semantic_digest_tamper_rejects_after_closed_payload_validation(tmp_path: Path) -> None:
    artifact = _write_artifact(
        tmp_path,
        protected_updates={"semantic_digest": "f" * 64},
    )
    verifier, harness = _new_verifier(tmp_path, artifact)

    _expect_rejection(lambda: verifier.verify(artifact.address), "semantic", "digest")

    assert harness.events == ["signature", "parse", "validate", "project"]


@pytest.mark.parametrize("address", ["../outside", "/tmp/outside", "sha256:../outside"])
def test_artifact_path_traversal_and_absolute_paths_fail_before_parse(
    tmp_path: Path,
    address: str,
) -> None:
    anchor = _write_artifact(tmp_path)
    verifier, harness = _new_verifier(tmp_path, anchor)

    _expect_rejection(lambda: verifier.verify(address), "path", "address", "artifact")

    assert not harness.signature_calls
    assert not harness.parser_calls


def test_symlink_artifact_is_rejected_before_parse(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside_artifact = _write_artifact(outside)
    root = tmp_path / "mailbox"
    root.mkdir()
    (root / outside_artifact.address).symlink_to(
        outside_artifact.directory, target_is_directory=True
    )
    verifier, harness = _new_verifier(root, outside_artifact)

    _expect_rejection(
        lambda: verifier.verify(outside_artifact.address),
        "symlink",
        "path",
        "artifact",
    )

    assert not harness.signature_calls
    assert not harness.parser_calls


def test_oversized_envelope_is_rejected_before_signature(tmp_path: Path) -> None:
    raw_envelope = b'{"padding":"' + (b"x" * 2048) + b'"}'
    artifact = _write_artifact(tmp_path, raw_envelope=raw_envelope)
    verifier, harness = _new_verifier(tmp_path, artifact, max_envelope_bytes=512)

    _expect_rejection(lambda: verifier.verify(artifact.address), "envelope", "size", "large")

    assert not harness.signature_calls
    assert not harness.parser_calls


def test_declared_oversized_payload_is_rejected_before_signature(tmp_path: Path) -> None:
    artifact = _write_artifact(tmp_path, protected_updates={"payload_size": 1025})
    verifier, harness = _new_verifier(tmp_path, artifact, max_payload_bytes=1024)

    _expect_rejection(lambda: verifier.verify(artifact.address), "payload", "size", "large")

    assert not harness.signature_calls
    assert not harness.parser_calls


def test_atomic_mailbox_publication_hides_partial_artifacts(tmp_path: Path) -> None:
    def fail_replace(_source: str | Path, _target: str | Path) -> None:
        raise OSError("injected crash before atomic rename")

    mailbox = _mailbox_type()(
        tmp_path,
        max_artifact_bytes=1024,
        atomic_replace=fail_replace,
    )

    _expect_rejection(
        lambda: _publish(mailbox, b"claimset", entity_id=CLAIM_ID, ordering_key="0001"),
        "publish",
        "atomic",
        "storage",
    )

    assert list(mailbox.list_ready(target_actor="committer")) == []


def test_duplicate_publication_is_idempotent_and_content_addressed(tmp_path: Path) -> None:
    mailbox = _mailbox_type()(tmp_path, max_artifact_bytes=1024)
    payload = b"same immutable ClaimSet"

    first = _record(_publish(mailbox, payload, entity_id=CLAIM_ID, ordering_key="0002"))
    duplicate = _record(_publish(mailbox, payload, entity_id=CLAIM_ID, ordering_key="0002"))
    ready = list(mailbox.list_ready(target_actor="committer"))

    expected_digest = f"sha256:{hashlib.sha256(payload).hexdigest()}"
    assert duplicate == first
    assert first["content_digest"] == expected_digest
    assert len(ready) == 1
    assert _record(ready[0])["content_digest"] == expected_digest


def test_ready_order_is_stable_independent_of_publication_order(tmp_path: Path) -> None:
    orders: list[tuple[str, ...]] = []
    for index, publication in enumerate(
        (
            (("c", b"third"), ("a", b"first"), ("b", b"second")),
            (("b", b"second"), ("c", b"third"), ("a", b"first")),
        )
    ):
        mailbox = _mailbox_type()(tmp_path / str(index), max_artifact_bytes=1024)
        for ordering_key, payload in publication:
            _publish(
                mailbox, payload, entity_id=f"entity-{ordering_key}", ordering_key=ordering_key
            )
        orders.append(
            tuple(
                cast(str, _record(reference)["ordering_key"])
                for reference in mailbox.list_ready(target_actor="committer")
            )
        )

    assert orders == [("a", "b", "c"), ("a", "b", "c")]


def test_mailbox_lease_enforces_one_owner_per_entity_without_global_blocking(
    tmp_path: Path,
) -> None:
    mailbox = _mailbox_type()(tmp_path, max_artifact_bytes=1024)
    _publish(mailbox, b"entity one first", entity_id="entity-1", ordering_key="0001")
    _publish(mailbox, b"entity one second", entity_id="entity-1", ordering_key="0002")
    _publish(mailbox, b"entity two", entity_id="entity-2", ordering_key="0003")

    first = mailbox.claim_next(target_actor="committer", owner_id="worker-a")
    second = mailbox.claim_next(target_actor="committer", owner_id="worker-b")
    blocked = mailbox.claim_next(target_actor="committer", owner_id="worker-c")
    assert first is not None and second is not None
    assert _record(first)["entity_id"] == "entity-1"
    assert _record(second)["entity_id"] == "entity-2"
    assert blocked is None

    _expect_rejection(
        lambda: mailbox.complete(first, owner_id="worker-b"),
        "owner",
        "lease",
    )
    mailbox.release(first, owner_id="worker-a")
    reclaimed = mailbox.claim_next(target_actor="committer", owner_id="worker-c")
    assert reclaimed is not None
    assert _record(reclaimed)["entity_id"] == "entity-1"


def test_mailbox_rejects_oversize_and_path_shaped_message_types(tmp_path: Path) -> None:
    mailbox = _mailbox_type()(tmp_path, max_artifact_bytes=8)

    _expect_rejection(
        lambda: _publish(mailbox, b"123456789", entity_id=CLAIM_ID, ordering_key="0001"),
        "size",
        "large",
    )
    _expect_rejection(
        lambda: mailbox.publish(
            message_type="../ClaimSet",
            payload=b"safe",
            producer_id="signer",
            target_actor="committer",
            entity_id=CLAIM_ID,
            ordering_key="0001",
        ),
        "message",
        "path",
        "type",
    )
    assert list(mailbox.list_ready(target_actor="committer")) == []


def test_deterministic_scheduler_order_ignores_input_order() -> None:
    scheduler_type = _scheduler_type()
    jobs = (
        {"job_id": "job-c", "entity_id": "entity-3", "ordering_key": "c"},
        {"job_id": "job-a", "entity_id": "entity-1", "ordering_key": "a"},
        {"job_id": "job-b", "entity_id": "entity-2", "ordering_key": "b"},
        {"job_id": "job-a", "entity_id": "entity-1", "ordering_key": "a"},
    )

    async def execute(order: Sequence[Mapping[str, object]]) -> tuple[str, ...]:
        observed: list[str] = []

        async def worker(job: Mapping[str, object]) -> object:
            observed.append(cast(str, job["job_id"]))
            return job["job_id"]

        scheduler = scheduler_type(mode="deterministic", seed=17, max_concurrency=1)
        await scheduler.run(order, worker)
        return tuple(observed)

    first = asyncio.run(execute(jobs))
    reordered = asyncio.run(execute(tuple(reversed(jobs))))
    repeated = asyncio.run(execute(jobs))
    assert first == reordered == repeated
    assert len(first) == 3
    assert set(first) == {"job-a", "job-b", "job-c"}


def test_concurrent_scheduler_enforces_global_and_per_entity_semaphores() -> None:
    scheduler = _scheduler_type()(mode="concurrent", seed=17, max_concurrency=2)
    jobs = (
        {"job_id": "job-1a", "entity_id": "entity-1", "ordering_key": "a"},
        {"job_id": "job-1b", "entity_id": "entity-1", "ordering_key": "b"},
        {"job_id": "job-2", "entity_id": "entity-2", "ordering_key": "c"},
        {"job_id": "job-3", "entity_id": "entity-3", "ordering_key": "d"},
    )
    active_global = 0
    max_global = 0
    active_by_entity: dict[str, int] = {}
    max_by_entity: dict[str, int] = {}

    async def worker(job: Mapping[str, object]) -> object:
        nonlocal active_global, max_global
        entity_id = cast(str, job["entity_id"])
        active_global += 1
        active_by_entity[entity_id] = active_by_entity.get(entity_id, 0) + 1
        max_global = max(max_global, active_global)
        max_by_entity[entity_id] = max(
            max_by_entity.get(entity_id, 0),
            active_by_entity[entity_id],
        )
        await asyncio.sleep(0.01)
        active_by_entity[entity_id] -= 1
        active_global -= 1
        return job["job_id"]

    async def execute() -> Sequence[object]:
        return await scheduler.run(jobs, worker)

    results: Sequence[object] = asyncio.run(execute())

    assert max_global == 2
    assert max(max_by_entity.values()) == 1
    assert set(results) == {"job-1a", "job-1b", "job-2", "job-3"}


def test_scheduler_rejects_unbounded_or_unknown_modes() -> None:
    scheduler_type = _scheduler_type()
    with pytest.raises(ValueError):
        scheduler_type(mode="concurrent", seed=1, max_concurrency=0)
    with pytest.raises(ValueError):
        scheduler_type(mode="best-effort", seed=1, max_concurrency=1)


def test_replay_returns_exact_local_recording_and_has_no_network_seam() -> None:
    request_hash = f"sha256:{hashlib.sha256(b'request').hexdigest()}"
    recording = b"immutable recorded response"
    replay_type = _replay_type()
    signature = inspect.signature(replay_type)
    assert {"network", "live_call", "fallback", "client"}.isdisjoint(signature.parameters)
    replay = replay_type(recordings={request_hash: recording})

    assert replay.get(request_hash) == recording


def test_replay_miss_is_explicit_and_never_falls_back_live() -> None:
    replay = _replay_type()(recordings={})
    missing_hash = f"sha256:{hashlib.sha256(b'missing').hexdigest()}"

    error = _expect_rejection(lambda: replay.get(missing_hash), "recording-miss", "recording")

    assert getattr(error, "request_hash", missing_hash) == missing_hash


@pytest.mark.parametrize("bad_hash", ["", "request", "sha256:xyz", "../recording"])
def test_replay_rejects_noncanonical_request_hashes(bad_hash: str) -> None:
    replay = _replay_type()(recordings={})
    _expect_rejection(lambda: replay.get(bad_hash), "hash", "request", "recording")


def test_orchestration_has_no_eager_database_network_or_model_dependency() -> None:
    if not SOURCE_PACKAGE.is_dir():
        pytest.skip("orchestration package implementation is not present")

    violations: list[str] = []
    for path in sorted(SOURCE_PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            imported: tuple[str, ...] = ()
            if isinstance(node, ast.Import):
                imported = tuple(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported = (node.module,)
            for module_name in imported:
                root = module_name.split(".", maxsplit=1)[0]
                if root in FORBIDDEN_IMPORT_ROOTS:
                    line = getattr(node, "lineno", 0)
                    violations.append(f"{path.relative_to(REPO_ROOT)}:{line}: {module_name}")

    assert not violations, "orchestration acquired a DB/network/model capability:\n" + "\n".join(
        violations
    )
