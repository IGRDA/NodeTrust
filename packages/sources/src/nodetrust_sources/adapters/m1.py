"""Thin M1 adapters composed around the shared Source boundary."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from uuid import NAMESPACE_URL, UUID, uuid5

from ..policy import ClockBoundary, admit_source
from ..port import SourceRefusal, SourceRefusalReason

Retrieve = Callable[[Mapping[str, object]], Mapping[str, object]]
Preserve = Callable[[str, bytes], str]
AcquireRateLimit = Callable[[str], bool]

M1_ADAPTER_IDS = frozenset({"synthetic", "gleif", "web-fetch", "web-search"})


def _required_string(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SourceRefusal(SourceRefusalReason.INVALID_RESPONSE, f"{label} must be nonblank")
    return value


def _optional_string(value: object, *, label: str) -> str | None:
    if value is None:
        return None
    return _required_string(value, label=label)


def _request_digest(request: Mapping[str, object]) -> str:
    try:
        canonical = json.dumps(
            dict(request),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise SourceRefusal(
            SourceRefusalReason.INVALID_RESPONSE,
            "Source request must be canonically JSON-serializable",
        ) from error
    return f"sha256:{sha256(canonical).hexdigest()}"


@dataclass(slots=True)
class DelegatingM1Source:
    """One deep boundary; adapter-specific retrieval remains an injected thin callable."""

    adapter_id: str
    source: Mapping[str, object]
    retrieve: Retrieve
    preserve: Preserve
    acquire_rate_limit: AcquireRateLimit

    def fetch(
        self,
        request: Mapping[str, object],
        world_clock: Mapping[str, object],
    ) -> object:
        clock = ClockBoundary.from_mapping(world_clock)
        admission = admit_source(self.source, adapter_id=self.adapter_id, clock=clock)
        if not self.acquire_rate_limit(admission.source_id):
            raise SourceRefusal(
                SourceRefusalReason.RATE_LIMITED,
                "per-source rate limit did not grant a permit",
            )

        retrieved = self.retrieve(request)
        if not isinstance(retrieved, Mapping):
            raise SourceRefusal(
                SourceRefusalReason.INVALID_RESPONSE,
                "adapter retrieval must return a document mapping",
            )
        raw = retrieved
        content = raw.get("content")
        if not isinstance(content, bytes) or not content:
            raise SourceRefusal(
                SourceRefusalReason.INVALID_RESPONSE,
                "adapter content must be nonempty bytes",
            )

        clock.require_available(raw.get("published_at"))
        content_digest = f"sha256:{sha256(content).hexdigest()}"
        blob_ref = self.preserve(content_digest, content)
        if blob_ref != f"blob:{content_digest}":
            raise SourceRefusal(
                SourceRefusalReason.INVALID_RESPONSE,
                "blob preservation returned a noncanonical content address",
            )

        document_id = _required_string(raw.get("document_id"), label="document_id")
        try:
            UUID(document_id)
        except ValueError as error:
            raise SourceRefusal(
                SourceRefusalReason.INVALID_RESPONSE,
                "document_id must be a UUID",
            ) from error
        request_id = _required_string(request.get("request_id"), label="request.request_id")
        try:
            UUID(request_id)
        except ValueError as error:
            raise SourceRefusal(
                SourceRefusalReason.INVALID_RESPONSE,
                "request.request_id must be a UUID",
            ) from error

        published_at = _optional_string(raw.get("published_at"), label="published_at")
        published_unknown = _optional_string(
            raw.get("published_at_unknown_reason"),
            label="published_at_unknown_reason",
        )
        if (published_at is None) == (published_unknown is None):
            raise SourceRefusal(
                SourceRefusalReason.INVALID_RESPONSE,
                "exactly one of published_at and its unknown reason must be present",
            )
        valid_from = _optional_string(raw.get("valid_from"), label="valid_from")
        valid_from_unknown = _optional_string(
            raw.get("valid_from_unknown_reason"),
            label="valid_from_unknown_reason",
        )
        if valid_from is None and valid_from_unknown is None:
            valid_from_unknown = "source did not supply an effective start"
        if valid_from is not None:
            valid_from_unknown = None

        locator = _required_string(raw.get("locator"), label="locator")
        document: dict[str, object] = {
            "document_id": document_id,
            "source_id": admission.source_id,
            "content_digest": content_digest,
            "blob_ref": blob_ref,
            "retrieval_context": {
                "request_id": request_id,
                "request_digest": _request_digest(request),
                "mode": clock.mode,
                "world_clock_as_of": clock.serialized_as_of,
                "locator": locator,
                "adapter_id": admission.adapter_id,
                "adapter_version": admission.adapter_version,
                "ingress_port": "Source",
            },
            "published_at": published_at,
            "published_at_unknown_reason": published_unknown,
            "fetched_at": clock.serialized_as_of,
            "valid_from": valid_from,
            "valid_to": _optional_string(raw.get("valid_to"), label="valid_to"),
            "valid_from_unknown_reason": valid_from_unknown,
            "recorded_from": clock.serialized_as_of,
            "recorded_to": None,
            "media_type": _required_string(raw.get("media_type"), label="media_type"),
            "charset": _optional_string(raw.get("charset"), label="charset"),
            "byte_size": len(content),
            "parser_version": _required_string(
                raw.get("parser_version"),
                label="parser_version",
            ),
            "integrity": {
                "algorithm": "sha-256",
                "verified_content_digest": content_digest,
                "verified_at": clock.serialized_as_of,
                "verifier_id": "nodetrust-source-port/1.0.0",
            },
        }
        # A retained version includes its source policy and retrieval provenance. Re-fetching
        # unchanged bytes must not reuse an ID with a different immutable database record.
        # Replaying the same capture remains deterministic; the blob still deduplicates bytes.
        document["document_version_id"] = str(
            uuid5(
                NAMESPACE_URL,
                "https://nodetrust.local/document-capture/v2/" + _request_digest(document),
            )
        )
        return document


def create_m1_source(
    *,
    adapter_id: str,
    source: Mapping[str, object],
    retrieve: Retrieve,
    preserve: Preserve,
    acquire_rate_limit: AcquireRateLimit,
) -> DelegatingM1Source:
    if adapter_id not in M1_ADAPTER_IDS:
        raise ValueError(f"unsupported M1 source adapter: {adapter_id!r}")
    return DelegatingM1Source(
        adapter_id=adapter_id,
        source=deepcopy(dict(source)),
        retrieve=retrieve,
        preserve=preserve,
        acquire_rate_limit=acquire_rate_limit,
    )
