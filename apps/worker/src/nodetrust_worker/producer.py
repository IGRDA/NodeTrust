"""Database-free Researcher, Extractor, and signer process boundaries."""

from __future__ import annotations

from collections.abc import Mapping

from ._topology import CapabilityViolation, ProcessBoundary, require_exact_ports

RESEARCH_WORKER_PORTS = frozenset(
    {
        "research_tasks",
        "source",
        "extraction_model",
        "evidence_packs",
        "claimset_payloads",
    }
)
SIGNER_PORTS = frozenset({"claimset_payloads", "signer", "signed_claimsets"})
_DENIED_SOURCE_MARKERS = ("opensanctions", "pre-linked", "prelinked")


def assemble_research_worker(ports: Mapping[str, object]) -> ProcessBoundary:
    """Validate the one-door, database-free research worker."""

    require_exact_ports("research-worker", ports, RESEARCH_WORKER_PORTS)
    source_id = getattr(ports["source"], "source_id", None)
    if not isinstance(source_id, str) or not source_id.strip():
        raise CapabilityViolation("research-worker source must expose a non-empty source_id")
    normalized_source_id = source_id.casefold().replace("_", "-")
    if any(marker in normalized_source_id for marker in _DENIED_SOURCE_MARKERS):
        raise CapabilityViolation("reference aggregators cannot be Producer sources")
    return ProcessBoundary.create("research-worker", ports)


def assemble_signer(ports: Mapping[str, object]) -> ProcessBoundary:
    """Validate the network- and database-free signing process."""

    require_exact_ports("claimset-signer", ports, SIGNER_PORTS)
    return ProcessBoundary.create("claimset-signer", ports)


def main() -> int:
    """Dispatch the fixed research-worker role."""

    from .runtime import dispatch_role

    return dispatch_role("research-worker")


def signer_main() -> int:
    """Dispatch the fixed isolated signer role."""

    from .runtime import dispatch_role

    return dispatch_role("claimset-signer")
