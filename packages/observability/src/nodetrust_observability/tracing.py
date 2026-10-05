"""Immutable, role-linked trace recording with untrusted content kept out of metadata."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Final, Protocol
from uuid import UUID

_ROLES: Final = frozenset(
    {"adjudicator", "extractor", "judge", "planner", "researcher", "resolver"}
)
_AGENTS: Final = frozenset({"producer", "committer"})
_OUTCOMES: Final = frozenset({"success", "partial", "failed"})
_TRACE_ID: Final = re.compile(r"^[0-9a-f]{32}$")
_SPAN_ID: Final = re.compile(r"^[0-9a-f]{16}$")
_CONFIG_HASH: Final = re.compile(r"^[0-9a-f]{64}$")
_SIM_DATE: Final = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class TraceExporter(Protocol):
    """Backend-neutral synchronous export port."""

    def export(self, record: object) -> None: ...


@dataclass(frozen=True, slots=True)
class TraceLinkage:
    run_id: str
    config_hash: str
    sim_date: str
    role: str
    agent: str
    entity_id: str | None

    def __post_init__(self) -> None:
        _uuid(self.run_id, "run_id")
        if _CONFIG_HASH.fullmatch(self.config_hash) is None:
            raise ValueError("config_hash must be lowercase SHA-256 hex")
        if _SIM_DATE.fullmatch(self.sim_date) is None:
            raise ValueError("sim_date must be an ISO date")
        if self.role not in _ROLES:
            raise ValueError("unsupported trace role")
        if self.agent not in _AGENTS:
            raise ValueError("unsupported trace agent boundary")
        if self.entity_id is not None:
            _uuid(self.entity_id, "entity_id")


@dataclass(frozen=True, slots=True)
class ModelUsage:
    provider: str
    model: str
    model_version: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_ms: int

    def __post_init__(self) -> None:
        for field_name in ("provider", "model", "model_version"):
            _nonblank(getattr(self, field_name), field_name)
        _nonnegative_integer(self.tokens_in, "tokens_in")
        _nonnegative_integer(self.tokens_out, "tokens_out")
        _nonnegative_integer(self.latency_ms, "latency_ms")
        if isinstance(self.cost_usd, bool) or not isinstance(self.cost_usd, (int, float)):
            raise ValueError("cost_usd must be numeric")
        if not math.isfinite(float(self.cost_usd)) or self.cost_usd < 0:
            raise ValueError("cost_usd must be finite and non-negative")


@dataclass(frozen=True, slots=True)
class SpanInput:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    linkage: TraceLinkage
    operation: str
    adapter: str | None
    prompt_version: str | None
    tool_name: str | None
    started_at: datetime
    ended_at: datetime
    outcome: str
    usage: ModelUsage
    content: Mapping[str, object]
    outcome_detail: Mapping[str, object] = MappingProxyType({})
    public_input: Mapping[str, object] = MappingProxyType({})

    def __post_init__(self) -> None:
        if _TRACE_ID.fullmatch(self.trace_id) is None:
            raise ValueError("trace_id must be 32 lowercase hexadecimal characters")
        if _SPAN_ID.fullmatch(self.span_id) is None:
            raise ValueError("span_id must be 16 lowercase hexadecimal characters")
        if self.parent_span_id is not None and _SPAN_ID.fullmatch(self.parent_span_id) is None:
            raise ValueError("parent_span_id must be a valid span ID or None")
        if not isinstance(self.linkage, TraceLinkage):
            raise TypeError("linkage must be TraceLinkage")
        if not isinstance(self.usage, ModelUsage):
            raise TypeError("usage must be ModelUsage")
        _nonblank(self.operation, "operation")
        for field_name in ("adapter", "prompt_version", "tool_name"):
            value = getattr(self, field_name)
            if value is not None:
                _nonblank(value, field_name)
        if self.started_at.tzinfo is None or self.ended_at.tzinfo is None:
            raise ValueError("span timestamps must be timezone-aware")
        if self.ended_at < self.started_at:
            raise ValueError("ended_at must not precede started_at")
        if self.outcome not in _OUTCOMES:
            raise ValueError("unsupported span outcome")
        if not isinstance(self.content, Mapping):
            raise TypeError("content must be a mapping")
        _safe_scalar_mapping(self.outcome_detail, "outcome_detail")
        _bounded_json_mapping(self.public_input, "public_input")


@dataclass(frozen=True, slots=True)
class TraceRecord:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    linkage: TraceLinkage
    usage: ModelUsage
    operation: str
    started_at: datetime
    ended_at: datetime
    outcome: str
    attributes: Mapping[str, object]


class TraceRecorder:
    """Build safe OpenTelemetry-style attributes and invoke one injected exporter."""

    def __init__(self, *, exporter: TraceExporter) -> None:
        if not callable(getattr(exporter, "export", None)):
            raise TypeError("exporter must implement export")
        self._exporter = exporter

    def record(self, span: SpanInput) -> TraceRecord:
        if not isinstance(span, SpanInput):
            raise TypeError("span must be SpanInput")
        duration_ms = int((span.ended_at - span.started_at).total_seconds() * 1000)
        content_digest = _content_digest(span.content)
        linkage = span.linkage
        usage = span.usage
        attributes: dict[str, object] = {
            "run_id": linkage.run_id,
            "config_hash": linkage.config_hash,
            "sim_date": linkage.sim_date,
            "role": linkage.role,
            "agent": linkage.agent,
            "entity_id": linkage.entity_id,
            "adapter": span.adapter,
            "prompt_version": span.prompt_version,
            "tool_name": span.tool_name,
            "outcome": span.outcome,
            "duration_ms": duration_ms,
            "content_sha256": content_digest,
            "gen_ai.provider.name": usage.provider,
            "gen_ai.request.model": usage.model,
            "gen_ai.response.model_version": usage.model_version,
            "gen_ai.usage.input_tokens": usage.tokens_in,
            "gen_ai.usage.output_tokens": usage.tokens_out,
            "gen_ai.usage.cost_usd": float(usage.cost_usd),
            "gen_ai.client.operation.duration_ms": usage.latency_ms,
        }
        if span.outcome_detail:
            attributes["outcome_detail"] = dict(span.outcome_detail)
        if span.public_input:
            attributes["public_input"] = dict(span.public_input)
        record = TraceRecord(
            trace_id=span.trace_id,
            span_id=span.span_id,
            parent_span_id=span.parent_span_id,
            linkage=linkage,
            usage=usage,
            operation=span.operation,
            started_at=span.started_at,
            ended_at=span.ended_at,
            outcome=span.outcome,
            attributes=MappingProxyType(attributes),
        )
        self._exporter.export(record)
        return record


def _content_digest(content: Mapping[str, object]) -> str:
    """Hash untrusted content without copying it into queryable trace metadata."""
    try:
        encoded = json.dumps(
            content,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            default=lambda _value: "[UNSERIALIZABLE]",
        ).encode("utf-8")
    except (TypeError, ValueError):
        encoded = b"[UNSERIALIZABLE]"
    return hashlib.sha256(encoded).hexdigest()


def _uuid(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a UUID string")
    try:
        parsed = UUID(value)
    except ValueError as error:
        raise ValueError(f"{field_name} must be a UUID string") from error
    if str(parsed) != value.casefold():
        raise ValueError(f"{field_name} must use canonical UUID text")
    return value


def _nonblank(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise ValueError(f"{field_name} must be a bounded non-blank string")
    return value


def _nonnegative_integer(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


def _safe_scalar_mapping(value: object, field_name: str) -> Mapping[str, object]:
    """`outcome_detail` is the one place a caller may attest small, already-classified results
    (a judge verdict, a label) are safe to surface unredacted — unlike `content`, which is always
    hashed because it may hold raw model output or corpus text. Scalar-only and bounded so that
    attestation cannot smuggle an unbounded blob through by omission.
    """
    if not isinstance(value, Mapping):
        raise TypeError(f"{field_name} must be a mapping")
    if len(value) > 16:
        raise ValueError(f"{field_name} must have at most 16 entries")
    for key, entry in value.items():
        if not isinstance(key, str) or not key or len(key) > 64:
            raise ValueError(f"{field_name} keys must be bounded non-blank strings")
        if entry is not None and not isinstance(entry, (str, int, float, bool)):
            raise ValueError(f"{field_name}['{key}'] must be a scalar or None")
        if isinstance(entry, str) and len(entry) > 256:
            raise ValueError(f"{field_name}['{key}'] must be at most 256 characters")
    return value


def _bounded_json_mapping(value: object, field_name: str) -> Mapping[str, object]:
    """`public_input` is `outcome_detail`'s counterpart for the input side: an explicit
    attestation that this — unlike `content` — is safe to surface unredacted (retained,
    already-public source text and the caller's own structured claim, not raw model output).
    Unlike `outcome_detail` it may be nested (a claim is a small object; quoted evidence is a
    string longer than a label), so it is bounded by total serialized size instead of per-field
    scalar rules.
    """
    if not isinstance(value, Mapping):
        raise TypeError(f"{field_name} must be a mapping")
    try:
        encoded = json.dumps(dict(value), ensure_ascii=False)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field_name} must be JSON-serializable") from error
    if len(encoded.encode("utf-8")) > 8192:
        raise ValueError(f"{field_name} must serialize to at most 8192 bytes")
    return value
