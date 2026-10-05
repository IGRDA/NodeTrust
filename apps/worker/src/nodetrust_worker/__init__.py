"""Capability-closed M1 worker process composition."""

from __future__ import annotations

from collections.abc import Collection, Mapping

from ._topology import ArtifactRoute, CapabilityViolation, M1ProcessTopology
from .committer import assemble_committer
from .planner import assemble_planner
from .producer import assemble_research_worker, assemble_signer
from .projector import assemble_projector

_ARTIFACT_ROUTES = (
    ArtifactRoute("ResearchTask", "planner", "researcher"),
    ArtifactRoute("EvidencePack", "researcher", "extractor"),
    ArtifactRoute("ClaimSetPayload", "extractor", "claimset-signer"),
    ArtifactRoute("SignedClaimSetReference", "claimset-signer", "committer"),
    ArtifactRoute("OutboxEvent", "committer", "projector"),
)


def build_m1_processes(
    *,
    planner_ports: Mapping[str, object],
    research_worker_ports: Mapping[str, object],
    signer_ports: Mapping[str, object],
    committer_ports: Mapping[str, object],
    projector_ports: Mapping[str, object],
    allowed_judge_endpoints: Collection[str],
) -> M1ProcessTopology:
    """Build the M1 topology after validating every process capability set.

    Shared artifacts are durable mailbox ports.  Requiring the same injected object on
    both sides prevents an accidental in-memory role call or an untracked second door.
    """

    processes = {
        "planner": assemble_planner(planner_ports),
        "research-worker": assemble_research_worker(research_worker_ports),
        "claimset-signer": assemble_signer(signer_ports),
        "committer": assemble_committer(
            committer_ports, allowed_judge_endpoints=allowed_judge_endpoints
        ),
        "projector": assemble_projector(projector_ports),
    }
    handoffs = (
        (planner_ports["research_tasks"], research_worker_ports["research_tasks"]),
        (research_worker_ports["claimset_payloads"], signer_ports["claimset_payloads"]),
        (signer_ports["signed_claimsets"], committer_ports["signed_claimsets"]),
    )
    if any(publisher is not consumer for publisher, consumer in handoffs):
        raise CapabilityViolation("artifact handoffs must share one injected durable mailbox")
    return M1ProcessTopology.create(processes, _ARTIFACT_ROUTES)


__all__ = ["CapabilityViolation", "build_m1_processes"]
