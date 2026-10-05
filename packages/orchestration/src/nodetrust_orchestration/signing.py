"""RFC 8785 and Ed25519 ClaimSet verification boundary."""

from __future__ import annotations

import base64
import binascii
import fcntl
import hashlib
import hmac
import json
import math
import os
import re
import shutil
import stat
import tempfile
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from importlib import import_module
from pathlib import Path
from typing import Final, cast
from uuid import UUID

import rfc8785
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from nodetrust_contracts import FactQualifiers

JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject = dict[str, JsonValue]

_ADDRESS: Final = re.compile(r"^sha256:[0-9a-f]{64}$")
_SHA256: Final = re.compile(r"^[0-9a-f]{64}$")
_PAYLOAD_DIGEST: Final = re.compile(r"^sha256:[0-9a-f]{64}$")
_SIGNATURE_TEXT: Final = re.compile(r"^[A-Za-z0-9_-]{86}$")
_PUBLIC_KEY_TEXT: Final = re.compile(r"^[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$")
_UUID_TEXT: Final = re.compile(
    r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$"
)
_UUID_V5_TEXT: Final = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
_DOM_TIMESTAMP_TEXT: Final = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)
_MAX_RUN_CONFIG_BYTES: Final = 1_048_576
_MAX_ENVELOPE_BYTES: Final = 64 * 1024
_MAX_PRIVATE_KEY_BYTES: Final = 64 * 1024
_MAX_PAYLOAD_BYTES: Final = 16 * 1024 * 1024
_RUN_CONFIG_HASH_FIELDS: Final = (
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
_CLAIM_QUALIFIER_FIELDS: Final = frozenset(FactQualifiers.model_fields)
_PROTECTED_FIELDS: Final = frozenset(
    {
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
)


class VerificationError(Exception):
    """A typed, payload-safe verification rejection."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class SigningError(Exception):
    """A typed signing or publication failure containing no key material."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _DuplicateJsonKey(Exception):
    pass


@dataclass(frozen=True, slots=True)
class SignedClaimSetReference:
    """The sole value returned across the mechanical signer boundary."""

    artifact_address: str


@dataclass(frozen=True, slots=True)
class _KeyRecord:
    key_id: str
    public_key: bytes
    valid_from: datetime
    valid_to: datetime | None
    state: str


@dataclass(frozen=True, slots=True)
class VerifiedClaimSet:
    """A payload exposed only after every authenticated check succeeds."""

    payload: JsonObject
    signature_verified: bool
    payload_digest_verified: bool
    semantic_digest_verified: bool


def canonicalize_rfc8785(value: JsonValue) -> bytes:
    """Return RFC 8785 JSON Canonicalization Scheme bytes."""
    result: object = rfc8785.dumps(value)
    if not isinstance(result, bytes):  # Defensive against an incompatible library surface.
        raise TypeError("RFC 8785 implementation did not return bytes")
    return result


def _canonical_bytes_match(value: JsonObject, raw: bytes) -> bool:
    try:
        canonical = canonicalize_rfc8785(value)
    except Exception:
        return False
    return hmac.compare_digest(canonical, raw)


def verify_ed25519(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """Verify an Ed25519 signature without raising on attacker-controlled bytes."""
    if not all(isinstance(value, bytes) for value in (public_key, message, signature)):
        return False
    if len(public_key) != 32 or len(signature) != 64:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, message)
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True


class ClaimSetSigner:
    """Lazy file-backed Ed25519 signer with immutable detached publication."""

    __slots__ = ("__artifact_root", "__key", "__key_id", "__private_key_path")

    def __init__(
        self,
        *,
        artifact_root: Path,
        key_id: str,
        private_key_path: Path,
    ) -> None:
        self.__artifact_root = artifact_root
        self.__key_id = key_id
        self.__private_key_path = private_key_path
        self.__key: Ed25519PrivateKey | None = None

    def sign(
        self,
        payload: Mapping[str, object],
        *,
        recorded_from: str,
    ) -> SignedClaimSetReference:
        """Validate, sign, and atomically retain one detached ClaimSet."""

        detached, payload_bytes = _validated_payload_bytes(payload)
        recorded = _signing_timestamp(recorded_from)
        semantic_projection = _semantic_projection(detached)
        try:
            semantic_bytes = canonicalize_rfc8785(semantic_projection)
        except Exception:
            raise SigningError("claimset-payload-invalid") from None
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
            "key_id": self.__key_id,
            "claimset_id": cast(str, detached["claimset_id"]),
            "run_id": cast(str, detached["run_id"]),
            "recorded_from": recorded,
        }
        try:
            _verify_identity_and_reference_closure(detached, protected)
            protected_bytes = canonicalize_rfc8785(protected)
            signature_bytes = self.__private_key().sign(protected_bytes)
        except SigningError:
            raise
        except VerificationError:
            raise SigningError("claimset-payload-invalid") from None
        except Exception:
            raise SigningError("claimset-signing-failed") from None
        signature = base64.urlsafe_b64encode(signature_bytes).rstrip(b"=").decode("ascii")
        envelope: JsonObject = {"protected": protected, "signature": signature}
        try:
            envelope_bytes = canonicalize_rfc8785(envelope)
        except Exception:
            raise SigningError("claimset-signing-failed") from None
        artifact_address = f"sha256:{hashlib.sha256(envelope_bytes).hexdigest()}"
        _publish_claimset(
            root=self.__artifact_root,
            artifact_address=artifact_address,
            envelope_bytes=envelope_bytes,
            payload_bytes=payload_bytes,
        )
        return SignedClaimSetReference(artifact_address=artifact_address)

    def __private_key(self) -> Ed25519PrivateKey:
        if self.__key is not None:
            return self.__key
        try:
            material = _read_private_key(self.__private_key_path)
            loaded = serialization.load_pem_private_key(material, password=None)
            if not isinstance(loaded, Ed25519PrivateKey):
                raise TypeError("configured key is not Ed25519")
        except Exception:
            raise SigningError("claimset-key-load-failed") from None
        self.__key = loaded
        return loaded

    def __repr__(self) -> str:
        state = "loaded" if self.__key is not None else "unloaded"
        return f"ClaimSetSigner(key_state={state!r})"


def create_claimset_signer(
    *,
    artifact_root: Path,
    key_provider: str,
    key_id: str,
    private_key_path: Path,
) -> ClaimSetSigner:
    """Create a network-free signer without reading private key material."""

    if key_provider != "file":
        raise SigningError("claimset-key-provider-unsupported")
    if not isinstance(key_id, str) or not key_id.strip() or len(key_id) > 128:
        raise SigningError("claimset-key-id-invalid")
    if not isinstance(artifact_root, Path) or not isinstance(private_key_path, Path):
        raise SigningError("claimset-signer-path-invalid")
    return ClaimSetSigner(
        artifact_root=artifact_root,
        key_id=key_id,
        private_key_path=private_key_path,
    )


def create_claimset_verifier(
    *,
    artifact_root: Path,
    run_config_path: Path,
    expected_config_hash: str,
) -> ClaimSetVerifier:
    """Create the production verifier from one hash-pinned RunConfig."""

    if not isinstance(artifact_root, Path) or not isinstance(run_config_path, Path):
        raise VerificationError("run-config-path-invalid")
    if not isinstance(expected_config_hash, str) or _SHA256.fullmatch(expected_config_hash) is None:
        raise VerificationError("run-config-expected-hash-invalid")

    raw_config_bytes = _read_run_config(run_config_path)
    raw_config = _strict_json_object(raw_config_bytes, scope="run-config")
    _validate_run_config_contract(raw_config_bytes)
    declared_hash = _verify_run_config_hash(raw_config, expected_config_hash)

    key_manifest = _claimset_key_manifest(raw_config)
    return ClaimSetVerifier(
        artifact_root,
        key_manifest=key_manifest,
        max_envelope_bytes=_MAX_ENVELOPE_BYTES,
        max_payload_bytes=_MAX_PAYLOAD_BYTES,
        signature_verifier=verify_ed25519,
        payload_parser=lambda raw: _strict_json_object(raw, scope="payload"),
        payload_validator=lambda payload: _validate_claimset_payload(
            payload,
            expected_config_hash=declared_hash,
        ),
        semantic_projector=_semantic_projection,
    )


def _validated_payload_bytes(
    payload: Mapping[str, object],
) -> tuple[JsonObject, bytes]:
    try:
        detached_value = _detached_json(payload)
        if not isinstance(detached_value, dict):
            raise TypeError("ClaimSet payload must be an object")
        detached = detached_value
        contract_module = import_module("nodetrust_contracts")
        payload_model = getattr(contract_module, "ClaimSetPayload")
        validator = getattr(payload_model, "model_validate")
        if not callable(validator):
            raise TypeError("generated ClaimSet payload validator is unavailable")
        cast(Callable[[object], object], validator)(detached)
        payload_bytes = canonicalize_rfc8785(detached)
        if len(payload_bytes) < 2 or len(payload_bytes) > _MAX_PAYLOAD_BYTES:
            raise ValueError("ClaimSet payload size is outside the contract")
    except Exception:
        raise SigningError("claimset-payload-invalid") from None
    return detached, payload_bytes


def _detached_json(value: object) -> JsonValue:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite JSON number")
        return value
    if isinstance(value, Mapping):
        detached: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("JSON object keys must be strings")
            detached[key] = _detached_json(item)
        return detached
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_detached_json(item) for item in value]
    raise TypeError("value is not JSON-compatible")


