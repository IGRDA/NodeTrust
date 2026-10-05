"""T295/T334 fitness contract for public production adapter composition.

ARC-008 makes each package root its public surface.  The worker may select and
wire capabilities, but the adapter-owning package must retain construction of
database, graph, and signing dependencies.  These tests keep that ownership
mechanically visible while preserving ARC-003's fixed process boundaries.
"""

from __future__ import annotations

import ast
from collections.abc import Mapping
from importlib import import_module
from importlib.metadata import PackageNotFoundError, distribution
from importlib.util import find_spec
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast

import pytest

_RUN_CONFIG_PATH = (
    Path(__file__).resolve().parents[3] / "experiments/configs/m1-synthetic.json"
)
_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
_MODEL_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"


class _RuntimeConfig(Protocol):
    role: str


class _RuntimeConfigFactory(Protocol):
    def from_env(self, environ: Mapping[str, str]) -> _RuntimeConfig: ...


class _ProductionSurface(Protocol):
    RuntimeConfig: _RuntimeConfigFactory

    def build_production_ports(self, config: _RuntimeConfig) -> Mapping[str, object]: ...


_EXPECTED_CAPABILITIES: Mapping[str, frozenset[str]] = {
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

_REQUIRED_PUBLIC_FACTORY_CALLS = frozenset(
    {
        "nodetrust_storage.create_planner_database_port",
        "nodetrust_storage.create_committer_database_port",
        "nodetrust_storage.create_projector_database_port",
        "nodetrust_graph_projection.create_neo4j_runtime",
        "nodetrust_orchestration.create_claimset_signer",
    }
)

_FORBIDDEN_DRIVER_PACKAGES = frozenset({"cryptography", "neo4j", "psycopg"})
_DATABASE_SURFACE = frozenset(
    {
        "connect",
        "connection",
        "connector",
        "cursor",
        "database",
        "database_url",
        "dsn",
        "engine",
        "execute",
        "raw_connection",
    }
)
_SOURCE_OR_WEB_SURFACE = frozenset(
    {
        "browse",
        "fetch",
        "fetch_url",
        "search",
        "source",
        "url_fetcher",
        "urlopen",
        "web_client",
    }
)


def test_t295_production_composition_calls_only_public_adapter_factories() -> None:
    tree = _production_ports_tree()
    imports = _imports(tree)
    private_cross_package_imports = sorted(
        module
        for module in imports
        if module.startswith("nodetrust_")
        and not module.startswith("nodetrust_worker")
        and "." in module
    )
    assert private_cross_package_imports == [], (
        "ARC-008 requires cross-package imports through package roots; private imports: "
        + ", ".join(private_cross_package_imports)
    )
    private_dynamic_imports = sorted(
        module
        for module in _dynamic_import_targets(tree)
        if module.startswith("nodetrust_")
        and not module.startswith("nodetrust_worker")
        and "." in module
    )
    assert private_dynamic_imports == [], (
        "ARC-008 also prohibits dynamically resolving package internals: "
        + ", ".join(private_dynamic_imports)
    )

    factory_calls = _qualified_call_names(tree)
    missing = sorted(_REQUIRED_PUBLIC_FACTORY_CALLS - factory_calls)
    assert missing == [], (
        "T295 requires production composition to delegate construction to these public "
        "package factories: " + ", ".join(missing)
    )


def test_t295_worker_neither_imports_nor_resolves_adapter_drivers() -> None:
    tree = _production_ports_tree()
    imported_roots = {module.partition(".")[0] for module in _imports(tree)}
    forbidden_imports = sorted(imported_roots & _FORBIDDEN_DRIVER_PACKAGES)
    assert forbidden_imports == [], (
        "adapter drivers belong to their packages, not the worker: " + ", ".join(forbidden_imports)
    )

    dynamic_imports = sorted(
        {target.partition(".")[0] for target in _dynamic_import_targets(tree)}
        & _FORBIDDEN_DRIVER_PACKAGES
    )
    assert dynamic_imports == [], (
        "the worker must not dynamically resolve adapter drivers: " + ", ".join(dynamic_imports)
    )

    try:
        requirements = distribution("nodetrust-worker").requires or ()
    except PackageNotFoundError:
        pytest.fail("T295 requires the installed nodetrust-worker distribution", pytrace=False)
    requirement_names = {
        requirement.partition(";")[0]
        .partition("[")[0]
        .partition("==")[0]
        .partition(">=")[0]
        .partition("<=")[0]
        .partition("~=")[0]
        .partition("!=")[0]
        .strip()
        .casefold()
        .replace("_", "-")
        for requirement in requirements
    }
    forbidden_dependencies = sorted(requirement_names & _FORBIDDEN_DRIVER_PACKAGES)
    assert forbidden_dependencies == [], (
        "driver dependencies must remain owned by adapter packages: "
        + ", ".join(forbidden_dependencies)
    )


def test_t334_arc_003_public_factory_refactor_preserves_fixed_role_capabilities(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _production_surface()
    signing_key = ed25519_signing_key
    ports_by_role: dict[str, Mapping[str, object]] = {}

    for role, expected in _EXPECTED_CAPABILITIES.items():
        config = surface.RuntimeConfig.from_env(
            _accepted_environment(
                tmp_path / "mailbox",
                role=role,
                signing_key=signing_key,
            )
        )
        ports = surface.build_production_ports(config)
        ports_by_role[role] = ports
        assert frozenset(ports) == expected

    _assert_absent_surface(ports_by_role["research-worker"], _DATABASE_SURFACE)
    _assert_absent_surface(ports_by_role["claimset-signer"], _DATABASE_SURFACE)
    _assert_absent_surface(ports_by_role["claimset-signer"], _SOURCE_OR_WEB_SURFACE)
    _assert_absent_surface(ports_by_role["committer"], _SOURCE_OR_WEB_SURFACE)
    assert "source" not in ports_by_role["planner"]
    assert "mailbox" in ports_by_role["planner"]
    assert "mailbox" not in ports_by_role["projector"]


def _production_ports_tree() -> ast.Module:
    module_spec = find_spec("nodetrust_worker.production_ports")
    assert module_spec is not None and module_spec.origin is not None, (
        "T295 requires nodetrust_worker.production_ports"
    )
    source_path = Path(module_spec.origin)
    return ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))


