"""Atomic content-addressed preservation for immutable source bytes."""

from __future__ import annotations

import os
import re
import stat
import tempfile
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path

_BLOB_REF_PATTERN = re.compile(r"blob:sha256:[0-9a-f]{64}\Z")
_CONTENT_DIGEST_PATTERN = re.compile(r"sha256:[0-9a-f]{64}\Z")
_DIRECTORY_OPEN_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_BLOB_OPEN_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
_READ_CHUNK_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class ContentAddressedBlobStore:
    """Preserve exact bytes below a private root and expose logical blob references."""

    root: Path

    def preserve(self, content_digest: str, content: bytes) -> str:
        if not isinstance(content, bytes):
            raise TypeError("content must be bytes")
        expected = f"sha256:{sha256(content).hexdigest()}"
        if content_digest != expected:
            raise ValueError("content digest does not match the supplied bytes")

        digest_hex = content_digest.removeprefix("sha256:")
        destination = self.root / "sha256" / digest_hex[:2] / digest_hex
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            if destination.read_bytes() != content:
                raise ValueError("immutable content address already contains different bytes")
            return f"blob:{content_digest}"

        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{digest_hex}.",
            dir=destination.parent,
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, destination)
            _fsync_directory(destination.parent)
            if destination.read_bytes() != content:
                raise ValueError("published blob failed verified read-back")
        finally:
            temporary.unlink(missing_ok=True)
        return f"blob:{content_digest}"

    def read(self, blob_ref: str) -> bytes:
        prefix = "blob:sha256:"
        if not blob_ref.startswith(prefix) or len(blob_ref) != len(prefix) + 64:
            raise ValueError("invalid blob reference")
        digest_hex = blob_ref.removeprefix(prefix)
        path = self.root / "sha256" / digest_hex[:2] / digest_hex
        content = path.read_bytes()
        if sha256(content).hexdigest() != digest_hex:
            raise ValueError("retained blob failed digest verification")
        return content


class _VerifiedBlobReader:
    """A pathless, read-only capability bound to one retained-blob root."""

    __slots__ = ("_max_bytes", "_root_fd")

    def __init__(self, root_fd: int, max_bytes: int) -> None:
        self._root_fd = root_fd
        self._max_bytes = max_bytes

    def __repr__(self) -> str:
        return "<VerifiedBlobReader read-only>"

    def __del__(self) -> None:
        root_fd = getattr(self, "_root_fd", -1)
        if root_fd < 0:
            return
        try:
            os.close(root_fd)
        except OSError:
            pass
        self._root_fd = -1

    def read(self, blob_ref: str, *, expected_digest: str) -> bytes:
        """Return verified bytes only when both content addresses agree."""
        digest_hex = _validate_content_addresses(blob_ref, expected_digest)

        algorithm_fd = _open_retained_component(
            "sha256",
            parent_fd=self._root_fd,
            directory=True,
        )
        try:
            prefix_fd = _open_retained_component(
                digest_hex[:2],
                parent_fd=algorithm_fd,
                directory=True,
            )
            try:
                blob_fd = _open_retained_component(
                    digest_hex,
                    parent_fd=prefix_fd,
                    directory=False,
                )
                try:
                    return _read_verified_blob(
                        blob_fd,
                        expected_digest=expected_digest,
                        max_bytes=self._max_bytes,
                    )
                finally:
                    os.close(blob_fd)
            finally:
                os.close(prefix_fd)
        finally:
            os.close(algorithm_fd)


def create_verified_blob_reader(root: Path, *, max_bytes: int) -> _VerifiedBlobReader:
    """Create a bounded retained-byte reader without exposing path or write access."""
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("retained blob byte limit must be a positive integer")

    try:
        root_fd = os.open(root, _DIRECTORY_OPEN_FLAGS)
    except (OSError, TypeError):
        raise ValueError("retained blob root is unavailable") from None
    return _VerifiedBlobReader(root_fd, max_bytes)


def _validate_content_addresses(blob_ref: str, expected_digest: str) -> str:
    if not isinstance(blob_ref, str) or _BLOB_REF_PATTERN.fullmatch(blob_ref) is None:
        raise ValueError("invalid retained blob reference")
    if (
        not isinstance(expected_digest, str)
        or _CONTENT_DIGEST_PATTERN.fullmatch(expected_digest) is None
    ):
        raise ValueError("invalid expected content digest")
    if not compare_digest(blob_ref.removeprefix("blob:"), expected_digest):
        raise ValueError("retained blob addresses do not match")
    return expected_digest.removeprefix("sha256:")


def _open_retained_component(
    component: str,
    *,
    parent_fd: int,
    directory: bool,
) -> int:
    flags = _DIRECTORY_OPEN_FLAGS if directory else _BLOB_OPEN_FLAGS
    try:
        return os.open(component, flags, dir_fd=parent_fd)
    except OSError:
        raise ValueError("retained blob is unavailable") from None


def _read_verified_blob(
    blob_fd: int,
    *,
    expected_digest: str,
    max_bytes: int,
) -> bytes:
    try:
        before = os.fstat(blob_fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("retained blob is not a regular file")
        if before.st_size > max_bytes:
            raise ValueError("retained blob exceeds the configured byte limit")

        payload = bytearray()
        while True:
            chunk = os.read(
                blob_fd,
                min(_READ_CHUNK_BYTES, max_bytes - len(payload) + 1),
            )
            if not chunk:
                break
            payload.extend(chunk)
            if len(payload) > max_bytes:
                raise ValueError("retained blob exceeds the configured byte limit")

        after = os.fstat(blob_fd)
    except OSError:
        raise ValueError("retained blob could not be verified") from None

    if _file_identity(before) != _file_identity(after):
        raise ValueError("retained blob changed during verified read")

    actual_digest = f"sha256:{sha256(payload).hexdigest()}"
    if not compare_digest(actual_digest, expected_digest):
        raise ValueError("retained blob failed digest verification")
    return bytes(payload)


def _file_identity(metadata: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _fsync_directory(directory: Path) -> None:
    """Make the published directory entry durable before acknowledging it."""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    descriptor = os.open(directory, flags)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