def _semantic_projection(payload: JsonObject) -> JsonObject:
    try:
        claims = _json_object_list(payload.get("claims"), code="claims-invalid")
    except VerificationError:
        raise SigningError("claimset-payload-invalid") from None
    semantic_digests: list[JsonValue] = []
    for claim in claims:
        digest = claim.get("semantic_digest")
        if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
            raise SigningError("claimset-payload-invalid")
        semantic_digests.append(digest)
    return {
        "as_of": payload.get("as_of"),
        "claim_semantic_digests": semantic_digests,
        "producer_config_hash": payload.get("producer_config_hash"),
    }


def _signing_timestamp(value: object) -> str:
    try:
        _timestamp(value, code="recorded-from-invalid")
    except VerificationError:
        raise SigningError("claimset-recorded-from-invalid") from None
    return cast(str, value)


def _read_private_key(path: Path) -> bytes:
    descriptor = -1
    try:
        path_state = os.lstat(path)
        if not stat.S_ISREG(path_state.st_mode):
            raise OSError("private key path is not a regular file")
        flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags)
        opened_state = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened_state.st_mode)
            or opened_state.st_dev != path_state.st_dev
            or opened_state.st_ino != path_state.st_ino
            or opened_state.st_size < 1
            or opened_state.st_size > _MAX_PRIVATE_KEY_BYTES
        ):
            raise OSError("private key file identity is invalid")
        chunks: list[bytes] = []
        remaining = _MAX_PRIVATE_KEY_BYTES + 1
        while remaining:
            chunk = os.read(descriptor, min(remaining, 8192))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        material = b"".join(chunks)
        final_state = os.fstat(descriptor)
        if (
            len(material) != opened_state.st_size
            or len(material) > _MAX_PRIVATE_KEY_BYTES
            or final_state.st_dev != opened_state.st_dev
            or final_state.st_ino != opened_state.st_ino
            or final_state.st_size != opened_state.st_size
            or final_state.st_mtime_ns != opened_state.st_mtime_ns
        ):
            raise OSError("private key changed while loading")
        return material
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _publish_claimset(
    *,
    root: Path,
    artifact_address: str,
    envelope_bytes: bytes,
    payload_bytes: bytes,
) -> None:
    staging: Path | None = None
    try:
        _ensure_directory(root)
        locks = root / ".locks"
        _ensure_directory(locks)
        staging = Path(tempfile.mkdtemp(prefix=".claimset-staging-", dir=root))
        _write_fsynced(staging / "envelope.json", envelope_bytes)
        _write_fsynced(staging / "payload.json", payload_bytes)
        _fsync_signing_directory(staging)

        lock_path = locks / f"{artifact_address.removeprefix('sha256:')}.lock"
        lock_flags = os.O_CREAT | os.O_RDWR
        if hasattr(os, "O_NOFOLLOW"):
            lock_flags |= os.O_NOFOLLOW
        lock_descriptor = os.open(lock_path, lock_flags, 0o600)
        try:
            lock_state = os.fstat(lock_descriptor)
            if not stat.S_ISREG(lock_state.st_mode):
                raise OSError("publication lock is not regular")
            fcntl.flock(lock_descriptor, fcntl.LOCK_EX)
            destination = root / artifact_address
            if os.path.lexists(destination):
                _require_identical_artifact(
                    destination,
                    envelope_bytes=envelope_bytes,
                    payload_bytes=payload_bytes,
                )
            else:
                os.rename(staging, destination)
                staging = None
                _fsync_signing_directory(root)
                _require_identical_artifact(
                    destination,
                    envelope_bytes=envelope_bytes,
                    payload_bytes=payload_bytes,
                )
        finally:
            os.close(lock_descriptor)
    except SigningError:
        raise
    except Exception:
        raise SigningError("claimset-publication-failed") from None
    finally:
        if staging is not None:
            _discard_staging(staging)


