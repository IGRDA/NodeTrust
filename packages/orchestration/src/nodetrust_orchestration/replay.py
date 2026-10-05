"""Exact local replay lookup with no live fallback seam."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from copy import deepcopy
from typing import Final

from .signing import JsonValue, canonicalize_rfc8785

_REQUEST_HASH: Final = re.compile(r"^sha256:[0-9a-f]{64}$")


class ReplayError(Exception):
    """A typed replay miss or invalid request identity."""

    def __init__(self, code: str, *, request_hash: str | None = None) -> None:
        self.code = code
        self.request_hash = request_hash
        super().__init__(code)


class ReplayLookup:
    """Read immutable recordings by exact canonical request hash."""

    def __init__(self, *, recordings: Mapping[str, bytes]) -> None:
        if not isinstance(recordings, Mapping):
            raise TypeError("recordings must be a mapping")
        copied: dict[str, bytes] = {}
        for request_hash, recording in recordings.items():
            _validate_request_hash(request_hash)
            if not isinstance(recording, bytes):
                raise TypeError("recording values must be bytes")
            copied[request_hash] = bytes(recording)
        self._recordings = copied

    def get(self, request_hash: str) -> bytes:
        """Return exact retained bytes or an explicit incomplete replay outcome."""
        _validate_request_hash(request_hash)
        try:
            return self._recordings[request_hash]
        except KeyError as error:
            raise ReplayError("recording-miss", request_hash=request_hash) from error


def canonical_request_hash(request: JsonValue) -> str:
    """Address a detached request by SHA-256 of its RFC 8785 bytes."""
    detached = deepcopy(request)
    digest = hashlib.sha256(canonicalize_rfc8785(detached)).hexdigest()
    return f"sha256:{digest}"


def _validate_request_hash(request_hash: object) -> None:
    if not isinstance(request_hash, str) or _REQUEST_HASH.fullmatch(request_hash) is None:
        raise ReplayError("request-hash-invalid")
