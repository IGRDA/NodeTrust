"""Explicit role-to-model assignment policy."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

_ROLES: Final = frozenset(
    {"adjudicator", "extractor", "judge", "planner", "researcher", "resolver"}
)
_FORBIDDEN_VERSIONS: Final = frozenset({"latest", "default", "auto", "current"})
_ASSIGNMENT_FIELDS: Final = frozenset(
    {
        "role",
        "provider",
        "model",
        "version",
        "prompt",
        "schema",
        "parameters",
        "fallback_policy",
    }
)
_PROMPT_FIELDS: Final = frozenset({"path", "version", "sha256"})
_SCHEMA_FIELDS: Final = frozenset({"id", "version", "sha256"})
_PARAMETER_FIELDS: Final = frozenset({"temperature", "top_p", "max_output_tokens", "seed"})
_SHA256_PATTERN: Final = re.compile(r"^[0-9a-f]{64}$")
_MAX_UINT63: Final = 9_223_372_036_854_775_807


class ModelPolicyError(ValueError):
    """A hard configuration failure that must never trigger model fallback."""


@dataclass(frozen=True, slots=True)
class ModelAssignment:
    """One validated and detached role assignment."""

    role: str
    provider: str
    model: str
    version: str
    prompt_identity: Mapping[str, object]
    schema_identity: Mapping[str, object]
    parameters: Mapping[str, object]

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> ModelAssignment:
        if not isinstance(value, Mapping):
            raise ModelPolicyError("model assignment must be an object")
        if set(value) != _ASSIGNMENT_FIELDS:
            raise ModelPolicyError("model assignment fields must match CTR-029 exactly")
        role = _nonblank(value.get("role"), field_name="assignment.role")
        if role not in _ROLES:
            raise ModelPolicyError(f"unsupported model role: {role!r}")
        provider = _nonblank(value.get("provider"), field_name="assignment.provider")
        model = _nonblank(value.get("model"), field_name="assignment.model")
        version = _nonblank(value.get("version"), field_name="assignment.version")
        if version.casefold() in _FORBIDDEN_VERSIONS:
            raise ModelPolicyError("model version must be immutable and explicit")
        if value.get("fallback_policy") != "forbid":
            raise ModelPolicyError("model fallback policy must be 'forbid'")

        prompt = _identity(
            value.get("prompt"),
            field_name="assignment.prompt",
            fields=_PROMPT_FIELDS,
        )
        schema = _identity(
            value.get("schema"),
            field_name="assignment.schema",
            fields=_SCHEMA_FIELDS,
        )
        parameters = _parameters(value.get("parameters"))
        return cls(
            role=role,
            provider=provider,
            model=model,
            version=version,
            prompt_identity=prompt,
            schema_identity=schema,
            parameters=parameters,
        )


class AssignmentRegistry:
    """Closed assignment lookup with the judge-provider invariant enforced once."""

    def __init__(self, assignments: Sequence[Mapping[str, object]]) -> None:
        if not isinstance(assignments, Sequence) or isinstance(
            assignments, (str, bytes, bytearray)
        ):
            raise ModelPolicyError("assignments must be an array")
        parsed: dict[str, ModelAssignment] = {}
        for raw_assignment in assignments:
            assignment = ModelAssignment.from_mapping(raw_assignment)
            if assignment.role in parsed:
                raise ModelPolicyError(f"duplicate assignment for role {assignment.role!r}")
            parsed[assignment.role] = assignment

        extractor = parsed.get("extractor")
        judge = parsed.get("judge")
        if (
            extractor is not None
            and judge is not None
            and extractor.provider.casefold() == judge.provider.casefold()
        ):
            raise ModelPolicyError(
                "INV-030 requires judge and extractor to use different providers"
            )
        self._assignments = MappingProxyType(parsed)

    def for_role(self, role: str) -> ModelAssignment:
        normalized = _nonblank(role, field_name="role")
        assignment = self._assignments.get(normalized)
        if assignment is None:
            raise ModelPolicyError(f"no explicit model assignment for role {normalized!r}")
        return assignment


def _identity(
    value: object,
    *,
    field_name: str,
    fields: frozenset[str],
) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or set(value) != fields:
        raise ModelPolicyError(f"{field_name} fields must match CTR-029 exactly")
    detached = {
        key: _nonblank(
            value.get(key),
            field_name=f"{field_name}.{key}",
            limit=1024 if key == "path" else 256,
        )
        for key in sorted(fields)
    }
    digest = detached["sha256"]
    if _SHA256_PATTERN.fullmatch(digest) is None:
        raise ModelPolicyError(f"{field_name}.sha256 must be lowercase SHA-256 hex")
    return MappingProxyType(detached)


def _parameters(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or set(value) != _PARAMETER_FIELDS:
        raise ModelPolicyError("assignment.parameters fields must match CTR-029 exactly")
    temperature = _bounded_number(
        value.get("temperature"),
        field_name="assignment.parameters.temperature",
        minimum=0,
        maximum=2,
    )
    top_p = _bounded_number(
        value.get("top_p"),
        field_name="assignment.parameters.top_p",
        minimum=0,
        maximum=1,
    )
    max_output_tokens = _bounded_integer(
        value.get("max_output_tokens"),
        field_name="assignment.parameters.max_output_tokens",
        minimum=1,
    )
    seed = _bounded_integer(
        value.get("seed"),
        field_name="assignment.parameters.seed",
        minimum=0,
    )
    return MappingProxyType(
        {
            "temperature": temperature,
            "top_p": top_p,
            "max_output_tokens": max_output_tokens,
            "seed": seed,
        }
    )


def _nonblank(value: object, *, field_name: str, limit: int = 256) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ModelPolicyError(f"{field_name} must be a nonblank string")
    if len(value) > limit:
        raise ModelPolicyError(f"{field_name} must contain at most {limit} characters")
    return value


def _bounded_number(
    value: object,
    *,
    field_name: str,
    minimum: float,
    maximum: float,
) -> int | float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ModelPolicyError(f"{field_name} must be numeric")
    if not math.isfinite(float(value)) or not minimum <= float(value) <= maximum:
        raise ModelPolicyError(f"{field_name} is outside its accepted range")
    return value


def _bounded_integer(value: object, *, field_name: str, minimum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ModelPolicyError(f"{field_name} must be an integer")
    if not minimum <= value <= _MAX_UINT63:
        raise ModelPolicyError(f"{field_name} is outside its accepted range")
    return value