def _ensure_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    state = os.lstat(path)
    if not stat.S_ISDIR(state.st_mode) or stat.S_ISLNK(state.st_mode):
        raise OSError("publication directory is invalid")


def _write_fsynced(path: Path, content: bytes) -> None:
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    try:
        view = memoryview(content)
        written = 0
        while written < len(view):
            written += os.write(descriptor, view[written:])
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _require_identical_artifact(
    directory: Path,
    *,
    envelope_bytes: bytes,
    payload_bytes: bytes,
) -> None:
    state = os.lstat(directory)
    if not stat.S_ISDIR(state.st_mode) or stat.S_ISLNK(state.st_mode):
        raise SigningError("claimset-artifact-conflict")
    try:
        names = {entry.name for entry in directory.iterdir()}
    except OSError:
        raise SigningError("claimset-artifact-conflict") from None
    if names != {"envelope.json", "payload.json"}:
        raise SigningError("claimset-artifact-conflict")
    expected = {
        "envelope.json": envelope_bytes,
        "payload.json": payload_bytes,
    }
    for name, content in expected.items():
        if not hmac.compare_digest(_read_exact_file(directory / name, len(content)), content):
            raise SigningError("claimset-artifact-conflict")


def _read_exact_file(path: Path, expected_size: int) -> bytes:
    descriptor = -1
    try:
        flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags)
        initial = os.fstat(descriptor)
        if not stat.S_ISREG(initial.st_mode) or initial.st_size != expected_size:
            raise SigningError("claimset-artifact-conflict")
        chunks: list[bytes] = []
        remaining = expected_size + 1
        while remaining:
            chunk = os.read(descriptor, min(remaining, 64 * 1024))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        content = b"".join(chunks)
        final = os.fstat(descriptor)
        if (
            len(content) != expected_size
            or final.st_dev != initial.st_dev
            or final.st_ino != initial.st_ino
            or final.st_size != initial.st_size
            or final.st_mtime_ns != initial.st_mtime_ns
        ):
            raise SigningError("claimset-artifact-conflict")
        return content
    except SigningError:
        raise
    except OSError:
        raise SigningError("claimset-artifact-conflict") from None
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _fsync_signing_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _discard_staging(staging: Path) -> None:
    try:
        if staging.is_symlink():
            staging.unlink(missing_ok=True)
        elif staging.exists():
            shutil.rmtree(staging)
    except OSError:
        pass


