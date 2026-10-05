"""Closed, deterministic evidence policy for the adjudication boundary."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

_BUDGET_FIELDS: Final = frozenset(
    {
        "max_tokens_in",
        "max_tokens_out",
        "max_cost_usd",
        "max_tool_calls",
        "max_wall_seconds",
    }
)
_POSITIVE_INTEGER_BUDGETS: Final = _BUDGET_FIELDS - {"max_cost_usd"}


@dataclass(frozen=True, slots=True)
class EvidencePolicy:
    """Validated policy values copied into immutable decisions and follow-up tasks."""

    policy_version: str
    minimum_creation_independence_groups: int
    authoritative_source_rank_max: int
    max_follow_up_tasks: int
    allowed_follow_up_sources: tuple[str, ...]
    follow_up_budget: Mapping[str, int | float]
    authority_rank_max_by_predicate: Mapping[str, int]
    allow_source_scoped_candidates: bool

    def __init__(
        self,
        *,
        policy_version: str,
        minimum_creation_independence_groups: int,
        authoritative_source_rank_max: int,
        max_follow_up_tasks: int,
        allowed_follow_up_sources: Sequence[str],
        follow_up_budget: Mapping[str, int | float],
        authority_rank_max_by_predicate: Mapping[str, int] | None = None,
        allow_source_scoped_candidates: bool = False,
    ) -> None:
        version = _nonblank(policy_version, "policy_version")
        minimum_groups = _positive_integer(
            minimum_creation_independence_groups,
            "minimum_creation_independence_groups",
        )
        authority_rank = _positive_integer(
            authoritative_source_rank_max,
            "authoritative_source_rank_max",
        )
        maximum_tasks = _positive_integer(max_follow_up_tasks, "max_follow_up_tasks")
        sources = _sources(allowed_follow_up_sources)
        budget = _budget(follow_up_budget)
        predicate_ranks = _predicate_ranks(authority_rank_max_by_predicate)
        if not isinstance(allow_source_scoped_candidates, bool):
            raise ValueError("allow_source_scoped_candidates must be boolean")
        object.__setattr__(self, "allow_source_scoped_candidates", allow_source_scoped_candidates)

        object.__setattr__(self, "policy_version", version)
        object.__setattr__(self, "minimum_creation_independence_groups", minimum_groups)
        object.__setattr__(self, "authoritative_source_rank_max", authority_rank)
        object.__setattr__(self, "max_follow_up_tasks", maximum_tasks)
        object.__setattr__(self, "allowed_follow_up_sources", sources)
        object.__setattr__(self, "follow_up_budget", MappingProxyType(budget))
        object.__setattr__(
            self,
            "authority_rank_max_by_predicate",
            MappingProxyType(predicate_ranks),
        )

    def budget_record(self) -> dict[str, int | float]:
        """Return a detached boundary record in stable field order."""
        return {field: self.follow_up_budget[field] for field in sorted(_BUDGET_FIELDS)}

    def authority_rank_limit(self, predicate: str) -> int:
        """Return the explicit predicate bound, or the legacy general-purpose bound."""
        normalized = _nonblank(predicate, "predicate")
        return self.authority_rank_max_by_predicate.get(
            normalized,
            self.authoritative_source_rank_max,
        )


def _nonblank(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-blank string")
    return value


def _positive_integer(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")
    return value


def _sources(value: Sequence[str]) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not value:
        raise ValueError("allowed_follow_up_sources must be a non-empty sequence")
    normalized = tuple(
        sorted({_nonblank(item, "allowed_follow_up_sources item") for item in value})
    )
    if len(normalized) != len(value):
        raise ValueError("allowed_follow_up_sources must be unique")
    if any(source.casefold() == "opensanctions" for source in normalized):
        raise ValueError("OpenSanctions is reference-only and cannot be a follow-up source")
    return normalized


def _budget(value: Mapping[str, int | float]) -> dict[str, int | float]:
    if not isinstance(value, Mapping) or set(value) != _BUDGET_FIELDS:
        raise ValueError("follow_up_budget fields must match CTR-008 exactly")
    result: dict[str, int | float] = {}
    for field_name in sorted(_BUDGET_FIELDS):
        raw = value[field_name]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError(f"follow_up_budget.{field_name} must be numeric")
        if not math.isfinite(float(raw)):
            raise ValueError(f"follow_up_budget.{field_name} must be finite")
        if field_name in _POSITIVE_INTEGER_BUDGETS:
            if not isinstance(raw, int) or raw <= 0:
                raise ValueError(f"follow_up_budget.{field_name} must be a positive integer")
        elif raw < 0:
            raise ValueError("follow_up_budget.max_cost_usd must be non-negative")
        result[field_name] = raw
    return result


def _predicate_ranks(value: Mapping[str, int] | None) -> dict[str, int]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("authority_rank_max_by_predicate must be a mapping")
    return {
        _nonblank(predicate, "authority_rank_max_by_predicate predicate"): _positive_integer(
            rank,
            "authority_rank_max_by_predicate rank",
        )
        for predicate, rank in value.items()
    }
