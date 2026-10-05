"""Planner process boundary."""

from __future__ import annotations

from collections.abc import Mapping

from ._topology import CapabilityViolation, ProcessBoundary, require_exact_ports, require_true

PLANNER_PORTS = frozenset({"planning_reader", "planning_model", "research_tasks"})


def assemble_planner(ports: Mapping[str, object]) -> ProcessBoundary:
    """Validate and freeze the Planner's RLS-scoped, read-only capabilities."""

    require_exact_ports("planner", ports, PLANNER_PORTS)
    reader = ports["planning_reader"]
    if getattr(reader, "database_role", None) != "nodetrust_planner":
        raise CapabilityViolation("planner must use the nodetrust_planner database role")
    require_true(reader, "read_only", process_name="planner planning reader")
    require_true(reader, "rls_scoped", process_name="planner planning reader")
    return ProcessBoundary.create("planner", ports)


def main() -> int:
    """Dispatch the fixed Planner role through explicit runtime composition."""

    from .runtime import dispatch_role

    return dispatch_role("planner")