class ClaimSetVerifier:
    """Verify a detached ClaimSet in the ADR-0052 fail-closed order."""

    def __init__(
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
    ) -> None:
        if isinstance(max_envelope_bytes, bool) or max_envelope_bytes <= 0:
            raise ValueError("max_envelope_bytes must be positive")
        if isinstance(max_payload_bytes, bool) or max_payload_bytes <= 0:
            raise ValueError("max_payload_bytes must be positive")
        callbacks = (
            signature_verifier,
            payload_parser,
            payload_validator,
            semantic_projector,
        )
        if not all(callable(callback) for callback in callbacks):
            raise TypeError("verification stages must be callable")
        self._root = Path(root)
        self._keys = _parse_key_manifest(key_manifest)
        self._max_envelope_bytes = max_envelope_bytes
        self._max_payload_bytes = max_payload_bytes
        self._signature_verifier = signature_verifier
        self._payload_parser = payload_parser
        self._payload_validator = payload_validator
        self._semantic_projector = semantic_projector

    def verify(self, artifact_address: str) -> VerifiedClaimSet:
        """Authenticate metadata and bytes before exposing parsed content."""
        artifact_directory = self._artifact_directory(artifact_address)
        envelope_path = self._regular_file(artifact_directory, "envelope.json")
        payload_path = self._regular_file(artifact_directory, "payload.json")
        _enforce_file_bound(envelope_path, self._max_envelope_bytes, "envelope-size-too-large")
        _enforce_file_bound(payload_path, self._max_payload_bytes, "payload-size-too-large")

        envelope_bytes = _read_bounded(
            envelope_path,
            self._max_envelope_bytes,
            code="envelope-size-too-large",
        )
        expected_address = f"sha256:{hashlib.sha256(envelope_bytes).hexdigest()}"
        if not hmac.compare_digest(expected_address, artifact_address):
            raise VerificationError("artifact-address-digest-mismatch")
        envelope = _strict_json_object(envelope_bytes, scope="envelope")
        if not _canonical_bytes_match(envelope, envelope_bytes):
            raise VerificationError("envelope-canonicalization-invalid")
        if set(envelope) != {"protected", "signature"}:
            raise VerificationError("envelope-closed-field-violation")
        protected = _json_object(envelope.get("protected"), code="envelope-protected-invalid")
        if set(protected) != _PROTECTED_FIELDS:
            raise VerificationError("protected-envelope-closed-field-violation")
        self._validate_fixed_protected_fields(protected)

        payload_size = _integer(protected.get("payload_size"), code="payload-size-invalid")
        if payload_size < 2:
            raise VerificationError("payload-size-invalid")
        if payload_size > self._max_payload_bytes:
            raise VerificationError("payload-size-too-large")
        payload_digest = _matching_string(
            protected.get("payload_digest"),
            _PAYLOAD_DIGEST,
            code="payload-digest-invalid",
        )
        semantic_digest = _matching_string(
            protected.get("semantic_digest"),
            _SHA256,
            code="semantic-digest-invalid",
        )
        recorded_from = _timestamp(
            protected.get("recorded_from"),
            code="recorded-from-invalid",
        )
        key_id = _nonblank(protected.get("key_id"), code="key-id-invalid")
        key = self._eligible_key(key_id, recorded_from)
        signature = _decode_signature(envelope.get("signature"))
        signed_bytes = canonicalize_rfc8785(protected)
        try:
            signature_valid = self._signature_verifier(
                key.public_key,
                signed_bytes,
                signature,
            )
        except Exception as error:
            raise VerificationError("signature-verification-failed") from error
        if signature_valid is not True:
            raise VerificationError("signature-invalid")

        payload_bytes = _read_bounded(
            payload_path,
            self._max_payload_bytes,
            code="payload-size-too-large",
        )
        if len(payload_bytes) != payload_size:
            raise VerificationError("payload-size-mismatch")
        actual_payload_digest = f"sha256:{hashlib.sha256(payload_bytes).hexdigest()}"
        if not hmac.compare_digest(actual_payload_digest, payload_digest):
            raise VerificationError("payload-digest-mismatch")

        try:
            payload = self._payload_parser(payload_bytes)
        except Exception as error:
            code = (
                "duplicate-payload-json"
                if "duplicate" in str(error).casefold()
                else "payload-json-invalid"
            )
            raise VerificationError(code) from error
        if not isinstance(payload, dict):
            raise VerificationError("payload-json-not-object")
        if not _canonical_bytes_match(payload, payload_bytes):
            raise VerificationError("payload-canonicalization-invalid")
        try:
            self._payload_validator(payload)
        except VerificationError:
            raise
        except Exception as error:
            raise VerificationError("payload-validation-failed") from error
        _verify_identity_and_reference_closure(payload, protected)
        try:
            semantic_projection = self._semantic_projector(payload)
            semantic_bytes = canonicalize_rfc8785(semantic_projection)
        except Exception as error:
            raise VerificationError("semantic-projection-invalid") from error
        actual_semantic_digest = hashlib.sha256(semantic_bytes).hexdigest()
        if not hmac.compare_digest(actual_semantic_digest, semantic_digest):
            raise VerificationError("semantic-digest-mismatch")

        return VerifiedClaimSet(
            payload=deepcopy(payload),
            signature_verified=True,
            payload_digest_verified=True,
            semantic_digest_verified=True,
        )

    def _artifact_directory(self, artifact_address: object) -> Path:
        if not isinstance(artifact_address, str) or _ADDRESS.fullmatch(artifact_address) is None:
            raise VerificationError("artifact-address-path-invalid")
        if self._root.is_symlink():
            raise VerificationError("mailbox-root-symlink")
        directory = self._root / artifact_address
        try:
            mode = directory.stat(follow_symlinks=False).st_mode
        except OSError as error:
            raise VerificationError("artifact-path-missing") from error
        if stat.S_ISLNK(mode):
            raise VerificationError("artifact-path-symlink")
        if not stat.S_ISDIR(mode):
            raise VerificationError("artifact-path-invalid")
        return directory

    @staticmethod
    def _regular_file(directory: Path, name: str) -> Path:
        path = directory / name
        try:
            mode = path.stat(follow_symlinks=False).st_mode
        except OSError as error:
            raise VerificationError("artifact-file-missing") from error
        if stat.S_ISLNK(mode):
            raise VerificationError("artifact-file-symlink")
        if not stat.S_ISREG(mode):
            raise VerificationError("artifact-file-invalid")
        return path

    @staticmethod
    def _validate_fixed_protected_fields(protected: JsonObject) -> None:
        if protected.get("artifact_type") != "nodetrust.claimset":
            raise VerificationError("artifact-type-invalid")
        if protected.get("schema_version") != 1:
            raise VerificationError("schema-version-unsupported")
        if protected.get("semantic_projection_version") != 1:
            raise VerificationError("semantic-version-unsupported")
        if protected.get("canonicalization") != "RFC8785":
            raise VerificationError("canonicalization-algorithm-invalid")
        if protected.get("digest_algorithm") != "sha-256":
            raise VerificationError("digest-algorithm-invalid")
        if protected.get("signature_algorithm") != "Ed25519":
            raise VerificationError("signature-algorithm-invalid")
        _uuid(protected.get("claimset_id"), code="claimset-id-invalid")
        _uuid(protected.get("run_id"), code="run-id-invalid")

    def _eligible_key(self, key_id: str, recorded_from: datetime) -> _KeyRecord:
        key = self._keys.get(key_id)
        if key is None:
            raise VerificationError("unknown-key")
        if key.state == "revoked":
            raise VerificationError("revoked-key")
        if recorded_from < key.valid_from or (
            key.valid_to is not None and recorded_from >= key.valid_to
        ):
            raise VerificationError("key-outside-validity")
        return key


