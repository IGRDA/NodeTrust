"""Immutable policy values for MIL-2 change reconciliation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import isfinite
from types import MappingProxyType

BudgetValue = int | float
Budget = Mapping[str, BudgetValue]

BUDGET_FIELDS = (
    "max_tokens_in",
    "max_tokens_out",
    "max_cost_usd",
    "max_tool_calls",
    "max_wall_seconds",
)
_INTEGER_BUDGET_FIELDS = frozenset(
    {"max_tokens_in", "max_tokens_out", "max_tool_calls", "max_wall_seconds"}
)
_REFERENCE_ONLY_SOURCE = "opensanctions"


def validate_budget(
    budget: Mapping[str, int | float],
    *,
    name: str,
    allow_zero: bool,
) -> Mapping[str, int | float]:
    """Return a defensive, read-only budget after validating its closed shape."""

    if not isinstance(budget, Mapping):
        raise TypeError(f"{name} must be a mapping")

    fields = set(budget)
    required = set(BUDGET_FIELDS)
    if fields != required:
        missing = sorted(required - fields)
        extra = sorted(fields - required)
        raise ValueError(f"{name} fields are invalid; missing={missing}, extra={extra}")

    normalized: dict[str, int | float] = {}
    for field in BUDGET_FIELDS:
        value = budget[field]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{name}.{field} must be numeric")
        if not isfinite(float(value)):
            raise ValueError(f"{name}.{field} must be finite")
        if field in _INTEGER_BUDGET_FIELDS and not isinstance(value, int):
            raise TypeError(f"{name}.{field} must be an integer")
        if value < 0 or (not allow_zero and value == 0):
            qualifier = "non-negative" if allow_zero else "positive"
            raise ValueError(f"{name}.{field} must be {qualifier}")
        normalized[field] = value
    return MappingProxyType(normalized)


@dataclass(frozen=True, slots=True)
class ChangePolicy:
    """Closed, immutable inputs to the change reconciliation policy."""

    policy_version: str
    minimum_creation_independence_groups: int
    authoritative_source_rank_max: int
    max_research_rounds: int
    allowed_follow_up_sources: Sequence[str]
    follow_up_budget: Budget

    def __post_init__(self) -> None:
        if not isinstance(self.policy_version, str) or not self.policy_version.strip():
            raise ValueError("policy_version must be a non-empty string")
        if self.policy_version != self.policy_version.strip():
            raise ValueError("policy_version must not contain surrounding whitespace")

        independence_groups = self.minimum_creation_independence_groups
        if isinstance(independence_groups, bool) or not isinstance(independence_groups, int):
            raise TypeError("minimum creation independence groups must be an integer")
        if independence_groups < 1:
            raise ValueError("minimum creation independence groups must be positive")

        authority_rank = self.authoritative_source_rank_max
        if isinstance(authority_rank, bool) or not isinstance(authority_rank, int):
            raise TypeError("authoritative source rank maximum must be an integer")
        if authority_rank < 1:
            raise ValueError("authoritative source rank maximum must be positive")

        research_rounds = self.max_research_rounds
        if isinstance(research_rounds, bool) or not isinstance(research_rounds, int):
            raise TypeError("maximum research rounds must be an integer")
        if research_rounds < 0:
            raise ValueError("maximum research rounds must be non-negative")

        sources = self._validate_sources(self.allowed_follow_up_sources)
        budget = validate_budget(
            self.follow_up_budget,
            name="follow_up_budget",
            allow_zero=False,
        )
        object.__setattr__(self, "allowed_follow_up_sources", sources)
        object.__setattr__(self, "follow_up_budget", budget)

    @staticmethod
    def _validate_sources(sources: Sequence[str]) -> tuple[str, ...]:
        if isinstance(sources, (str, bytes)) or not isinstance(sources, Sequence):
            raise TypeError("allowed follow-up sources must be a sequence")
        normalized: list[str] = []
        seen: set[str] = set()
        for source in sources:
            if not isinstance(source, str) or not source.strip():
                raise ValueError("allowed follow-up sources must be non-empty strings")
            if source != source.strip():
                raise ValueError("allowed follow-up sources must not contain whitespace")
            canonical = source.casefold()
            if _REFERENCE_ONLY_SOURCE in canonical:
                raise ValueError("opensanctions is reference-only and cannot be a follow-up source")
            if canonical in seen:
                raise ValueError("allowed follow-up sources must be unique")
            seen.add(canonical)
            normalized.append(source)
        if not normalized:
            raise ValueError("at least one allowed follow-up source is required")
        return tuple(normalized)
