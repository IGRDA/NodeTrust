"""Immutable, secret-safe model outcomes and resource accounting."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

type ModelFailureKind = Literal[
    "unavailable",
    "unauthenticated",
    "quota",
    "timeout",
    "malformed",
    "tool_event",
    "provider_error",
    "policy_violation",
]


@dataclass(frozen=True, slots=True)
class ModelResponseRecord:
    """Detached successful response with immutable policy and cost provenance."""

    role: str
    provider: str
    model: str
    version: str
    config_hash: str
    output: Mapping[str, object]
    metadata: Mapping[str, object]
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: float | None
    latency_ms: float
    usage_unknown_reason: str | None = None


@dataclass(frozen=True, slots=True)
class ModelFailure:
    """Typed provider failure that carries no reroute and no secret-bearing exception."""

    kind: ModelFailureKind
    role: str
    provider: str
    model: str
    version: str
    config_hash: str
    message: str


class ModelTransportFailure(RuntimeError):
    """A closed transport failure which ConfiguredModelPort retains without rerouting."""

    def __init__(self, kind: ModelFailureKind, message: str) -> None:
        self.kind = kind
        super().__init__(message)


def frozen_redacted_mapping(
    value: object,
    *,
    field_name: str,
    secret_values: tuple[str, ...],
) -> Mapping[str, object]:
    """Copy a JSON-shaped mapping recursively while redacting configured secrets."""

    if not isinstance(value, Mapping):
        raise TypeError(f"{field_name} must be an object")
    frozen = _freeze_and_redact(value, secret_values=secret_values, field_name=field_name)
    if not isinstance(frozen, Mapping):
        raise AssertionError("mapping freeze must preserve mapping shape")
    return frozen


def redact_text(value: str, *, secret_values: tuple[str, ...]) -> str:
    """Remove all exact configured secret values from diagnostic text."""

    redacted = value
    for secret in secret_values:
        redacted = redacted.replace(secret, "[REDACTED]")
    return redacted


def usage_integer(value: object, *, field_name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{field_name} must be a nonnegative integer")
    return value


def usage_number(value: object, *, field_name: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{field_name} must be numeric")
    parsed = float(value)
    if not math.isfinite(parsed) or parsed < 0:
        raise ValueError(f"{field_name} must be finite and nonnegative")
    return parsed


def _freeze_and_redact(
    value: object,
    *,
    secret_values: tuple[str, ...],
    field_name: str,
) -> object:
    if value is None or isinstance(value, (bool, int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"{field_name} must not contain non-finite numbers")
        return value
    if isinstance(value, str):
        return redact_text(value, secret_values=secret_values)
    if isinstance(value, Mapping):
        detached: dict[str, object] = {}
        for raw_key, child in value.items():
            if not isinstance(raw_key, str):
                raise TypeError(f"{field_name} object keys must be strings")
            key = redact_text(raw_key, secret_values=secret_values)
            if key in detached:
                raise ValueError(f"{field_name} keys collide after secret redaction")
            detached[key] = _freeze_and_redact(
                child,
                secret_values=secret_values,
                field_name=f"{field_name}.{key}",
            )
        return MappingProxyType(detached)
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return tuple(
            _freeze_and_redact(
                child,
                secret_values=secret_values,
                field_name=f"{field_name}[{index}]",
            )
            for index, child in enumerate(value)
        )
    raise TypeError(f"{field_name} must contain only JSON-compatible values")
