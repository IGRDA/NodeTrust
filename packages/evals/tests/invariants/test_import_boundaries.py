"""Executable architecture boundaries for ARC-008, INV-063, and INV-067."""

from __future__ import annotations

import configparser
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
IMPORT_LINTER_CONFIG = REPOSITORY_ROOT / ".importlinter"

ROLE_CONTRACT = "inv063-role-independence"
DOMAIN_CONTRACT = "inv067-domain-isolation"
ADJUDICATION_SOURCES_CONTRACT = "inv067-adjudication-sources"
LAYER_GRAPH_CONTRACT = "inv067-closed-layer-graph"

ROLE_MODULES = {
    "nodetrust_worker.committer",
    "nodetrust_worker.planner",
    "nodetrust_worker.producer",
    "nodetrust_worker.projector",
}


def _run_import_linter(*contract_ids: str) -> None:
    executable = Path(sys.executable).with_name("lint-imports")
    environment = os.environ.copy()
    environment["NO_COLOR"] = "1"
    environment["PYTHONHASHSEED"] = "0"
    environment.pop("FORCE_COLOR", None)
    command = [
        str(executable),
        "--config",
        str(IMPORT_LINTER_CONFIG),
        "--no-cache",
    ]
    for contract_id in contract_ids:
        command.extend(("--contract", contract_id))

    completed = subprocess.run(
        command,
        cwd=REPOSITORY_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    output = "\n".join(part.strip() for part in (completed.stdout, completed.stderr) if part)
    assert completed.returncode == 0, (
        f"real import-linter execution failed for {', '.join(contract_ids)}:\n{output}"
    )


def _read_configuration() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    loaded = parser.read(IMPORT_LINTER_CONFIG, encoding="utf-8")
    assert loaded == [str(IMPORT_LINTER_CONFIG)], (
        "ARC-008 requires one repository-root .importlinter configuration"
    )
    return parser


def _contract_options(
    parser: configparser.ConfigParser,
    contract_id: str,
) -> Mapping[str, str]:
    section = f"importlinter:contract:{contract_id}"
    assert parser.has_section(section), f"missing import-linter contract {contract_id!r}"
    return dict(parser.items(section))


def _lines(value: str) -> tuple[str, ...]:
    return tuple(line.strip() for line in value.splitlines() if line.strip())


def _module_set(options: Mapping[str, str], option: str) -> set[str]:
    return set(_lines(options.get(option, "")))


def _assert_no_boundary_waiver(options: Mapping[str, str]) -> None:
    assert not options.get("ignore_imports", "").strip(), (
        "architectural invariants may not be bypassed with ignored imports"
    )
    assert options.get("unmatched_ignore_imports_alerting", "error").lower() == "error"


def _discover_importable_roots(parent: str) -> set[str]:
    roots: set[str] = set()
    for initializer in REPOSITORY_ROOT.glob(f"{parent}/*/src/*/__init__.py"):
        roots.add(initializer.parent.name)
    return roots


def _all_first_party_roots() -> set[str]:
    roots = _discover_importable_roots("packages") | _discover_importable_roots("apps")
    for initializer in REPOSITORY_ROOT.glob(
        "packages/*/generated/python/*/__init__.py",
    ):
        roots.add(initializer.parent.name)
    return roots


def _layer_members(raw_layers: str) -> tuple[tuple[str, ...], ...]:
    layers: list[tuple[str, ...]] = []
    for raw_layer in _lines(raw_layers):
        delimiter = "|" if "|" in raw_layer else ":" if ":" in raw_layer else None
        members = (raw_layer,) if delimiter is None else tuple(raw_layer.split(delimiter))
        normalized = tuple(member.strip().strip("()") for member in members)
        layers.append(normalized)
    return tuple(layers)


def test_t320_arc_008_inv_063_roles_are_independent_and_ledger_only() -> None:
    _run_import_linter(ROLE_CONTRACT)
    options = _contract_options(_read_configuration(), ROLE_CONTRACT)

    assert options.get("type") == "independence"
    assert _module_set(options, "modules") == ROLE_MODULES
    _assert_no_boundary_waiver(options)


def test_t320_arc_008_inv_067_domain_has_no_first_party_imports() -> None:
    _run_import_linter(DOMAIN_CONTRACT)
    options = _contract_options(_read_configuration(), DOMAIN_CONTRACT)

    assert options.get("type") == "forbidden"
    assert _module_set(options, "source_modules") == {"nodetrust_domain"}
    assert _module_set(options, "forbidden_modules") == (
        _all_first_party_roots() - {"nodetrust_domain"}
    )
    assert options.get("allow_indirect_imports", "false").lower() == "false"
    _assert_no_boundary_waiver(options)


def test_t320_arc_008_inv_067_forbidden_cross_package_edges_are_enforced() -> None:
    _run_import_linter(ADJUDICATION_SOURCES_CONTRACT)
    parser = _read_configuration()
    expected_contracts = {
        ADJUDICATION_SOURCES_CONTRACT: (
            {"nodetrust_adjudication"},
            {"nodetrust_sources"},
        ),
    }
    for contract_id, (sources, forbidden) in expected_contracts.items():
        options = _contract_options(parser, contract_id)
        assert options.get("type") == "forbidden"
        assert _module_set(options, "source_modules") == sources
        assert _module_set(options, "forbidden_modules") == forbidden
        assert options.get("allow_indirect_imports", "false").lower() == "false"
        _assert_no_boundary_waiver(options)


def test_t320_arc_008_inv_067_layer_graph_covers_every_python_root() -> None:
    _run_import_linter(LAYER_GRAPH_CONTRACT)
    parser = _read_configuration()
    options = _contract_options(parser, LAYER_GRAPH_CONTRACT)
    root_packages = _lines(parser.get("importlinter", "root_packages", fallback=""))
    expected_roots = _all_first_party_roots()
    layers = _layer_members(options.get("layers", ""))
    flattened_layers = tuple(module for layer in layers for module in layer)

    assert options.get("type") == "layers"
    assert set(root_packages) == expected_roots
    assert len(root_packages) == len(expected_roots), "root packages must be declared once"
    assert set(flattened_layers) == expected_roots
    assert len(flattened_layers) == len(expected_roots), "each root must occupy one layer"
    _assert_no_boundary_waiver(options)

    positions = {module: index for index, layer in enumerate(layers) for module in layer}
    app_roots = _discover_importable_roots("apps")
    package_roots = expected_roots - app_roots
    assert app_roots and package_roots
    assert all(
        positions[app_root] < positions[package_root]
        for app_root in app_roots
        for package_root in package_roots
    ), "apps may depend on packages, but packages must never depend on apps"
    assert positions["nodetrust_domain"] == max(positions.values())
