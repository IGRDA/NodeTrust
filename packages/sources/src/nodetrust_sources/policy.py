"""Mechanical source-registry admission rules shared by every adapter."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from .port import SourceRefusal, SourceRefusalReason


def _mapping(value: object, *, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise SourceRefusal(SourceRefusalReason.SOURCE_INELIGIBLE, f"{label} must be an object")
    return cast(Mapping[str, object], value)


def _string(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            f"{label} must be a nonblank string",
        )
    return value


def _instant(value: object, *, label: str) -> datetime:
    raw = _string(value, label=label)
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as error:
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            f"{label} must be an RFC 3339 instant",
        ) from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            f"{label} must be timezone-aware",
        )
    return parsed.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class ClockBoundary:
    mode: str
    as_of: datetime
    serialized_as_of: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> ClockBoundary:
        mode = _string(value.get("mode"), label="world_clock.mode")
        if mode not in {"live", "replay", "synthetic"}:
            raise SourceRefusal(
                SourceRefusalReason.SOURCE_INELIGIBLE,
                f"unsupported world_clock.mode {mode!r}",
            )
        serialized_as_of = _string(value.get("as_of"), label="world_clock.as_of")
        return cls(
            mode=mode,
            as_of=_instant(serialized_as_of, label="world_clock.as_of"),
            serialized_as_of=serialized_as_of,
        )

    def require_available(self, published_at: object) -> None:
        if published_at is None:
            if self.mode == "replay":
                raise SourceRefusal(
                    SourceRefusalReason.UNDATED_REPLAY,
                    "undated publication cannot be proven available during replay",
                )
            return
        published = _instant(published_at, label="published_at")
        if published > self.as_of:
            raise SourceRefusal(
                SourceRefusalReason.PUBLISHED_AFTER_AS_OF,
                "published_at is after the injected WorldClock as-of boundary",
            )


@dataclass(frozen=True, slots=True)
class SourceAdmission:
    source_id: str
    adapter_id: str
    adapter_version: str
    producer_use: str


def admit_source(
    source: Mapping[str, object],
    *,
    adapter_id: str,
    clock: ClockBoundary,
    deletion_capability: Mapping[str, object] | None = None,
) -> SourceAdmission:
    """Validate the policy fields that can admit or reject retrieval."""

    if adapter_id == "synthetic" and clock.mode == "live":
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            "Synthetic fixtures are unavailable in live research",
        )

    try:
        source_id = str(UUID(_string(source.get("source_id"), label="source.source_id")))
    except ValueError as error:
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            "source.source_id must be a UUID",
        ) from error

    adapter = _mapping(source.get("adapter"), label="source.adapter")
    configured_adapter_id = _string(adapter.get("adapter_id"), label="adapter.adapter_id")
    adapter_version = _string(adapter.get("adapter_version"), label="adapter.adapter_version")
    if configured_adapter_id != adapter_id:
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            "requested adapter does not match the versioned Source registry entry",
        )

    legal = _mapping(source.get("legal"), label="source.legal")
    licence = _mapping(legal.get("licence"), label="source.legal.licence")
    required_licence_fields = ("identifier", "terms_url", "redistribution")
    retention = licence.get("retention")
    restrictive_retention = retention != "project_lifetime"
    deletion_verified = deletion_capability is not None and all(
        deletion_capability.get(flag) is True
        for flag in (
            "ctr_027_active",
            "inv_102_verified",
            "deletion_workflow_verified",
        )
    )
    if (
        licence.get("state") != "known"
        or (restrictive_retention and not deletion_verified)
        or any(
            not isinstance(licence.get(field), str) or not cast(str, licence.get(field)).strip()
            for field in required_licence_fields
        )
    ):
        raise SourceRefusal(
            SourceRefusalReason.LICENCE_RETENTION,
            "licence retention is a coverage limitation until a verified CTR-027/INV-102 "
            "deletion capability exists; obtain a project-lifetime licence or use an alternative source",
        )
    robots = _mapping(legal.get("robots"), label="source.legal.robots")
    if robots.get("state") != "respected":
        raise SourceRefusal(
            SourceRefusalReason.ROBOTS_DISALLOWED,
            "robots policy disallows retrieval",
        )
    access = _mapping(legal.get("access"), label="source.legal.access")
    terms = _mapping(legal.get("terms"), label="source.legal.terms")
    if (
        access.get("classification") != "public"
        or access.get("content_login_required") is not False
        or terms.get("status") != "accepted"
    ):
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            "source access or terms policy is ineligible",
        )

    eligibility = _mapping(source.get("eligibility"), label="source.eligibility")
    source_class = eligibility.get("source_class")
    producer_use = _string(
        eligibility.get("producer_use"),
        label="source.eligibility.producer_use",
    )
    if adapter_id == "web-search":
        if source_class != "discovery" or producer_use != "lead_only":
            raise SourceRefusal(
                SourceRefusalReason.DISCOVERY_MUST_BE_LEAD_ONLY,
                "discovery search must remain lead-only and cannot be promoted to evidence",
            )
    elif producer_use != "evidence" or source_class not in {"primary", "corroborating"}:
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            "document adapter requires an evidence-eligible Source registry entry",
        )

    status = _mapping(source.get("status"), label="source.status")
    if status.get("state") != "active":
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            "source status is not active",
        )

    validity = _mapping(source.get("validity"), label="source.validity")
    valid_from = _instant(validity.get("valid_from"), label="source.validity.valid_from")
    raw_valid_to = validity.get("valid_to")
    valid_to = (
        None if raw_valid_to is None else _instant(raw_valid_to, label="source.validity.valid_to")
    )
    if clock.as_of < valid_from or (valid_to is not None and clock.as_of > valid_to):
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            "source registry entry is not valid at the injected as-of instant",
        )

    return SourceAdmission(
        source_id=source_id,
        adapter_id=adapter_id,
        adapter_version=adapter_version,
        producer_use=producer_use,
    )
