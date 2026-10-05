from __future__ import annotations

import importlib
from dataclasses import dataclass
from types import ModuleType
from typing import Any

import pytest

PUBLIC_MEMBERS = ("CapabilityViolation", "build_m1_processes")
JUDGE_ENDPOINT = "https://judge-model.internal/v1"
PROCESS_PORT_NAMES = {
    "planner": frozenset({"planning_reader", "planning_model", "research_tasks"}),
    "research-worker": frozenset(
        {
            "research_tasks",
            "source",
            "extraction_model",
            "evidence_packs",
            "claimset_payloads",
        }
    ),
    "claimset-signer": frozenset({"claimset_payloads", "signer", "signed_claimsets"}),
    "committer": frozenset({"signed_claimsets", "judge_model", "commit_functions"}),
    "projector": frozenset({"outbox_reader", "mark_projected", "neo4j"}),
}
ARTIFACT_HANDOFF = (
    ("ResearchTask", "planner", "researcher"),
    ("EvidencePack", "researcher", "extractor"),
    ("ClaimSetPayload", "extractor", "claimset-signer"),
    ("SignedClaimSetReference", "claimset-signer", "committer"),
    ("OutboxEvent", "committer", "projector"),
)


def _load_public_api() -> ModuleType | None:
    try:
        return importlib.import_module("nodetrust_worker")
    except ModuleNotFoundError as error:
        if error.name != "nodetrust_worker":
            raise
        return None


PUBLIC_API = _load_public_api()
MISSING_PUBLIC_MEMBERS = (
    PUBLIC_MEMBERS
    if PUBLIC_API is None
    else tuple(name for name in PUBLIC_MEMBERS if not hasattr(PUBLIC_API, name))
)
requires_public_api = pytest.mark.skipif(
    bool(MISSING_PUBLIC_MEMBERS),
    reason="the ARC-003 worker composition surface is not implemented",
)


@dataclass(frozen=True)
class PlanningReader:
    database_role: str = "nodetrust_planner"
    read_only: bool = True
    rls_scoped: bool = True


@dataclass(frozen=True)
class SourcePort:
    source_id: str = "government-primary-source"


@dataclass(frozen=True)
class ModelPort:
    endpoint: str


@dataclass(frozen=True)
class CommitFunctions:
    security_definer: bool = True
    direct_fact_dml: bool = False


@dataclass(frozen=True)
class OutboxReader:
    operations: frozenset[str] = frozenset({"read_outbox"})


@dataclass(frozen=True)
class MarkProjected:
    operations: frozenset[str] = frozenset({"mark_projected"})


@dataclass(frozen=True)
class IdlePort:
    name: str


def _api() -> ModuleType:
    assert PUBLIC_API is not None
    return PUBLIC_API


def _valid_ports() -> dict[str, dict[str, object]]:
    research_tasks = IdlePort("research-task-mailbox")
    evidence_packs = IdlePort("evidence-pack-mailbox")
    claimset_payloads = IdlePort("claimset-payload-mailbox")
    signed_claimsets = IdlePort("signed-claimset-mailbox")
    return {
        "planner": {
            "planning_reader": PlanningReader(),
            "planning_model": ModelPort("https://planner-model.internal/v1"),
            "research_tasks": research_tasks,
        },
        "research-worker": {
            "research_tasks": research_tasks,
            "source": SourcePort(),
            "extraction_model": ModelPort("https://extractor-model.internal/v1"),
            "evidence_packs": evidence_packs,
            "claimset_payloads": claimset_payloads,
        },
        "claimset-signer": {
            "claimset_payloads": claimset_payloads,
            "signer": IdlePort("ed25519-signer"),
            "signed_claimsets": signed_claimsets,
        },
        "committer": {
            "signed_claimsets": signed_claimsets,
            "judge_model": ModelPort(JUDGE_ENDPOINT),
            "commit_functions": CommitFunctions(),
        },
        "projector": {
            "outbox_reader": OutboxReader(),
            "mark_projected": MarkProjected(),
            "neo4j": IdlePort("neo4j-projection"),
        },
    }


def _build(api: ModuleType, ports: dict[str, dict[str, object]]) -> Any:
    return api.build_m1_processes(
        planner_ports=ports["planner"],
        research_worker_ports=ports["research-worker"],
        signer_ports=ports["claimset-signer"],
        committer_ports=ports["committer"],
        projector_ports=ports["projector"],
        allowed_judge_endpoints=frozenset({JUDGE_ENDPOINT}),
    )