def _imports(tree: ast.AST) -> frozenset[str]:
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            modules.add(node.module)
    return frozenset(modules)


def _qualified_call_names(tree: ast.AST) -> frozenset[str]:
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound_name = alias.asname or alias.name.partition(".")[0]
                aliases[bound_name] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"

    calls: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            qualified = _qualified_name(node.func, aliases)
            if qualified is not None:
                calls.add(qualified)
    return frozenset(calls)


def _qualified_name(node: ast.expr, aliases: Mapping[str, str]) -> str | None:
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        parent = _qualified_name(node.value, aliases)
        return None if parent is None else f"{parent}.{node.attr}"
    return None


def _dynamic_import_targets(tree: ast.AST) -> frozenset[str]:
    aliases: dict[str, str] = {"__import__": "__import__"}
    constants: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                aliases[alias.asname or alias.name.partition(".")[0]] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
        elif (
            isinstance(node, (ast.Assign, ast.AnnAssign))
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            assignment_targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in assignment_targets:
                if isinstance(target, ast.Name):
                    constants[target.id] = node.value.value

    resolvers = {
        "__import__",
        "importlib.import_module",
        "importlib.util.find_spec",
        "importlib.find_spec",
        "pkgutil.find_loader",
    }
    resolved_targets: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = _qualified_name(node.func, aliases)
        if callee not in resolvers or not node.args:
            continue
        argument = node.args[0]
        value: str | None = None
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
            value = argument.value
        elif isinstance(argument, ast.Name):
            value = constants.get(argument.id)
        if value is not None:
            resolved_targets.add(value)
    return frozenset(resolved_targets)


def _assert_absent_surface(
    ports: Mapping[str, object],
    forbidden: frozenset[str],
) -> None:
    assert not set(ports).intersection(forbidden)
    for capability_name, port in ports.items():
        exposed = {name.casefold() for name in dir(port)}
        leaked = sorted(exposed.intersection(forbidden))
        assert leaked == [], f"{capability_name} exposes forbidden capabilities: {leaked}"


def _production_surface() -> _ProductionSurface:
    module: ModuleType = import_module("nodetrust_worker.runtime")
    required = ("RuntimeConfig", "build_production_ports")
    missing = [name for name in required if not hasattr(module, name)]
    assert missing == [], "T295 worker production surface is missing: " + ", ".join(missing)
    return cast(_ProductionSurface, module)


def _accepted_environment(
    mailbox_root: Path,
    *,
    role: str,
    signing_key: Path,
) -> dict[str, str]:
    environment = {
        "NODETRUST_WORKER_ROLE": role,
        "NODETRUST_WORKER_MODE": "once",
        "NODETRUST_ENTITY_ID": "entity-acme",
        "NODETRUST_AS_OF": "2026-09-08",
        "NODETRUST_WORKER_POLL_SECONDS": "0",
    }
    environment.update(_typed_root_environment(mailbox_root, role=role))
    if role == "research-worker":
        retained_blob_root = mailbox_root / "retained-blobs"
        retained_blob_root.mkdir(parents=True, exist_ok=True)
        environment["NODETRUST_RETAINED_BLOB_ROOT"] = str(retained_blob_root)
    role_environment: Mapping[str, Mapping[str, str]] = {
        "planner": {
            "NODETRUST_PLANNER_DATABASE_URL": "postgresql://nodetrust_planner@db/nodetrust",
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
            "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": "https://judge-model.internal/v1",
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
    environment.update(role_environment[role])
    return environment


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