def _parse_key_manifest(
    manifest: Sequence[Mapping[str, object]],
) -> dict[str, _KeyRecord]:
    if isinstance(manifest, (str, bytes, bytearray)):
        raise TypeError("key_manifest must be a sequence")
    result: dict[str, _KeyRecord] = {}
    for item in manifest:
        if not isinstance(item, Mapping) or set(item) != {
            "key_id",
            "public_key",
            "valid_from",
            "valid_to",
            "state",
        }:
            raise VerificationError("key-manifest-entry-invalid")
        key_id = _nonblank(item.get("key_id"), code="key-id-invalid")
        public_key = item.get("public_key")
        if not isinstance(public_key, bytes) or len(public_key) != 32:
            raise VerificationError("key-public-material-invalid")
        state = item.get("state")
        if state not in {"active", "retired", "revoked"}:
            raise VerificationError("key-state-invalid")
        valid_from = _timestamp(item.get("valid_from"), code="key-valid-from-invalid")
        raw_valid_to = item.get("valid_to")
        valid_to = (
            None if raw_valid_to is None else _timestamp(raw_valid_to, code="key-valid-to-invalid")
        )
        if valid_to is not None and valid_to <= valid_from:
            raise VerificationError("key-validity-interval-invalid")
        if state == "retired" and valid_to is None:
            raise VerificationError("retired-key-validity-invalid")
        if key_id in result:
            raise VerificationError("duplicate-key-id")
        result[key_id] = _KeyRecord(
            key_id=key_id,
            public_key=bytes(public_key),
            valid_from=valid_from,
            valid_to=valid_to,
            state=cast(str, state),
        )
    return result


def _validate_run_config_contract(raw_config: bytes) -> None:
    invalid = False
    try:
        contract_module = import_module("nodetrust_contracts")
        config_model = getattr(contract_module, "RunConfig")
        validator = getattr(config_model, "model_validate_json")
        if not callable(validator):
            raise TypeError("generated RunConfig validator is unavailable")
        cast(Callable[..., object], validator)(raw_config, strict=True)
    except Exception:
        invalid = True
    if invalid:
        raise VerificationError("run-config-invalid")


