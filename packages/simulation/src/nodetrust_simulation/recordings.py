"""Descriptor-bounded loading of immutable exact replay recordings."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from types import MappingProxyType
from typing import cast

_MANIFEST_NAME = "manifest.json"
_SHA256_PREFIX = "sha256:"
_HEX_DIGEST_LENGTH = 64


@dataclass(frozen=True, slots=True)
class ExactRecordingSet:
    """Read-only in-memory capability for an already verified recording set."""

    _responses: Mapping[str, bytes]

    @classmethod
    def from_verified(cls, responses: Mapping[str, bytes]) -> ExactRecordingSet:
        """Copy verified bytes into an immutable lookup."""

        return cls(MappingProxyType(dict(responses)))

    def get_exact(self, request_hash: str) -> bytes | None:
        """Return the exact retained response, without any fallback capability."""

        return self._responses.get(request_hash)


def read_bounded_regular_file(
    *,
    root: Path,
    relative_path: str,
    max_file_bytes: int,
) -> bytes:
    """Read one caller-authorized relative regular file without following symlinks."""

    _validate_limit(max_file_bytes)
    with _directory_fd(root) as root_fd:
        return _read_at(
            root_fd=root_fd,
            relative_path=relative_path,
            max_file_bytes=max_file_bytes,
        )


def load_exact_recordings(
    *,
    root: Path,
    expected_set_digest: str,
    expected_request_hashes: Sequence[str],
    max_file_bytes: int,
) -> ExactRecordingSet:
    """Load one closed manifest and its present, hash-verified responses."""

    _validate_limit(max_file_bytes)
    expected_hashes = tuple(expected_request_hashes)
    if len(expected_hashes) != len(set(expected_hashes)):
        raise ValueError("replay request hashes must be unique")
    for request_hash in expected_hashes:
        _recording_name(request_hash)

    with _directory_fd(root) as root_fd:
        entries = set(os.listdir(root_fd))
        if _MANIFEST_NAME not in entries:
            raise ValueError("the exact recording manifest is missing")
        manifest_bytes = _read_at(
            root_fd=root_fd,
            relative_path=_MANIFEST_NAME,
            max_file_bytes=max_file_bytes,
        )
        if hashlib.sha256(_canonical_json(manifest_bytes)).hexdigest() != expected_set_digest:
            raise ValueError("recording_set_digest does not match the exact manifest")

        declared = _parse_manifest(manifest_bytes)
        if set(declared) != set(expected_hashes):
            raise ValueError("the recording manifest does not match the exact request set")

        allowed_entries = {_MANIFEST_NAME}
        allowed_entries.update(_recording_name(request_hash) for request_hash in declared)
        unexpected = entries - allowed_entries
        if unexpected:
            raise ValueError("the recording directory contains undeclared entries")

        responses: dict[str, bytes] = {}
        for request_hash, response_digest in declared.items():
            filename = _recording_name(request_hash)
            if filename not in entries:
                continue
            response = _read_at(
                root_fd=root_fd,
                relative_path=filename,
                max_file_bytes=max_file_bytes,
            )
            if hashlib.sha256(response).hexdigest() != response_digest:
                raise ValueError(f"retained response {request_hash!r} failed its digest")
            responses[request_hash] = response

    return ExactRecordingSet.from_verified(responses)


@contextmanager
def _directory_fd(root: Path) -> Iterator[int]:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
    descriptor = os.open(root, flags)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISDIR(metadata.st_mode):
            raise ValueError("an authorized artifact root must be a directory")
        yield descriptor
    finally:
        os.close(descriptor)


def _read_at(*, root_fd: int, relative_path: str, max_file_bytes: int) -> bytes:
    parts = _relative_parts(relative_path)
    directory_fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            next_fd = os.open(
                part,
                os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
                dir_fd=directory_fd,
            )
            os.close(directory_fd)
            directory_fd = next_fd

        file_fd = os.open(
            parts[-1],
            os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=directory_fd,
        )
        try:
            metadata = os.fstat(file_fd)
            if not stat.S_ISREG(metadata.st_mode):
                raise ValueError(f"artifact {relative_path!r} is not a regular file")
            if metadata.st_size > max_file_bytes:
                raise ValueError(f"artifact {relative_path!r} exceeds the configured bound")
            chunks: list[bytes] = []
            remaining = max_file_bytes + 1
            while remaining:
                chunk = os.read(file_fd, min(remaining, 64 * 1024))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            value = b"".join(chunks)
            if len(value) > max_file_bytes:
                raise ValueError(f"artifact {relative_path!r} exceeds the configured bound")
            return value
        finally:
            os.close(file_fd)
    finally:
        os.close(directory_fd)


def _relative_parts(relative_path: str) -> tuple[str, ...]:
    if not isinstance(relative_path, str) or not relative_path:
        raise ValueError("artifact paths must be non-empty relative strings")
    if relative_path.startswith("/"):
        raise ValueError("artifact paths must be relative to their authorized root")
    parts = tuple(relative_path.split("/"))
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("artifact paths may not traverse their authorized root")
    if any("\x00" in part for part in parts):
        raise ValueError("artifact paths may not contain NUL bytes")
    return parts


def _validate_limit(max_file_bytes: int) -> None:
    if (
        not isinstance(max_file_bytes, int)
        or isinstance(max_file_bytes, bool)
        or max_file_bytes < 1
    ):
        raise ValueError("max_file_bytes must be a positive integer")


def _parse_manifest(value: bytes) -> Mapping[str, str]:
    decoded = _decode_json(value, "recording manifest")
    manifest = _mapping(decoded, "recording manifest")
    if set(manifest) != {"schema_version", "recordings"}:
        raise ValueError("the recording manifest must be a closed object")
    if manifest["schema_version"] != "1.0.0":
        raise ValueError("the recording manifest schema version is unsupported")
    raw_recordings = manifest["recordings"]
    if not isinstance(raw_recordings, list) or len(raw_recordings) > 10_000:
        raise ValueError("recordings must be a bounded array")

    declared: dict[str, str] = {}
    for index, raw_entry in enumerate(cast(list[object], raw_recordings)):
        entry = _mapping(raw_entry, f"recordings[{index}]")
        if set(entry) != {"request_hash", "response_sha256"}:
            raise ValueError("every manifest recording must be a closed object")
        request_hash = entry["request_hash"]
        response_digest = entry["response_sha256"]
        if not isinstance(request_hash, str) or not isinstance(response_digest, str):
            raise ValueError("recording identities must be strings")
        _recording_name(request_hash)
        if not _is_hex_digest(response_digest):
            raise ValueError("response_sha256 must be a lowercase SHA-256 digest")
        if request_hash in declared:
            raise ValueError("recording request hashes must be unique")
        declared[request_hash] = response_digest
    return MappingProxyType(declared)


def _canonical_json(value: bytes) -> bytes:
    decoded = _decode_json(value, "recording manifest")
    public = import_module("nodetrust_orchestration")
    canonicalize = cast(Callable[[object], object], getattr(public, "canonicalize_rfc8785"))
    canonical = canonicalize(decoded)
    if not isinstance(canonical, bytes):
        raise ValueError("the RFC 8785 canonicalizer did not return bytes")
    return canonical


def _decode_json(value: bytes, field: str) -> object:
    try:
        return json.loads(value, object_pairs_hook=_closed_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"{field} must be duplicate-free UTF-8 JSON") from error


def _closed_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _mapping(value: object, field: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{field} must be an object")
    return cast(Mapping[str, object], value)


def _recording_name(request_hash: str) -> str:
    if not request_hash.startswith(_SHA256_PREFIX):
        raise ValueError("request_hash must use the sha256 identity scheme")
    digest = request_hash.removeprefix(_SHA256_PREFIX)
    if not _is_hex_digest(digest):
        raise ValueError("request_hash must contain a lowercase SHA-256 digest")
    return digest


def _is_hex_digest(value: str) -> bool:
    return len(value) == _HEX_DIGEST_LENGTH and all(
        character in "0123456789abcdef" for character in value
    )


__all__ = ["ExactRecordingSet", "load_exact_recordings", "read_bounded_regular_file"]
