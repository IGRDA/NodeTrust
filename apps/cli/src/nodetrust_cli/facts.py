"""Fact explanation command delegation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, cast


class FactServices(Protocol):
    """Read-only accepted-fact explanation capability."""

    def explain_fact(self, *, fact_id: str) -> Mapping[str, object]: ...


def explain_fact(services: object, *, fact_id: str) -> Mapping[str, object]:
    """Return retained evidence, decisions, versions, and causes for a fact."""

    return cast(FactServices, services).explain_fact(fact_id=fact_id)
