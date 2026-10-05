"""Derived-view projector process boundary."""

from __future__ import annotations

from collections.abc import Mapping

from ._topology import CapabilityViolation, ProcessBoundary, require_exact_ports

PROJECTOR_PORTS = frozenset({"outbox_reader", "mark_projected", "neo4j"})


def assemble_projector(ports: Mapping[str, object]) -> ProcessBoundary:
    """Validate that the projector can only drain and acknowledge the outbox."""

    require_exact_ports("projector", ports, PROJECTOR_PORTS)
    read_operations = getattr(ports["outbox_reader"], "operations", None)
    mark_operations = getattr(ports["mark_projected"], "operations", None)
    if frozenset(read_operations or ()) != {"read_outbox"}:
        raise CapabilityViolation("projector outbox reader has forbidden operations")
    if frozenset(mark_operations or ()) != {"mark_projected"}:
        raise CapabilityViolation("projector acknowledgement port has forbidden operations")
    return ProcessBoundary.create("projector", ports)


def main() -> int:
    """Dispatch the fixed projector role through explicit runtime composition."""

    from .runtime import dispatch_role

    return dispatch_role("projector")
