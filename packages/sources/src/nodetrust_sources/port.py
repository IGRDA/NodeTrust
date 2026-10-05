"""Structural Source port and typed refusal boundary."""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from typing import Protocol


class SourceRefusalReason(str, Enum):
    """Closed mechanical reasons for refusing Source publication."""

    LICENCE_RETENTION = "licence_retention"
    ROBOTS_DISALLOWED = "robots_disallowed"
    RATE_LIMITED = "rate_limited"
    PUBLISHED_AFTER_AS_OF = "published_after_as_of"
    UNDATED_REPLAY = "undated_replay"
    SOURCE_INELIGIBLE = "source_ineligible"
    DISCOVERY_MUST_BE_LEAD_ONLY = "discovery_must_be_lead_only"
    INVALID_RESPONSE = "invalid_response"
    RESPONSE_TOO_LARGE = "response_too_large"
    TRANSPORT_FAILURE = "transport_failure"


class SourceRefusal(Exception):
    """A fail-closed Source outcome with an actionable, machine-readable reason."""

    def __init__(self, reason: SourceRefusalReason, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


class Source(Protocol):
    """The one document-ingress port from ARC-002."""

    def fetch(
        self,
        request: Mapping[str, object],
        world_clock: Mapping[str, object],
    ) -> object: ...
