"""Explicit event-zero rebuild operation."""

from __future__ import annotations

from typing import Protocol


class RebuildableProjection(Protocol):
    def rebuild_from_event_zero(self) -> int: ...


def rebuild_from_event_zero(projector: RebuildableProjection) -> int:
    """Reset and replay a projection through its capability-minimal public seam."""
    return projector.rebuild_from_event_zero()
