"""T337 production ClaimSet verifier factory contract."""

from __future__ import annotations

import base64
import hashlib
import inspect
import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol, cast, runtime_checkable

import nodetrust_orchestration as orchestration
import pytest
import rfc8785
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from nodetrust_contracts import ClaimSetPayload

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
RUN_CONFIG_PATH = REPOSITORY_ROOT / "experiments" / "configs" / "m1-synthetic.json"
RUN_CONFIG_MAX_BYTES = 1_048_576

CLAIMSET_ID = "80000000-0000-4000-8000-000000000001"
RUN_ID = "80000000-0000-4000-8000-000000000002"
CLAIM_ID = "80000000-0000-4000-8000-000000000003"
PROPOSAL_ID = "80000000-0000-5000-8000-000000000004"
DOCUMENT_VERSION_ID = "80000000-0000-4000-8000-000000000005"
SOURCE_ID = "80000000-0000-4000-8000-000000000006"
SUBJECT_ID = "80000000-0000-4000-8000-000000000007"
OBJECT_ID = "80000000-0000-4000-8000-000000000008"
REQUEST_ID = "80000000-0000-4000-8000-000000000009"
RECORDED_FROM = "2026-09-08T10:11:12Z"
UNTRUSTED_MARKER = "UNTRUSTED_PAYLOAD_MUST_NOT_ESCAPE_53f9"

RFC8032_PRIVATE_SEED = bytes.fromhex(
    "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
)
RFC8032_PUBLIC_KEY = bytes.fromhex(
    "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
)

CONFIG_HASH_FIELDS = (
    "schema_version",
    "canonicalization_version",
    "software",
    "world_clock",
    "source_policy",
    "model_assignments",
    "extraction_policy",
    "resolution_policy",
    "adjudication_policy",
    "budgets",
    "semaphores",
    "orchestration",
    "storage",
    "recording",
    "scope",
)

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]
type JsonObject = dict[str, JsonValue]


class _SignedClaimSetReference(Protocol):
    @property
    def artifact_address(self) -> str: ...


class _ClaimSetSigner(Protocol):
    def sign(
        self,
        payload: Mapping[str, object],
        *,
        recorded_from: str,
    ) -> _SignedClaimSetReference: ...


class _SignerFactory(Protocol):
    def __call__(
        self,
        *,
        artifact_root: Path,
        key_provider: str,
        key_id: str,
        private_key_path: Path,
    ) -> _ClaimSetSigner: ...


class _ClaimSetVerifier(Protocol):
    def verify(self, artifact_address: str) -> object: ...


class _VerifierFactory(Protocol):
    def __call__(
        self,
        *,
        artifact_root: Path,
        run_config_path: Path,
        expected_config_hash: str,
    ) -> _ClaimSetVerifier: ...


@runtime_checkable
class _ModelDump(Protocol):
    def model_dump(self, *, mode: str) -> dict[str, object]: ...


def _public_factory() -> _VerifierFactory:
    candidate = getattr(orchestration, "create_claimset_verifier", None)
    if not callable(candidate):
        pytest.skip(
            "dependent T337 behavior awaits public nodetrust_orchestration.create_claimset_verifier"
        )
    return cast(_VerifierFactory, candidate)


def _signer_factory() -> _SignerFactory:
    candidate = getattr(orchestration, "create_claimset_signer", None)
    assert callable(candidate), "ADR-0052 requires the public mechanical ClaimSet signer"
    return cast(_SignerFactory, candidate)