def test_public_worker_surface_is_available_from_package_root() -> None:
    assert PUBLIC_API is not None, "nodetrust_worker must be importable"
    assert not MISSING_PUBLIC_MEMBERS, "nodetrust_worker.__init__ must export " + ", ".join(
        MISSING_PUBLIC_MEMBERS
    )


@requires_public_api
def test_processes_receive_exactly_their_injected_capabilities() -> None:
    api = _api()
    ports = _valid_ports()

    topology = _build(api, ports)

    assert frozenset(topology.processes) == frozenset(PROCESS_PORT_NAMES)
    assert "producer" not in topology.processes
    for process_name, expected_names in PROCESS_PORT_NAMES.items():
        process = topology.processes[process_name]
        assert frozenset(process.ports) == expected_names
        for port_name in expected_names:
            assert process.ports[port_name] is ports[process_name][port_name]

    assert topology.processes["planner"].ports["planning_reader"].database_role == (
        "nodetrust_planner"
    )
    assert topology.processes["planner"].ports["planning_reader"].read_only is True
    assert topology.processes["planner"].ports["planning_reader"].rls_scoped is True
    assert topology.processes["committer"].ports["commit_functions"].security_definer is True
    assert topology.processes["committer"].ports["commit_functions"].direct_fact_dml is False
    assert topology.processes["projector"].ports["outbox_reader"].operations == {"read_outbox"}
    assert topology.processes["projector"].ports["mark_projected"].operations == {"mark_projected"}


@requires_public_api
def test_t334_arc_003_typed_artifacts_use_canonical_role_handoffs() -> None:
    topology = _build(_api(), _valid_ports())

    assert (
        tuple(
            (route.artifact_type, route.publisher, route.consumer)
            for route in topology.artifact_routes
        )
        == ARTIFACT_HANDOFF
    )

    planner = topology.processes["planner"]
    research_worker = topology.processes["research-worker"]
    signer = topology.processes["claimset-signer"]
    committer = topology.processes["committer"]
    assert planner.ports["research_tasks"] is research_worker.ports["research_tasks"]
    assert research_worker.ports["claimset_payloads"] is signer.ports["claimset_payloads"]
    assert signer.ports["signed_claimsets"] is committer.ports["signed_claimsets"]


@requires_public_api
@pytest.mark.parametrize(
    ("process_name", "forbidden_port"),
    (
        ("planner", "source"),
        ("research-worker", "database"),
        ("research-worker", "producer_database"),
        ("research-worker", "mcp_client"),
        ("claimset-signer", "database"),
        ("claimset-signer", "network"),
        ("committer", "source"),
        ("committer", "http_client"),
        ("committer", "fact_table_dml"),
        ("projector", "fact_table_dml"),
        ("projector", "source"),
    ),
)
def test_process_port_sets_are_closed(process_name: str, forbidden_port: str) -> None:
    api = _api()
    ports = _valid_ports()
    ports[process_name][forbidden_port] = IdlePort(forbidden_port)

    with pytest.raises(api.CapabilityViolation):
        _build(api, ports)


@requires_public_api
@pytest.mark.parametrize(
    "planning_reader",
    (
        PlanningReader(database_role="nodetrust_producer"),
        PlanningReader(read_only=False),
        PlanningReader(rls_scoped=False),
    ),
)
def test_planner_requires_its_rls_scoped_read_only_database_role(
    planning_reader: PlanningReader,
) -> None:
    api = _api()
    ports = _valid_ports()
    ports["planner"]["planning_reader"] = planning_reader

    with pytest.raises(api.CapabilityViolation):
        _build(api, ports)


@requires_public_api
def test_committer_and_source_boundaries_reject_bypasses() -> None:
    api = _api()

    unlisted_endpoint = _valid_ports()
    unlisted_endpoint["committer"]["judge_model"] = ModelPort("https://unlisted-model.example/v1")
    with pytest.raises(api.CapabilityViolation):
        _build(api, unlisted_endpoint)

    direct_dml = _valid_ports()
    direct_dml["committer"]["commit_functions"] = CommitFunctions(direct_fact_dml=True)
    with pytest.raises(api.CapabilityViolation):
        _build(api, direct_dml)

    opensanctions = _valid_ports()
    opensanctions["research-worker"]["source"] = SourcePort("opensanctions")
    with pytest.raises(api.CapabilityViolation):
        _build(api, opensanctions)
