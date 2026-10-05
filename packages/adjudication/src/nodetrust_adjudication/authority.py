"""Predicate-local evidence authority checks."""

from __future__ import annotations

from collections.abc import Iterable

from .entailment_types import EvidenceItem
from .policy import EvidencePolicy


def has_predicate_authority(policy: EvidencePolicy, items: Iterable[EvidenceItem]) -> bool:
    """Require every entailed span to meet the bound for its predicate."""
    return all(
        item.authority_rank <= policy.authority_rank_limit(item.predicate) for item in items
    )