def _load_config() -> JsonObject:
    value: object = json.loads(RUN_CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return cast(JsonObject, value)


def _object(value: JsonValue, label: str) -> JsonObject:
    assert isinstance(value, dict), f"{label} must be an object"
    return value


def _array(value: JsonValue, label: str) -> list[JsonValue]:
    assert isinstance(value, list), f"{label} must be an array"
    return value


def _string(value: JsonValue, label: str) -> str:
    assert isinstance(value, str) and value, f"{label} must be a nonempty string"
    return value


def _config_hash(config: JsonObject) -> str:
    projection = {field: config[field] for field in CONFIG_HASH_FIELDS}
    return hashlib.sha256(rfc8785.dumps(projection)).hexdigest()


def _write_config(
    path: Path,
    mutate: Callable[[JsonObject], None],
) -> tuple[Path, str]:
    config = _load_config()
    mutate(config)
    digest = _config_hash(config)
    config["config_hash"] = digest
    path.write_text(json.dumps(config, separators=(",", ":")), encoding="utf-8")
    return path, digest


def _manifest(config: JsonObject) -> JsonObject:
    orchestration_config = _object(config["orchestration"], "orchestration")
    return _object(orchestration_config["claimset_key_manifest"], "claimset key manifest")


def _configured_key(config: JsonObject) -> JsonObject:
    keys = _array(_manifest(config)["keys"], "claimset key manifest keys")
    assert len(keys) == 1
    return _object(keys[0], "claimset key")


def _payload(*, producer_config_hash: str) -> JsonObject:
    raw: JsonObject = {
        "claimset_id": CLAIMSET_ID,
        "run_id": RUN_ID,
        "producer_id": "extractor-1",
        "producer_config_hash": producer_config_hash,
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
    validated = ClaimSetPayload.model_validate(raw)
    return cast(JsonObject, validated.model_dump(mode="json"))


def _semantic_projection(payload: JsonObject) -> JsonObject:
    claims = _array(payload["claims"], "claims")
    return {
        "as_of": payload["as_of"],
        "claim_semantic_digests": [_object(claim, "claim")["semantic_digest"] for claim in claims],
        "producer_config_hash": payload["producer_config_hash"],
    }


def _private_key() -> Ed25519PrivateKey:
    key = Ed25519PrivateKey.from_private_bytes(RFC8032_PRIVATE_SEED)
    public_key = key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    assert public_key == RFC8032_PUBLIC_KEY
    return key


def _write_private_key(path: Path) -> None:
    path.write_bytes(
        _private_key().private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )


def _decode_public_key(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _artifact_directory(root: Path, artifact_address: str) -> Path:
    candidates = tuple(path for path in root.rglob(artifact_address) if path.is_dir())
    assert len(candidates) == 1
    return candidates[0]


def _real_signer_artifact(
    tmp_path: Path,
    *,
    producer_config_hash: str | None = None,
) -> tuple[Path, _SignedClaimSetReference, JsonObject, str]:
    config = _load_config()
    expected_hash = _string(config["config_hash"], "config hash")
    key_config = _configured_key(config)
    key_id = _string(key_config["key_id"], "key id")
    assert _decode_public_key(_string(key_config["public_key"], "public key")) == (
        RFC8032_PUBLIC_KEY
    )
    private_key_path = tmp_path / "signer.pem"
    _write_private_key(private_key_path)
    artifact_root = tmp_path / "artifacts"
    signer = _signer_factory()(
        artifact_root=artifact_root,
        key_provider="file",
        key_id=key_id,
        private_key_path=private_key_path,
    )
    payload = _payload(producer_config_hash=producer_config_hash or expected_hash)
    reference = signer.sign(payload, recorded_from=RECORDED_FROM)
    return artifact_root, reference, payload, expected_hash


def _write_authenticated_artifact(
    artifact_root: Path,
    *,
    payload: JsonObject,
    payload_bytes: bytes,
    semantic_digest: str | None = None,
) -> str:
    config = _load_config()
    key_id = _string(_configured_key(config)["key_id"], "key id")
    digest = semantic_digest
    if digest is None:
        digest = hashlib.sha256(rfc8785.dumps(_semantic_projection(payload))).hexdigest()
    protected: JsonObject = {
        "artifact_type": "nodetrust.claimset",
        "schema_version": 1,
        "semantic_projection_version": 1,
        "canonicalization": "RFC8785",
        "digest_algorithm": "sha-256",
        "payload_digest": f"sha256:{hashlib.sha256(payload_bytes).hexdigest()}",
        "payload_size": len(payload_bytes),
        "semantic_digest": digest,
        "signature_algorithm": "Ed25519",
        "key_id": key_id,
        "claimset_id": CLAIMSET_ID,
        "run_id": RUN_ID,
        "recorded_from": RECORDED_FROM,
    }
    signature = _private_key().sign(rfc8785.dumps(protected))
    envelope: JsonObject = {
        "protected": protected,
        "signature": base64.urlsafe_b64encode(signature).rstrip(b"=").decode(),
    }
    envelope_bytes = rfc8785.dumps(envelope)
    address = f"sha256:{hashlib.sha256(envelope_bytes).hexdigest()}"
    directory = artifact_root / address
    directory.mkdir(parents=True)
    (directory / "envelope.json").write_bytes(envelope_bytes)
    (directory / "payload.json").write_bytes(payload_bytes)
    return address


def _record(value: object) -> dict[str, object]:
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    if isinstance(value, _ModelDump):
        return value.model_dump(mode="json")
    if is_dataclass(value) and not isinstance(value, type):
        return cast(dict[str, object], asdict(value))
    raise AssertionError("verified ClaimSet must be a closed boundary record")


def _error_reason(error: Exception) -> str:
    reason = getattr(error, "code", getattr(error, "reason", None))
    if isinstance(reason, Enum):
        reason = reason.value
    if not isinstance(reason, str):
        reason = str(error)
    return reason.casefold().replace("_", "-")


def _expect_rejection(
    call: Callable[[], object],
    *reason_fragments: str,
) -> Exception:
    with pytest.raises(Exception) as caught:
        call()
    error = caught.value
    assert type(error) not in {Exception, OSError, RuntimeError, ValueError}
    reason = _error_reason(error)
    assert any(fragment in reason for fragment in reason_fragments), (
        f"expected one of {reason_fragments!r} in rejection reason {reason!r}"
    )
    assert UNTRUSTED_MARKER.casefold() not in str(error).casefold()
    return error


def _assert_marker_absent_from_exception_graph(error: Exception) -> None:
    pending: list[BaseException] = [error]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        retained = (str(current), repr(current), current.args, vars(current))
        assert UNTRUSTED_MARKER.casefold() not in repr(retained).casefold()
        if current.__cause__ is not None:
            pending.append(current.__cause__)
        if current.__context__ is not None:
            pending.append(current.__context__)


def _new_verifier(artifact_root: Path, expected_config_hash: str) -> _ClaimSetVerifier:
    return _public_factory()(
        artifact_root=artifact_root,
        run_config_path=RUN_CONFIG_PATH,
        expected_config_hash=expected_config_hash,
    )


def test_public_factory_has_one_closed_noninjectable_production_seam() -> None:
    candidate = getattr(orchestration, "create_claimset_verifier", None)
    assert callable(candidate), (
        "T337 requires the public production factory "
        "nodetrust_orchestration.create_claimset_verifier"
    )
    factory = cast(_VerifierFactory, candidate)
    parameters = inspect.signature(factory).parameters

    assert tuple(parameters) == (
        "artifact_root",
        "run_config_path",
        "expected_config_hash",
    )
    assert all(
        parameter.kind is inspect.Parameter.KEYWORD_ONLY for parameter in parameters.values()
    )
    forbidden_fragments = (
        "canonical",
        "crypto",
        "key_manifest",
        "parser",
        "projector",
        "signature_verifier",
        "validator",
    )
    assert all(not any(fragment in name for fragment in forbidden_fragments) for name in parameters)
    assert all(
        parameter.kind is not inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    )


def test_real_signer_artifact_verifies_from_the_hash_pinned_run_config(
    tmp_path: Path,
) -> None:
    artifact_root, reference, payload, expected_hash = _real_signer_artifact(tmp_path)

    verified = _record(
        _new_verifier(artifact_root, expected_hash).verify(reference.artifact_address)
    )

    assert verified["payload"] == payload
    assert verified["signature_verified"] is True
    assert verified["payload_digest_verified"] is True
    assert verified["semantic_digest_verified"] is True


def test_artifact_from_another_valid_config_is_rejected_by_the_pinned_verifier(
    tmp_path: Path,
) -> None:
    def change_budget(config: JsonObject) -> None:
        budgets = _object(config["budgets"], "budgets")
        current = budgets["max_task_seconds"]
        assert isinstance(current, int) and not isinstance(current, bool)
        budgets["max_task_seconds"] = current + 1

    _, config_b_hash = _write_config(tmp_path / "config-b.json", change_budget)
    artifact_root, reference, payload, config_a_hash = _real_signer_artifact(
        tmp_path,
        producer_config_hash=config_b_hash,
    )
    assert config_b_hash != config_a_hash
    assert payload["producer_config_hash"] == config_b_hash

    _expect_rejection(
        lambda: _new_verifier(artifact_root, config_a_hash).verify(reference.artifact_address),
        "config",
        "hash",
        "producer",
    )


def test_wrong_expected_config_hash_rejects_before_artifact_access(tmp_path: Path) -> None:
    artifact_root = tmp_path / "artifact-root-must-remain-absent"

    _expect_rejection(
        lambda: _new_verifier(artifact_root, "0" * 64),
        "config",
        "hash",
    )

    assert not artifact_root.exists()


@pytest.mark.parametrize("case", ("malformed", "empty", "duplicate"))
def test_invalid_key_manifests_reject_before_artifact_access(
    tmp_path: Path,
    case: str,
) -> None:
    def mutate(config: JsonObject) -> None:
        keys = _array(_manifest(config)["keys"], "claimset key manifest keys")
        if case == "malformed":
            _object(keys[0], "claimset key")["public_key"] = "not-an-ed25519-key"
        elif case == "empty":
            _manifest(config)["keys"] = []
        else:
            keys.append(dict(_object(keys[0], "claimset key")))

    config_path, expected_hash = _write_config(tmp_path / f"{case}.json", mutate)
    artifact_root = tmp_path / f"{case}-artifact-root-must-remain-absent"

    _expect_rejection(
        lambda: _public_factory()(
            artifact_root=artifact_root,
            run_config_path=config_path,
            expected_config_hash=expected_hash,
        ),
        "config",
        "manifest",
        "key",
    )

    assert not artifact_root.exists()


def test_duplicate_manifest_member_rejects_before_artifact_access(tmp_path: Path) -> None:
    config = _load_config()
    manifest_json = json.dumps(_manifest(config), separators=(",", ":"))
    raw = json.dumps(config, separators=(",", ":"))
    member = '"claimset_key_manifest":'
    duplicate = raw.replace(member, f"{member}{manifest_json},{member}", 1)
    assert duplicate != raw
    config_path = tmp_path / "duplicate-manifest-member.json"
    config_path.write_text(duplicate, encoding="utf-8")
    artifact_root = tmp_path / "artifact-root-must-remain-absent"

    _expect_rejection(
        lambda: _public_factory()(
            artifact_root=artifact_root,
            run_config_path=config_path,
            expected_config_hash=_string(config["config_hash"], "config hash"),
        ),
        "config",
        "duplicate",
        "manifest",
    )

    assert not artifact_root.exists()


def test_raw_run_config_rejects_coercible_json_types_before_artifact_access(
    tmp_path: Path,
) -> None:
    def stringify_integer(config: JsonObject) -> None:
        _object(config["budgets"], "budgets")["max_task_seconds"] = "300"

    config_path, expected_hash = _write_config(
        tmp_path / "coercible-type.json",
        stringify_integer,
    )
    raw_config: object = json.loads(config_path.read_text(encoding="utf-8"))
    assert isinstance(raw_config, dict)
    raw_budgets = raw_config.get("budgets")
    assert isinstance(raw_budgets, dict)
    assert raw_budgets.get("max_task_seconds") == "300"
    artifact_root = tmp_path / "artifact-root-must-remain-absent"

    _expect_rejection(
        lambda: _public_factory()(
            artifact_root=artifact_root,
            run_config_path=config_path,
            expected_config_hash=expected_hash,
        ),
        "config",
        "schema",
        "type",
    )

    assert not artifact_root.exists()


def test_manifest_rejects_non_dom_timestamp_lexeme_before_artifact_access(
    tmp_path: Path,
) -> None:
    def use_non_dom_timestamp(config: JsonObject) -> None:
        _configured_key(config)["valid_from"] = "2026-01-01 00:00:00Z"

    config_path, expected_hash = _write_config(
        tmp_path / "non-dom-timestamp.json",
        use_non_dom_timestamp,
    )
    artifact_root = tmp_path / "artifact-root-must-remain-absent"

    _expect_rejection(
        lambda: _public_factory()(
            artifact_root=artifact_root,
            run_config_path=config_path,
            expected_config_hash=expected_hash,
        ),
        "config",
        "format",
        "schema",
        "timestamp",
    )

    assert not artifact_root.exists()


@pytest.mark.parametrize(
    "equivalent_timestamp",
    ("2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00.000Z"),
)
def test_config_hash_uses_raw_ctr_015_projection_before_datetime_normalization(
    tmp_path: Path,
    equivalent_timestamp: str,
) -> None:
    config = _load_config()
    normalized_spelling_hash = _string(config["config_hash"], "config hash")
    _configured_key(config)["valid_from"] = equivalent_timestamp
    assert _config_hash(config) != normalized_spelling_hash
    config["config_hash"] = normalized_spelling_hash
    config_path = tmp_path / "lexically-changed-config.json"
    config_path.write_text(json.dumps(config, separators=(",", ":")), encoding="utf-8")
    artifact_root = tmp_path / "artifact-root-must-remain-absent"

    _expect_rejection(
        lambda: _public_factory()(
            artifact_root=artifact_root,
            run_config_path=config_path,
            expected_config_hash=normalized_spelling_hash,
        ),
        "config",
        "hash",
    )

    assert not artifact_root.exists()


@pytest.mark.parametrize("path_kind", ("symlink", "directory", "oversized"))
def test_run_config_loader_rejects_unsafe_or_unbounded_paths_before_artifact_access(
    tmp_path: Path,
    path_kind: str,
) -> None:
    config = _load_config()
    expected_hash = _string(config["config_hash"], "config hash")
    config_path = tmp_path / "unsafe-config.json"
    if path_kind == "symlink":
        config_path.symlink_to(RUN_CONFIG_PATH)
    elif path_kind == "directory":
        config_path.mkdir()
    else:
        raw = RUN_CONFIG_PATH.read_bytes()
        config_path.write_bytes(raw + b" " * (RUN_CONFIG_MAX_BYTES - len(raw) + 1))
        assert config_path.stat().st_size == RUN_CONFIG_MAX_BYTES + 1
    artifact_root = tmp_path / "artifact-root-must-remain-absent"

    _expect_rejection(
        lambda: _public_factory()(
            artifact_root=artifact_root,
            run_config_path=config_path,
            expected_config_hash=expected_hash,
        ),
        "config",
        "path",
        "size",
        "symlink",
    )

    assert not artifact_root.exists()


def test_run_config_loader_rejects_fifo_without_opening_or_blocking(tmp_path: Path) -> None:
    _public_factory()
    config = _load_config()
    fifo_path = tmp_path / "run-config.fifo"
    os.mkfifo(fifo_path)
    artifact_root = tmp_path / "artifact-root-must-remain-absent"
    probe = """
import sys
from pathlib import Path
import nodetrust_orchestration as orchestration

try:
    orchestration.create_claimset_verifier(
        artifact_root=Path(sys.argv[1]),
        run_config_path=Path(sys.argv[2]),
        expected_config_hash=sys.argv[3],
    )
except Exception as error:
    if type(error) in {Exception, OSError, RuntimeError, ValueError}:
        print(f"UNTYPED:{type(error).__name__}:{error}")
        raise SystemExit(4)
    reason = getattr(error, "code", getattr(error, "reason", str(error)))
    print(f"REJECTED:{reason}")
    raise SystemExit(0)
print("ACCEPTED")
raise SystemExit(3)
"""

    completed = subprocess.run(
        (
            sys.executable,
            "-c",
            probe,
            str(artifact_root),
            str(fifo_path),
            _string(config["config_hash"], "config hash"),
        ),
        check=False,
        capture_output=True,
        text=True,
        timeout=2.0,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert completed.stdout.startswith("REJECTED:")
    assert any(
        fragment in completed.stdout.casefold()
        for fragment in ("config", "path", "regular", "fifo")
    )
    assert not artifact_root.exists()


def test_factory_binds_standard_ed25519_and_rejects_signature_tamper(
    tmp_path: Path,
) -> None:
    artifact_root, reference, _, expected_hash = _real_signer_artifact(tmp_path)
    source = _artifact_directory(artifact_root, reference.artifact_address)
    envelope_value: object = json.loads((source / "envelope.json").read_bytes())
    assert isinstance(envelope_value, dict)
    envelope = cast(JsonObject, envelope_value)
    signature = bytearray(
        base64.urlsafe_b64decode(_string(envelope["signature"], "signature") + "==")
    )
    signature[-1] ^= 1
    envelope["signature"] = base64.urlsafe_b64encode(signature).rstrip(b"=").decode()
    envelope_bytes = rfc8785.dumps(envelope)
    tampered_address = f"sha256:{hashlib.sha256(envelope_bytes).hexdigest()}"
    tampered = artifact_root / tampered_address
    tampered.mkdir()
    (tampered / "envelope.json").write_bytes(envelope_bytes)
    (tampered / "payload.json").write_bytes((source / "payload.json").read_bytes())

    _expect_rejection(
        lambda: _new_verifier(artifact_root, expected_hash).verify(tampered_address),
        "signature",
    )


def test_authenticated_envelope_must_be_stored_as_exact_rfc8785_bytes(
    tmp_path: Path,
) -> None:
    artifact_root, reference, _, expected_hash = _real_signer_artifact(tmp_path)
    source = _artifact_directory(artifact_root, reference.artifact_address)
    envelope_value: object = json.loads((source / "envelope.json").read_bytes())
    assert isinstance(envelope_value, dict)
    envelope = cast(JsonObject, envelope_value)
    pretty_envelope = json.dumps(envelope, indent=2, ensure_ascii=False).encode()
    assert pretty_envelope != rfc8785.dumps(envelope)
    pretty_address = f"sha256:{hashlib.sha256(pretty_envelope).hexdigest()}"
    pretty_artifact = artifact_root / pretty_address
    pretty_artifact.mkdir()
    (pretty_artifact / "envelope.json").write_bytes(pretty_envelope)
    (pretty_artifact / "payload.json").write_bytes((source / "payload.json").read_bytes())

    _expect_rejection(
        lambda: _new_verifier(artifact_root, expected_hash).verify(pretty_address),
        "canonical",
        "envelope",
        "format",
    )


def test_factory_binds_duplicate_key_rejecting_payload_parser(tmp_path: Path) -> None:
    config = _load_config()
    expected_hash = _string(config["config_hash"], "config hash")
    payload = _payload(producer_config_hash=expected_hash)
    canonical_payload = rfc8785.dumps(payload)
    duplicate_payload = b'{"run_id":' + json.dumps(RUN_ID).encode() + b"," + canonical_payload[1:]
    artifact_root = tmp_path / "artifacts"
    address = _write_authenticated_artifact(
        artifact_root,
        payload=payload,
        payload_bytes=duplicate_payload,
    )

    _expect_rejection(
        lambda: _new_verifier(artifact_root, expected_hash).verify(address),
        "duplicate",
        "payload",
        "json",
    )


def test_malformed_authenticated_payload_does_not_survive_in_exception_chaining(
    tmp_path: Path,
) -> None:
    config = _load_config()
    expected_hash = _string(config["config_hash"], "config hash")
    payload = _payload(producer_config_hash=expected_hash)
    malformed_payload = (
        b'{"claims":["' + UNTRUSTED_MARKER.encode() + b'"],"run_id":"' + RUN_ID.encode() + b'"'
    )
    artifact_root = tmp_path / "artifacts"
    address = _write_authenticated_artifact(
        artifact_root,
        payload=payload,
        payload_bytes=malformed_payload,
    )

    error = _expect_rejection(
        lambda: _new_verifier(artifact_root, expected_hash).verify(address),
        "payload",
        "json",
        "parse",
    )

    _assert_marker_absent_from_exception_graph(error)


def test_authenticated_payload_must_be_stored_as_exact_rfc8785_bytes(
    tmp_path: Path,
) -> None:
    config = _load_config()
    expected_hash = _string(config["config_hash"], "config hash")
    payload = _payload(producer_config_hash=expected_hash)
    pretty_payload = json.dumps(payload, indent=2, ensure_ascii=False).encode()
    assert pretty_payload != rfc8785.dumps(payload)
    artifact_root = tmp_path / "artifacts"
    address = _write_authenticated_artifact(
        artifact_root,
        payload=payload,
        payload_bytes=pretty_payload,
    )

    _expect_rejection(
        lambda: _new_verifier(artifact_root, expected_hash).verify(address),
        "canonical",
        "format",
        "payload",
    )


def test_factory_binds_generated_claimset_payload_validation(tmp_path: Path) -> None:
    config = _load_config()
    expected_hash = _string(config["config_hash"], "config hash")
    invalid_payload = _payload(producer_config_hash=expected_hash)
    invalid_payload["adjudicator_verdict"] = UNTRUSTED_MARKER
    artifact_root = tmp_path / "artifacts"
    address = _write_authenticated_artifact(
        artifact_root,
        payload=invalid_payload,
        payload_bytes=rfc8785.dumps(invalid_payload),
    )

    _expect_rejection(
        lambda: _new_verifier(artifact_root, expected_hash).verify(address),
        "payload",
        "schema",
        "valid",
    )


def test_authenticated_claimset_rejects_coercible_json_field_types(tmp_path: Path) -> None:
    config = _load_config()
    expected_hash = _string(config["config_hash"], "config hash")
    payload = _payload(producer_config_hash=expected_hash)
    evidence = _array(payload["evidence"], "evidence")
    _object(evidence[0], "evidence item")["start_offset"] = "0"
    artifact_root = tmp_path / "artifacts"
    address = _write_authenticated_artifact(
        artifact_root,
        payload=payload,
        payload_bytes=rfc8785.dumps(payload),
    )

    _expect_rejection(
        lambda: _new_verifier(artifact_root, expected_hash).verify(address),
        "payload",
        "schema",
        "type",
        "valid",
    )


@pytest.mark.parametrize(
    "case",
    (
        "non_dom_fetched_at",
        "uuid_v4_evidence_id",
        "duplicate_evidence_ids",
        "compact_request_id",
    ),
)
def test_authenticated_claimset_enforces_raw_schema_constraints_before_exposure(
    tmp_path: Path,
    case: str,
) -> None:
    config = _load_config()
    expected_hash = _string(config["config_hash"], "config hash")
    payload = _payload(producer_config_hash=expected_hash)
    claim = _object(_array(payload["claims"], "claims")[0], "claim")
    evidence = _object(_array(payload["evidence"], "evidence")[0], "evidence")
    if case == "non_dom_fetched_at":
        evidence["fetched_at"] = "2026-09-08 10:00:00Z"
    elif case == "uuid_v4_evidence_id":
        version_four_id = "80000000-0000-4000-8000-000000000004"
        evidence["evidence_id"] = version_four_id
        claim["evidence_ids"] = [version_four_id]
    elif case == "duplicate_evidence_ids":
        claim["evidence_ids"] = [PROPOSAL_ID, PROPOSAL_ID]
    else:
        retrieval_context = _object(evidence["retrieval_context"], "retrieval context")
        retrieval_context["request_id"] = REQUEST_ID.replace("-", "")
    artifact_root = tmp_path / "artifacts"
    address = _write_authenticated_artifact(
        artifact_root,
        payload=payload,
        payload_bytes=rfc8785.dumps(payload),
    )

    _expect_rejection(
        lambda: _new_verifier(artifact_root, expected_hash).verify(address),
        "payload",
        "schema",
        "valid",
    )


def test_factory_binds_the_accepted_semantic_projection(tmp_path: Path) -> None:
    config = _load_config()
    expected_hash = _string(config["config_hash"], "config hash")
    payload = _payload(producer_config_hash=expected_hash)
    payload_bytes = rfc8785.dumps(payload)
    wrong_projection_digest = hashlib.sha256(payload_bytes).hexdigest()
    accepted_projection_digest = hashlib.sha256(
        rfc8785.dumps(_semantic_projection(payload))
    ).hexdigest()
    assert wrong_projection_digest != accepted_projection_digest
    artifact_root = tmp_path / "artifacts"
    address = _write_authenticated_artifact(
        artifact_root,
        payload=payload,
        payload_bytes=payload_bytes,
        semantic_digest=wrong_projection_digest,
    )

    _expect_rejection(
        lambda: _new_verifier(artifact_root, expected_hash).verify(address),
        "semantic",
        "digest",
        "projection",
    )


@pytest.mark.parametrize(
    "qualifiers",
    [
        None,
        {},
        {"percentage": None, "percentage_unknown_reason": "not_disclosed"},
        {"percentage": 51},
        {"role_title": "Chief Executive Officer", "role_scope": "group"},
        {"transaction_reference": "Announcement 2026-09", "transaction_status": "announced"},
        {"authority": "Official regulator", "enforcement_status": "appealed"},
    ],
)
def test_role_handoffs_preserve_claim_schema_through_real_signer_and_verifier(
    tmp_path: Path, qualifiers: JsonValue
) -> None:
    from nodetrust_orchestration import (
        ArtifactMailbox,
        VerifiedClaimSet,
        create_claimset_signer_role_step,
        create_committer_role_step,
    )

    config = _load_config()
    expected_hash = _string(config["config_hash"], "config hash")
    private_key = tmp_path / "signer.pem"
    _write_private_key(private_key)
    payload = _payload(producer_config_hash=expected_hash)
    payload["producer_id"] = "extractor"
    claim = _object(_array(payload["claims"], "claims")[0], "claim")
    claim["qualifiers"] = qualifiers
    claim["valid_from"] = None
    claim["valid_to"] = None
    mailbox = ArtifactMailbox(tmp_path / "mailbox", max_artifact_bytes=1_000_000)
    mailbox.publish(
        message_type="ClaimSetPayload",
        payload=rfc8785.dumps(payload),
        producer_id="extractor",
        target_actor="claimset-signer",
        entity_id=RUN_ID,
        ordering_key=RUN_ID,
    )
    signer = orchestration.create_claimset_signer(
        artifact_root=tmp_path / "artifacts",
        key_provider="file",
        key_id=_string(_configured_key(config)["key_id"], "key id"),
        private_key_path=private_key,
    )
    signing = create_claimset_signer_role_step(
        mailbox, signer, owner_id="signer", recorded_from=lambda: RECORDED_FROM
    )
    assert not signing.run_once().failure_codes

    received: list[VerifiedClaimSet] = []

    class Committer:
        def commit(self, claimset: VerifiedClaimSet) -> None:
            received.append(claimset)

    verifying = create_committer_role_step(
        mailbox,
        orchestration.create_claimset_verifier(
            artifact_root=tmp_path / "artifacts",
            run_config_path=RUN_CONFIG_PATH,
            expected_config_hash=expected_hash,
        ),
        Committer(),
        owner_id="committer",
    )
    assert not verifying.run_once().failure_codes
    assert len(received) == 1
    assert received[0].payload == payload
    assert verifying.run_once().state == "idle"
