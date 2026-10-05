"""Derived graph command delegation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, cast


class GraphServices(Protocol):
    """Capability for rebuilding the derived graph."""

    def rebuild_graph(self, *, from_event: int) -> Mapping[str, object]: ...


def rebuild_graph(services: object) -> Mapping[str, object]:
    """Reproject the derived graph from authoritative event zero."""

    return cast(GraphServices, services).rebuild_graph(from_event=0)
