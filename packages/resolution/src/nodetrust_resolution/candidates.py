"""Candidate-only helpers; scores never make an identity decision."""

from __future__ import annotations

from collections.abc import Iterable


def stable_candidate_ids(values: Iterable[str]) -> tuple[str, ...]:
    """Deduplicate and order adapter candidates without accepting any of them."""
    return tuple(sorted({value for value in values if isinstance(value, str) and value}))
