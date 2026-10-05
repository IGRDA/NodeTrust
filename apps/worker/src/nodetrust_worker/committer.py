"""Committer process boundary."""

from __future__ import annotations

from collections.abc import Collection, Mapping

from ._topology import (
    CapabilityViolation,
    ProcessBoundary,
    require_exact_ports,
    require_false,
    require_true,
)

COMMITTER_PORTS = frozenset({"signed_claimsets", "judge_model", "commit_functions"})


def assemble_committer(
    ports: Mapping[str, object], *, allowed_judge_endpoints: Collection[str]
) -> ProcessBoundary:
    """Validate the write-only-through-functions, allowlisted Committer."""

    require_exact_ports("committer", ports, COMMITTER_PORTS)
    endpoint = getattr(ports["judge_model"], "endpoint", None)
    if not isinstance(endpoint, str) or endpoint not in frozenset(allowed_judge_endpoints):
        raise CapabilityViolation("committer judge endpoint is not allowlisted")
    functions = ports["commit_functions"]
    require_true(functions, "security_definer", process_name="committer functions")
    require_false(functions, "direct_fact_dml", process_name="committer functions")
    return ProcessBoundary.create("committer", ports)


def main() -> int:
    """Dispatch the fixed Committer role through explicit runtime composition."""

    from .runtime import dispatch_role

    return dispatch_role("committer")
