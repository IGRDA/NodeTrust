"""Deterministic corroboration grouping for entailed evidence."""

from __future__ import annotations

from collections.abc import Iterable

from .entailment_types import EvidenceItem


def independent_group_count(items: Iterable[EvidenceItem]) -> int:
    """Count recorded origins, never citations or a query-time inference."""
    return len({item.independence_group for item in items})
