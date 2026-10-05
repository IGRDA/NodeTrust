"""Reversible merge-value construction, deliberately independent of storage."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy


def reversible_snapshot(left: Mapping[str, object], right: Mapping[str, object]) -> dict[str, object]:
    """Retain both pre-merge identities for a later explicit reversal."""
    return {"left": deepcopy(dict(left)), "right": deepcopy(dict(right))}
