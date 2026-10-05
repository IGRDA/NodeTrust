"""T293 acceptance tests for the network-free production ClaimSet signer."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol, cast

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

KEY_ID = "claimset-signing-key-2026-09"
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
SECRET_MARKER = "private-signing-material-must-not-leak"

JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject = dict[str, JsonValue]


class _Canonicalize(Protocol):
    def __call__(self, value: JsonValue) -> bytes: ...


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


class _Api(Protocol):
    canonicalize: _Canonicalize
    signer_factory: _SignerFactory
    signing_error: type[Exception]


class _PublicApi:
    def __init__(
        self,
        *,
        canonicalize: _Canonicalize,
        signer_factory: _SignerFactory,
        signing_error: type[Exception],
    ) -> None:
        self.canonicalize = canonicalize
        self.signer_factory = signer_factory
        self.signing_error = signing_error


def _public_api() -> _Api:
    from nodetrust_orchestration import canonicalize_rfc8785

    public = __import__("nodetrust_orchestration", fromlist=["*"])
    signer_factory = getattr(public, "create_claimset_signer", None)
    assert callable(signer_factory), (
        "T293 requires the public network-free factory "
        "nodetrust_orchestration.create_claimset_signer"
    )
    signing_error = getattr(public, "SigningError", None)
    assert isinstance(signing_error, type) and issubclass(signing_error, Exception), (
        "T293 requires typed, credential-safe SigningError failures"
    )
    return _PublicApi(
        canonicalize=canonicalize_rfc8785,
        signer_factory=cast(_SignerFactory, signer_factory),
        signing_error=signing_error,
    )


def _payload() -> JsonObject:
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


def _private_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(bytes(range(1, 33)))


def _pem_bytes(private_key: Ed25519PrivateKey) -> bytes:
    return private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def _artifact_directory(root: Path, artifact_address: str) -> Path:
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", artifact_address)
    candidates = [path for path in root.rglob(artifact_address) if path.is_dir()]
    assert len(candidates) == 1
    return candidates[0]


def _decoded_artifact(
    api: _Api,
    *,
    root: Path,
    reference: _SignedClaimSetReference,
) -> tuple[bytes, bytes, JsonObject, JsonObject]:
    artifact = _artifact_directory(root, reference.artifact_address)
    assert {path.name for path in artifact.iterdir()} == {
        "envelope.json",
        "payload.json",
    }
    envelope_bytes = (artifact / "envelope.json").read_bytes()
    payload_bytes = (artifact / "payload.json").read_bytes()
    envelope_value: object = json.loads(envelope_bytes)
    payload_value: object = json.loads(payload_bytes)
    assert isinstance(envelope_value, dict)
    assert isinstance(payload_value, dict)
    envelope = cast(JsonObject, envelope_value)
    payload = cast(JsonObject, payload_value)
    assert envelope_bytes == api.canonicalize(envelope)
    assert payload_bytes == api.canonicalize(payload)
    return envelope_bytes, payload_bytes, envelope, payload


def _deny_network(*_args: object, **_kwargs: object) -> None:
    raise AssertionError("the mechanical ClaimSet signer attempted network access")


def test_factory_loads_key_lazily_and_publishes_detached_rfc8785_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _public_api()
    artifact_root = tmp_path / "artifacts"
    key_path = tmp_path / "keys" / "signer.pem"
    private_key = _private_key()
    signer = api.signer_factory(
        artifact_root=artifact_root,
        key_provider="file",
        key_id=KEY_ID,
        private_key_path=key_path,
    )
    assert not key_path.exists(), "factory construction must not eagerly read the key"
    key_path.parent.mkdir()
    key_path.write_bytes(_pem_bytes(private_key))
    monkeypatch.setattr(socket, "create_connection", _deny_network)
    monkeypatch.setattr(socket, "getaddrinfo", _deny_network)

    reference = signer.sign(_payload(), recorded_from=RECORDED_FROM)
    envelope_bytes, payload_bytes, envelope, retained_payload = _decoded_artifact(
        api,
        root=artifact_root,
        reference=reference,
    )

    assert retained_payload == _payload()
    assert set(envelope) == {"protected", "signature"}
    assert "payload" not in envelope
    protected_value = envelope["protected"]
    signature_value = envelope["signature"]
    assert isinstance(protected_value, dict)
    assert isinstance(signature_value, str)
    protected = protected_value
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
    assert protected["canonicalization"] == "RFC8785"
    assert protected["digest_algorithm"] == "sha-256"
    assert protected["signature_algorithm"] == "Ed25519"
    assert protected["key_id"] == KEY_ID
    assert protected["claimset_id"] == CLAIMSET_ID
    assert protected["run_id"] == RUN_ID
    assert protected["recorded_from"] == RECORDED_FROM
    assert (
        protected["semantic_digest"]
        == hashlib.sha256(api.canonicalize(_semantic_projection(retained_payload))).hexdigest()
    )
    assert protected["payload_size"] == len(payload_bytes)
    assert protected["payload_digest"] == (f"sha256:{hashlib.sha256(payload_bytes).hexdigest()}")
    assert protected["artifact_type"] == "nodetrust.claimset"
    assert protected["schema_version"] == 1
    assert protected["semantic_projection_version"] == 1

    assert re.fullmatch(r"[A-Za-z0-9_-]{85}[AQgw]", signature_value)
    assert "=" not in signature_value
    signature = base64.urlsafe_b64decode(signature_value + "==")
    assert len(signature) == 64
    private_key.public_key().verify(signature, api.canonicalize(protected))
    assert reference.artifact_address == (f"sha256:{hashlib.sha256(envelope_bytes).hexdigest()}")


def test_signer_returns_only_an_immutable_reference_and_is_idempotent(
    tmp_path: Path,
) -> None:
    api = _public_api()
    artifact_root = tmp_path / "artifacts"
    key_path = tmp_path / "signer.pem"
    private_material = _pem_bytes(_private_key())
    key_path.write_bytes(private_material)
    signer = api.signer_factory(
        artifact_root=artifact_root,
        key_provider="file",
        key_id=KEY_ID,
        private_key_path=key_path,
    )

    first = signer.sign(_payload(), recorded_from=RECORDED_FROM)
    second = signer.sign(_payload(), recorded_from=RECORDED_FROM)

    assert first.artifact_address == second.artifact_address
    assert not isinstance(first, (bytes, str, Path, dict))
    for forbidden in ("payload", "payload_bytes", "envelope", "private_key"):
        assert not hasattr(first, forbidden)
    with pytest.raises((AttributeError, TypeError)):
        setattr(first, "artifact_address", f"sha256:{'0' * 64}")
    artifact = _artifact_directory(artifact_root, first.artifact_address)
    retained = b"".join(path.read_bytes() for path in artifact.iterdir())
    assert private_material not in retained
    assert str(key_path).encode() not in retained


@pytest.mark.parametrize(
    ("provider", "key_id", "failure_code"),
    [
        ("network-kms", KEY_ID, "claimset-key-provider-unsupported"),
        ("file", "", "claimset-key-id-invalid"),
    ],
)
def test_unsupported_provider_and_invalid_key_identity_fail_closed(
    tmp_path: Path,
    provider: str,
    key_id: str,
    failure_code: str,
) -> None:
    api = _public_api()

    with pytest.raises(api.signing_error, match=f"^{failure_code}$"):
        api.signer_factory(
            artifact_root=tmp_path / "artifacts",
            key_provider=provider,
            key_id=key_id,
            private_key_path=tmp_path / "never-read.pem",
        )


def test_key_loading_failure_redacts_path_and_private_material(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    api = _public_api()
    key_path = tmp_path / f"{SECRET_MARKER}.pem"
    private_material = f"invalid-{SECRET_MARKER}".encode()
    signer = api.signer_factory(
        artifact_root=tmp_path / "artifacts",
        key_provider="file",
        key_id=KEY_ID,
        private_key_path=key_path,
    )
    key_path.write_bytes(private_material)

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(api.signing_error) as caught:
            signer.sign(_payload(), recorded_from=RECORDED_FROM)

    visible = "\n".join([str(caught.value), *(record.getMessage() for record in caplog.records)])
    assert str(caught.value) == "claimset-key-load-failed"
    assert SECRET_MARKER not in visible
    assert str(key_path) not in visible
    assert private_material.decode() not in visible