def _verify_run_config_hash(config: JsonObject, expected_config_hash: str) -> str:
    declared_hash = config.get("config_hash")
    if not isinstance(declared_hash, str) or _SHA256.fullmatch(declared_hash) is None:
        raise VerificationError("run-config-hash-invalid")
    actual_hash = ""
    invalid = False
    try:
        projection = {field: config[field] for field in _RUN_CONFIG_HASH_FIELDS}
        actual_hash = hashlib.sha256(canonicalize_rfc8785(projection)).hexdigest()
    except Exception:
        invalid = True
    if invalid:
        raise VerificationError("run-config-hash-invalid")
    if not hmac.compare_digest(declared_hash, actual_hash):
        raise VerificationError("run-config-hash-mismatch")
    if not hmac.compare_digest(declared_hash, expected_config_hash):
        raise VerificationError("run-config-expected-hash-mismatch")
    return declared_hash


def _read_run_config(path: Path) -> bytes:
    descriptor = -1
    try:
        path_state = os.lstat(path)
        if not stat.S_ISREG(path_state.st_mode) or stat.S_ISLNK(path_state.st_mode):
            raise VerificationError("run-config-path-invalid")
        flags = (
            os.O_RDONLY
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        descriptor = os.open(path, flags)
        initial = os.fstat(descriptor)
        if (
            not stat.S_ISREG(initial.st_mode)
            or initial.st_dev != path_state.st_dev
            or initial.st_ino != path_state.st_ino
        ):
            raise VerificationError("run-config-path-invalid")
        if initial.st_size < 2:
            raise VerificationError("run-config-invalid")
        if initial.st_size > _MAX_RUN_CONFIG_BYTES:
            raise VerificationError("run-config-size-too-large")

        chunks: list[bytes] = []
        remaining = _MAX_RUN_CONFIG_BYTES + 1
        while remaining:
            chunk = os.read(descriptor, min(remaining, 64 * 1024))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        content = b"".join(chunks)
        final = os.fstat(descriptor)
        if len(content) > _MAX_RUN_CONFIG_BYTES:
            raise VerificationError("run-config-size-too-large")
        if (
            len(content) != initial.st_size
            or final.st_dev != initial.st_dev
            or final.st_ino != initial.st_ino
            or final.st_size != initial.st_size
            or final.st_mtime_ns != initial.st_mtime_ns
        ):
            raise VerificationError("run-config-changed-during-read")
        return content
    except VerificationError:
        raise
    except OSError:
        raise VerificationError("run-config-path-invalid") from None
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _claimset_key_manifest(config: JsonObject) -> list[Mapping[str, object]]:
    orchestration = _json_object(
        config.get("orchestration"),
        code="run-config-orchestration-invalid",
    )
    manifest = _json_object(
        orchestration.get("claimset_key_manifest"),
        code="key-manifest-invalid",
    )
    if set(manifest) != {"manifest_version", "keys"}:
        raise VerificationError("key-manifest-invalid")
    if manifest.get("manifest_version") != "1.0.0":
        raise VerificationError("key-manifest-version-invalid")
    raw_keys = manifest.get("keys")
    if not isinstance(raw_keys, list) or not 1 <= len(raw_keys) <= 256:
        raise VerificationError("key-manifest-invalid")

    decoded: list[Mapping[str, object]] = []
    key_ids: list[str] = []
    for raw_key in raw_keys:
        key = _json_object(raw_key, code="key-manifest-entry-invalid")
        if set(key) != {"key_id", "public_key", "valid_from", "valid_to", "state"}:
            raise VerificationError("key-manifest-entry-invalid")
        key_id = _nonblank(key.get("key_id"), code="key-id-invalid")
        public_key = _decode_public_key(key.get("public_key"))
        valid_from = _matching_string(
            key.get("valid_from"),
            _DOM_TIMESTAMP_TEXT,
            code="key-valid-from-timestamp-invalid",
        )
        raw_valid_to = key.get("valid_to")
        valid_to = (
            None
            if raw_valid_to is None
            else _matching_string(
                raw_valid_to,
                _DOM_TIMESTAMP_TEXT,
                code="key-valid-to-timestamp-invalid",
            )
        )
        decoded.append(
            {
                "key_id": key_id,
                "public_key": public_key,
                "valid_from": valid_from,
                "valid_to": valid_to,
                "state": key.get("state"),
            }
        )
        key_ids.append(key_id)
    if key_ids != sorted(key_ids):
        raise VerificationError("key-manifest-order-invalid")
    return decoded


def _decode_public_key(value: JsonValue | None) -> bytes:
    if not isinstance(value, str) or _PUBLIC_KEY_TEXT.fullmatch(value) is None:
        raise VerificationError("key-public-material-invalid")
    try:
        decoded = base64.b64decode(value.encode("ascii") + b"=", altchars=b"-_", validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError):
        raise VerificationError("key-public-material-invalid") from None
    if len(decoded) != 32 or base64.urlsafe_b64encode(decoded).rstrip(b"=").decode() != value:
        raise VerificationError("key-public-material-invalid")
    return decoded


def _validate_claimset_payload(
    payload: JsonObject,
    *,
    expected_config_hash: str,
) -> None:
    invalid = False
    try:
        contract_module = import_module("nodetrust_contracts")
        payload_model = getattr(contract_module, "ClaimSetPayload")
        validator = getattr(payload_model, "model_validate_json")
        if not callable(validator):
            raise TypeError("generated ClaimSetPayload validator is unavailable")
        payload_bytes = canonicalize_rfc8785(payload)
        cast(Callable[..., object], validator)(payload_bytes, strict=True)
    except Exception:
        invalid = True
    if invalid or not _claimset_schema_supplements_hold(payload):
        raise VerificationError("payload-schema-invalid")
    producer_config_hash = payload.get("producer_config_hash")
    if not isinstance(producer_config_hash, str) or not hmac.compare_digest(
        producer_config_hash,
        expected_config_hash,
    ):
        raise VerificationError("producer-config-hash-mismatch")


def validate_claimset_payload(payload: Mapping[str, object], *, expected_config_hash: str) -> None:
    """Apply the verifier's structural rules before publishing an unsigned handoff."""
    _validate_claimset_payload(
        cast(JsonObject, dict(payload)), expected_config_hash=expected_config_hash
    )


def _claimset_schema_supplements_hold(payload: JsonObject) -> bool:
    """Enforce binding constraints not represented by generated Pydantic fields."""

    claims = payload.get("claims")
    evidence = payload.get("evidence")
    document_versions = payload.get("document_versions")
    if (
        not _uuid_text_holds(payload.get("claimset_id"))
        or not _uuid_text_holds(payload.get("run_id"))
        or not isinstance(claims, list)
        or not isinstance(evidence, list)
        or not isinstance(document_versions, list)
    ):
        return False

    for raw_claim in claims:
        if (
            not isinstance(raw_claim, dict)
            or not _uuid_text_holds(raw_claim.get("claim_id"))
            or not _uuid_text_holds(raw_claim.get("run_id"))
        ):
            return False
        for reference_field in ("subject_ref", "object_ref"):
            reference = raw_claim.get(reference_field)
            if not isinstance(reference, dict):
                return False
            for identity_field in ("entity_id", "mention_id"):
                identity = reference.get(identity_field)
                if identity is not None and not _uuid_text_holds(identity):
                    return False
        if "qualifiers" in raw_claim:
            qualifiers = raw_claim["qualifiers"]
            if qualifiers is not None and (
                not isinstance(qualifiers, dict)
                or not set(qualifiers).issubset(_CLAIM_QUALIFIER_FIELDS)
            ):
                return False
        evidence_ids = raw_claim.get("evidence_ids")
        if (
            not isinstance(evidence_ids, list)
            or not all(isinstance(item, str) for item in evidence_ids)
            or len(evidence_ids) != len(set(evidence_ids))
        ):
            return False
        valid_from = raw_claim.get("valid_from")
        unknown_reason = raw_claim.get("date_unknown_reason")
        if (valid_from is None) != isinstance(unknown_reason, str):
            return False

    for raw_evidence in evidence:
        if not isinstance(raw_evidence, dict):
            return False
        evidence_id = raw_evidence.get("evidence_id")
        if not isinstance(evidence_id, str) or _UUID_V5_TEXT.fullmatch(evidence_id) is None:
            return False
        if not _uuid_text_holds(raw_evidence.get("document_version_id")) or not _uuid_text_holds(
            raw_evidence.get("source_id")
        ):
            return False
        fetched_at = raw_evidence.get("fetched_at")
        if not isinstance(fetched_at, str) or _DOM_TIMESTAMP_TEXT.fullmatch(fetched_at) is None:
            return False
        published_at = raw_evidence.get("published_at")
        unknown_reason = raw_evidence.get("published_at_unknown_reason")
        if published_at is None:
            if not isinstance(unknown_reason, str):
                return False
        elif (
            not isinstance(published_at, str)
            or _DOM_TIMESTAMP_TEXT.fullmatch(published_at) is None
            or unknown_reason is not None
        ):
            return False
        retrieval_context = raw_evidence.get("retrieval_context")
        if not isinstance(retrieval_context, dict):
            return False
        world_clock_as_of = retrieval_context.get("world_clock_as_of")
        if (
            not isinstance(world_clock_as_of, str)
            or _DOM_TIMESTAMP_TEXT.fullmatch(world_clock_as_of) is None
        ):
            return False
        request_id = retrieval_context.get("request_id")
        if not _uuid_text_holds(request_id):
            return False
        start_offset = raw_evidence.get("start_offset")
        end_offset = raw_evidence.get("end_offset")
        if (
            isinstance(start_offset, bool)
            or not isinstance(start_offset, int)
            or isinstance(end_offset, bool)
            or not isinstance(end_offset, int)
            or end_offset <= start_offset
        ):
            return False
    for raw_document in document_versions:
        if not isinstance(raw_document, dict) or not _uuid_text_holds(
            raw_document.get("document_version_id")
        ):
            return False
    return True


def _uuid_text_holds(value: object) -> bool:
    return isinstance(value, str) and _UUID_TEXT.fullmatch(value) is not None


def _strict_json_object(raw: bytes, *, scope: str) -> JsonObject:
    def object_pairs(pairs: list[tuple[str, JsonValue]]) -> JsonObject:
        parsed: JsonObject = {}
        for key, value in pairs:
            if key in parsed:
                raise _DuplicateJsonKey
            parsed[key] = value
        return parsed

    def reject_constant(_value: str) -> JsonValue:
        raise ValueError

    decoded: object = None
    rejection_code: str | None = None
    try:
        decoded = json.loads(
            raw,
            object_pairs_hook=object_pairs,
            parse_constant=reject_constant,
        )
    except _DuplicateJsonKey:
        rejection_code = f"duplicate-{scope}-key"
    except (UnicodeError, json.JSONDecodeError, ValueError):
        rejection_code = f"{scope}-json-invalid"
    if rejection_code is not None:
        raise VerificationError(rejection_code)
    if not isinstance(decoded, dict):
        raise VerificationError(f"{scope}-json-not-object")
    return cast(JsonObject, decoded)


def _verify_identity_and_reference_closure(
    payload: JsonObject,
    protected: JsonObject,
) -> None:
    if payload.get("claimset_id") != protected.get("claimset_id"):
        raise VerificationError("claimset-identity-mismatch")
    if payload.get("run_id") != protected.get("run_id"):
        raise VerificationError("run-identity-mismatch")
    claims = _json_object_list(payload.get("claims"), code="claims-invalid")
    evidence = _json_object_list(payload.get("evidence"), code="evidence-invalid")
    documents = _json_object_list(
        payload.get("document_versions"),
        code="document-references-invalid",
    )
    run_id = payload.get("run_id")
    if any(claim.get("run_id") != run_id for claim in claims):
        raise VerificationError("claim-run-identity-mismatch")

    _unique_string_identities(claims, "claim_id", code="claim-id-invalid")
    evidence_ids = _unique_string_identities(evidence, "evidence_id", code="evidence-id-invalid")
    document_ids = _unique_string_identities(
        documents,
        "document_version_id",
        code="document-version-id-invalid",
    )
    referenced_evidence: set[str] = set()
    for claim in claims:
        values = claim.get("evidence_ids")
        if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
            raise VerificationError("claim-evidence-references-invalid")
        referenced_evidence.update(cast(list[str], values))
    referenced_documents = {
        cast(str, item.get("document_version_id"))
        for item in evidence
        if isinstance(item.get("document_version_id"), str)
    }
    if referenced_evidence != evidence_ids:
        raise VerificationError("claim-evidence-reference-closure")
    if referenced_documents != document_ids:
        raise VerificationError("evidence-document-reference-closure")


def _unique_string_identities(
    records: Sequence[JsonObject],
    field: str,
    *,
    code: str,
) -> set[str]:
    values: list[str] = []
    for record in records:
        value = record.get(field)
        if not isinstance(value, str):
            raise VerificationError(code)
        values.append(value)
    if len(values) != len(set(values)):
        raise VerificationError(code)
    return set(values)


def _json_object_list(value: JsonValue | None, *, code: str) -> list[JsonObject]:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise VerificationError(code)
    return cast(list[JsonObject], value)


def _json_object(value: JsonValue | None, *, code: str) -> JsonObject:
    if not isinstance(value, dict):
        raise VerificationError(code)
    return value


def _read_bounded(path: Path, maximum: int, *, code: str) -> bytes:
    try:
        with path.open("rb") as source:
            content = source.read(maximum + 1)
    except OSError as error:
        raise VerificationError("artifact-read-failed") from error
    if len(content) > maximum:
        raise VerificationError(code)
    return content


def _enforce_file_bound(path: Path, maximum: int, code: str) -> None:
    try:
        size = path.stat(follow_symlinks=False).st_size
    except OSError as error:
        raise VerificationError("artifact-stat-failed") from error
    if size > maximum:
        raise VerificationError(code)


def _decode_signature(value: JsonValue | None) -> bytes:
    if not isinstance(value, str) or _SIGNATURE_TEXT.fullmatch(value) is None:
        raise VerificationError("signature-encoding-invalid")
    try:
        decoded = base64.b64decode(value.encode("ascii") + b"==", altchars=b"-_", validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError) as error:
        raise VerificationError("signature-encoding-invalid") from error
    if len(decoded) != 64 or base64.urlsafe_b64encode(decoded).rstrip(b"=").decode() != value:
        raise VerificationError("signature-encoding-invalid")
    return decoded


def _integer(value: JsonValue | None, *, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise VerificationError(code)
    return value


def _matching_string(value: JsonValue | None, pattern: re.Pattern[str], *, code: str) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise VerificationError(code)
    return value


def _nonblank(value: object, *, code: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise VerificationError(code)
    return value


def _uuid(value: JsonValue | None, *, code: str) -> str:
    if not isinstance(value, str):
        raise VerificationError(code)
    try:
        parsed = UUID(value)
    except ValueError as error:
        raise VerificationError(code) from error
    if str(parsed) != value:
        raise VerificationError(code)
    return value


def _timestamp(value: object, *, code: str) -> datetime:
    if not isinstance(value, str) or _DOM_TIMESTAMP_TEXT.fullmatch(value) is None:
        raise VerificationError(code)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise VerificationError(code) from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise VerificationError(code)
    return parsed
