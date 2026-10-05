"""Deployed composition acceptance for ARC-003 capability-specific workers.

These tests deliberately start at the fixed console commands and at the production
port factory.  The injected-kernel behaviour belongs to T261; this suite proves that
the installed worker can build that kernel without replacing production adapters with
test doubles or collapsing the Producer and Committer into one process.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from importlib import import_module
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast

import pytest

_RUN_CONFIG_PATH = (
    Path(__file__).resolve().parents[3] / "experiments/configs/m1-synthetic.json"
)
_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
_MODEL_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"


class _ArtifactReference(Protocol):
    message_type: str
    content_digest: str


class _ArtifactMailbox(Protocol):
    def publish(
        self,
        *,
        message_type: str,
        payload: bytes,
        producer_id: str,
        target_actor: str,
        entity_id: str,
        ordering_key: str,
    ) -> _ArtifactReference: ...

    def claim_next(self, *, target_actor: str, owner_id: str) -> object | None: ...

    def read_payload(self, lease: object, *, owner_id: str) -> bytes: ...

    def release(self, lease: object, *, owner_id: str) -> None: ...


class _RuntimeConfig(Protocol):
    role: str
    mode: str
    database_url: str | None
    egress_allowlist: Sequence[str]


class _RuntimeConfigFactory(Protocol):
    def from_env(self, environ: Mapping[str, str]) -> _RuntimeConfig: ...


class _ComposedRuntime(Protocol):
    @property
    def role(self) -> str: ...

    @property
    def capability_names(self) -> Sequence[str]: ...


class _EntryPoint(Protocol):
    def load(self) -> Callable[[], int]: ...


class _ProductionSurface(Protocol):
    RuntimeConfig: _RuntimeConfigFactory

    def build_production_ports(self, config: _RuntimeConfig) -> Mapping[str, object]: ...

    def compose_production_runtime(self, config: _RuntimeConfig) -> _ComposedRuntime: ...

    def dispatch_role(self, role: str) -> int: ...

    def run_once(self, runtime: _ComposedRuntime) -> Mapping[str, object] | None: ...


_EXPECTED_PORTS: Mapping[str, frozenset[str]] = {
    "planner": frozenset(
        {
            "mailbox",
            "checkpoint_store",
            "runner",
            "planner_database",
            "planning_model",
        }
    ),
    "research-worker": frozenset(
        {
            "mailbox",
            "checkpoint_store",
            "runner",
            "source",
            "extraction_model",
        }
    ),
    "claimset-signer": frozenset({"mailbox", "checkpoint_store", "runner", "signer"}),
    "committer": frozenset(
        {
            "mailbox",
            "checkpoint_store",
            "runner",
            "committer_database",
            "judge_model",
            "commit_functions",
        }
    ),
    "projector": frozenset(
        {
            "checkpoint_store",
            "runner",
            "projector_database",
            "graph",
        }
    ),
}

_ENTRY_POINTS: Mapping[str, str] = {
    "nodetrust-planner": "planner",
    "nodetrust-research-worker": "research-worker",
    "nodetrust-claimset-signer": "claimset-signer",
    "nodetrust-committer": "committer",
    "nodetrust-projector": "projector",
}

_SENSITIVE_ENVIRONMENT_KEYS = frozenset(
    {
        "ALL_PROXY",
        "DATABASE_URL",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "NODETRUST_ALLOW_UNRESTRICTED_EGRESS",
        "NODETRUST_COMMITTER_DATABASE_URL",
        "NODETRUST_DATABASE_URL",
        "NODETRUST_EXTRACTOR_API_KEY",
        "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST",
        "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST",
        "NODETRUST_GRAPH_PASSWORD",
        "NODETRUST_GRAPH_USERNAME",
        "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST",
        "NODETRUST_JUDGE_API_KEY",
        "NODETRUST_PLANNER_API_KEY",
        "NODETRUST_PLANNER_DATABASE_URL",
        "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST",
        "NODETRUST_PROJECTOR_DATABASE_URL",
        "NODETRUST_RUN_CONFIG_HASH",
        "NODETRUST_RUN_CONFIG_PATH",
        "NODETRUST_SIGNING_KEY_ID",
        "NODETRUST_SIGNING_KEY_PATH",
        "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST",
        "all_proxy",
        "http_proxy",
        "https_proxy",
        "no_proxy",
    }
)


def test_production_composition_surface_is_explicit() -> None:
    module = _runtime_module()

    missing = [
        name
        for name in ("build_production_ports", "compose_production_runtime")
        if not hasattr(module, name)
    ]

    assert not missing, "T281 requires explicit production port factories; missing: " + ", ".join(
        missing
    )


def test_worker_declares_the_public_adapter_packages_it_constructs() -> None:
    try:
        requirements = distribution("nodetrust-worker").requires or ()
    except PackageNotFoundError:
        pytest.fail("T281 requires the installed nodetrust-worker distribution", pytrace=False)
    names = {
        requirement.partition(";")[0]
        .partition("[")[0]
        .partition("==")[0]
        .strip()
        .lower()
        .replace("_", "-")
        for requirement in requirements
    }

    assert {
        "nodetrust-graph-projection",
        "nodetrust-models",
        "nodetrust-sources",
        "nodetrust-storage",
    } <= names


def test_t334_arc_003_production_factory_builds_exact_role_ports_without_capability_collapse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ed25519_signing_key: Path,
) -> None:
    surface = _production_surface()
    signing_key = ed25519_signing_key
    mailbox_root = tmp_path / "mailbox"
    ports_by_role: dict[str, Mapping[str, object]] = {}
    orchestration = import_module("nodetrust_orchestration")
    real_factory = cast(
        Callable[..., object],
        getattr(orchestration, "create_routed_artifact_mailbox"),
    )
    factory_calls: list[dict[str, object]] = []
    created_mailboxes: list[object] = []

    def observed_factory(**kwargs: object) -> object:
        factory_calls.append(dict(kwargs))
        mailbox = real_factory(**kwargs)
        created_mailboxes.append(mailbox)
        return mailbox

    monkeypatch.setattr(
        orchestration,
        "create_routed_artifact_mailbox",
        observed_factory,
    )

    for role in _EXPECTED_PORTS:
        mailbox_count = len(created_mailboxes)
        config = surface.RuntimeConfig.from_env(
            _accepted_environment(
                mailbox_root,
                role=role,
                signing_key=signing_key,
            )
        )
        ports = surface.build_production_ports(config)
        ports_by_role[role] = ports

        assert frozenset(ports) == _EXPECTED_PORTS[role]
        assert len({id(port) for port in ports.values()}) == len(ports)
        if "mailbox" in ports:
            assert len(created_mailboxes) == mailbox_count + 1
            assert ports["mailbox"] is created_mailboxes[-1]
            assert factory_calls[-1]["capability"] == role
            assert _has_operations(
                ports["mailbox"],
                "publish",
                "claim_next",
                "read_payload",
                "release",
                "complete",
            )
        else:
            assert len(created_mailboxes) == mailbox_count
        assert _has_operations(ports["checkpoint_store"], "probe", "load", "save")
        assert _has_operations(ports["runner"], "run_once")
        for name, port in ports.items():
            assert port is not None, f"{role}.{name} must be a concrete configured port"
            assert not _looks_like_test_double(port), (
                f"{role}.{name} must not be a stub/fake production capability"
            )

    planner = ports_by_role["planner"]
    assert getattr(planner["planner_database"], "database_role", None) == ("nodetrust_planner")
    assert getattr(planner["planner_database"], "read_only", None) is True
    assert getattr(planner["planner_database"], "rls_scoped", None) is True
    assert _has_operations(planner["planning_model"], "complete")

    research = ports_by_role["research-worker"]
    assert _has_operations(research["source"], "fetch")
    assert _has_operations(research["extraction_model"], "complete")
    _assert_database_free(research)

    signer = ports_by_role["claimset-signer"]
    assert _has_operations(signer["signer"], "publish")
    _assert_database_free(signer)
    _assert_network_free(signer)

    committer = ports_by_role["committer"]
    assert getattr(committer["committer_database"], "database_role", None) == (
        "nodetrust_committer"
    )
    assert _has_operations(committer["judge_model"], "complete")
    assert _has_operations(committer["commit_functions"], "commit")
    assert getattr(committer["commit_functions"], "security_definer", None) is True
    assert getattr(committer["commit_functions"], "direct_fact_dml", None) is False
    assert all(not _has_operations(port, "fetch") for port in committer.values())

    projector = ports_by_role["projector"]
    assert getattr(projector["projector_database"], "database_role", None) == (
        "nodetrust_projector"
    )
    assert _has_operations(projector["graph"], "apply")

    producer_ids = {
        id(port)
        for role in ("planner", "research-worker", "claimset-signer")
        for port in ports_by_role[role].values()
    }
    committer_ids = {id(port) for port in committer.values()}
    assert producer_ids.isdisjoint(committer_ids), (
        "Producer and Committer capabilities must be assembled in distinct processes"
    )
    assert [call["capability"] for call in factory_calls] == [
        "planner",
        "research-worker",
        "claimset-signer",
        "committer",
    ]

    payload = b'{"entity_id":"entity-acme","task_id":"task-1"}'
    reference = cast(_ArtifactMailbox, planner["mailbox"]).publish(
        message_type="ResearchTask",
        payload=payload,
        producer_id="planner",
        target_actor="researcher",
        entity_id="entity-acme",
        ordering_key="entity-acme-20260708-task-1",
    )
    research_mailbox = cast(_ArtifactMailbox, research["mailbox"])
    owner_id = "deployed-research-worker"
    lease = research_mailbox.claim_next(target_actor="researcher", owner_id=owner_id)
    assert lease is not None
    assert research_mailbox.read_payload(lease, owner_id=owner_id) == payload
    assert getattr(lease, "content_digest") == reference.content_digest
    research_mailbox.release(lease, owner_id=owner_id)


@pytest.mark.parametrize("command, role", tuple(_ENTRY_POINTS.items()))
def test_fixed_entry_point_composes_its_production_role_and_runs_one_bounded_step(
    command: str,
    role: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ed25519_signing_key: Path,
) -> None:
    surface = _production_surface()
    signing_key = ed25519_signing_key
    environ = _accepted_environment(
        tmp_path / "mailbox",
        role=role,
        signing_key=signing_key,
    )
    environ["NODETRUST_WORKER_ROLE"] = "attacker-selected-role"
    _replace_sensitive_environment(monkeypatch, environ)

    composed_roles: list[str] = []
    bounded_steps: list[object] = []
    sentinel_runtime = _SentinelRuntime(role)

    def compose_production_runtime(config: _RuntimeConfig) -> _ComposedRuntime:
        composed_roles.append(config.role)
        return sentinel_runtime

    def run_once(runtime: _ComposedRuntime) -> None:
        bounded_steps.append(runtime)
        return None

    runtime_module = cast(ModuleType, surface)
    monkeypatch.setattr(
        runtime_module,
        "compose_production_runtime",
        compose_production_runtime,
    )
    monkeypatch.setattr(runtime_module, "run_once", run_once)

    entry_point = _entry_points()[command].load()
    assert entry_point() == 0
    assert composed_roles == [role]
    assert bounded_steps == [sentinel_runtime]


class _SentinelRuntime:
    def __init__(self, role: str) -> None:
        self._role = role

    @property
    def role(self) -> str:
        return self._role

    @property
    def capability_names(self) -> tuple[str, ...]:
        return ()


def _production_surface() -> _ProductionSurface:
    module = _runtime_module()
    required = (
        "RuntimeConfig",
        "build_production_ports",
        "compose_production_runtime",
        "dispatch_role",
        "run_once",
    )
    missing = [name for name in required if not hasattr(module, name)]
    if missing:
        pytest.fail(
            "T281 production composition is missing: " + ", ".join(missing),
            pytrace=False,
        )
    return cast(_ProductionSurface, module)


def _runtime_module() -> ModuleType:
    try:
        return import_module("nodetrust_worker.runtime")
    except ModuleNotFoundError as error:
        if error.name not in {"nodetrust_worker", "nodetrust_worker.runtime"}:
            raise
        pytest.fail(
            "T281 requires the installed nodetrust_worker.runtime module",
            pytrace=False,
        )


def _entry_points() -> Mapping[str, _EntryPoint]:
    try:
        package = distribution("nodetrust-worker")
    except PackageNotFoundError:
        pytest.fail("T281 requires the installed nodetrust-worker distribution", pytrace=False)
    entry_points = {
        entry_point.name: entry_point
        for entry_point in package.entry_points
        if entry_point.group == "console_scripts"
    }
    assert set(entry_points) == set(_ENTRY_POINTS) | {"nodetrust-workbench-worker"}
    return cast(Mapping[str, _EntryPoint], entry_points)


def _accepted_environment(
    mailbox_root: Path,
    *,
    role: str,
    signing_key: Path,
) -> dict[str, str]:
    environ = {
        "NODETRUST_WORKER_ROLE": role,
        "NODETRUST_WORKER_MODE": "once",
        "NODETRUST_ENTITY_ID": "entity-acme",
        "NODETRUST_AS_OF": "2026-07-08",
        "NODETRUST_WORKER_POLL_SECONDS": "0",
    }
    environ.update(_typed_root_environment(mailbox_root, role=role))
    if role == "research-worker":
        retained_blob_root = mailbox_root / "retained-blobs"
        retained_blob_root.mkdir(parents=True, exist_ok=True)
        environ["NODETRUST_RETAINED_BLOB_ROOT"] = str(retained_blob_root)
    role_environment: Mapping[str, Mapping[str, str]] = {
        "planner": {
            "NODETRUST_PLANNER_DATABASE_URL": ("postgresql://nodetrust_planner@db/nodetrust"),
            "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST": ("https://planner-model.internal/v1"),
            "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
            "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
            "NODETRUST_PLANNER_API_KEY": "planner-api-key-for-t452",
        },
        "research-worker": {
            "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST": "https://source.internal/v1",
            "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST": (
                "https://extractor-model.internal/v1"
            ),
            "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
            "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
            "NODETRUST_EXTRACTOR_API_KEY": "extractor-api-key-for-t452",
        },
        "claimset-signer": {
            "NODETRUST_SIGNING_KEY_ID": "claimset-2026-09",
            "NODETRUST_SIGNING_KEY_PATH": str(signing_key),
        },
        "committer": {
            "NODETRUST_COMMITTER_DATABASE_URL": ("postgresql://nodetrust_committer@db/nodetrust"),
            "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": ("https://judge-model.internal/v1"),
            "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
            "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
            "NODETRUST_JUDGE_API_KEY": "judge-api-key-for-t452",
        },
        "projector": {
            "NODETRUST_PROJECTOR_DATABASE_URL": ("postgresql://nodetrust_projector@db/nodetrust"),
            "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST": "bolt://neo4j.internal:7687",
            "NODETRUST_GRAPH_USERNAME": "nodetrust_projector",
            "NODETRUST_GRAPH_PASSWORD": "projection-secret",
        },
    }
    environ.update(role_environment[role])
    return environ


def _typed_root_environment(mailbox_root: Path, *, role: str) -> dict[str, str]:
    root_names: Mapping[str, tuple[str, ...]] = {
        "planner": ("research-task",),
        "research-worker": ("research-task", "evidence-pack", "unsigned-claimset"),
        "claimset-signer": ("unsigned-claimset", "signed-claimset"),
        "committer": ("signed-claimset",),
        "projector": (),
    }
    variables = {
        "research-task": "NODETRUST_RESEARCH_TASK_MAILBOX_ROOT",
        "evidence-pack": "NODETRUST_EVIDENCE_PACK_MAILBOX_ROOT",
        "unsigned-claimset": "NODETRUST_UNSIGNED_CLAIMSET_MAILBOX_ROOT",
        "signed-claimset": "NODETRUST_SIGNED_CLAIMSET_MAILBOX_ROOT",
    }
    configured = {
        variables[root_name]: mailbox_root / root_name
        for root_name in root_names[role]
    }
    configured["NODETRUST_OPERATIONAL_CHECKPOINT_ROOT"] = (
        mailbox_root / "operational-checkpoint"
    )
    for path in configured.values():
        path.mkdir(parents=True, exist_ok=True)
    return {name: str(path) for name, path in configured.items()}


def _replace_sensitive_environment(
    monkeypatch: pytest.MonkeyPatch,
    values: Mapping[str, str],
) -> None:
    for key in _SENSITIVE_ENVIRONMENT_KEYS:
        monkeypatch.delenv(key, raising=False)
    for key in tuple(os.environ):
        if key.startswith("NODETRUST_"):
            monkeypatch.delenv(key, raising=False)
    for key, value in values.items():
        monkeypatch.setenv(key, value)


def _has_operations(port: object, *operations: str) -> bool:
    return all(callable(getattr(port, operation, None)) for operation in operations)


def _looks_like_test_double(port: object) -> bool:
    identity = f"{type(port).__module__}.{type(port).__qualname__}".casefold()
    return any(marker in identity for marker in ("fake", "stub", "testdouble", "mock"))


def _assert_database_free(ports: Mapping[str, object]) -> None:
    forbidden_names = ("connection", "cursor", "database", "database_url", "dsn", "engine")
    for name, port in ports.items():
        identity = f"{type(port).__module__}.{type(port).__qualname__}".casefold()
        assert "psycopg" not in identity and "sqlalchemy" not in identity
        exposed = {attribute.casefold() for attribute in dir(port)}
        assert not exposed.intersection(forbidden_names), (
            f"{name} exposes a database handle in an attacker-controlled process"
        )


def _assert_network_free(ports: Mapping[str, object]) -> None:
    forbidden_names = {
        "http_client",
        "network_client",
        "socket",
        "source",
        "transport",
        "url_fetcher",
        "urlopen",
    }
    for name, port in ports.items():
        exposed = {attribute.casefold() for attribute in dir(port)}
        assert not exposed.intersection(forbidden_names), (
            f"{name} exposes network capability in the isolated signer process"
        )
