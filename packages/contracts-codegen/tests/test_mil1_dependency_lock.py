"""ARC-008 contract tests for the centrally locked MIL-1 toolchain.

The dependency manifest is architecture: each external capability belongs to
the package that owns that boundary, while the root ``uv.lock`` makes the
resolved environment reproducible.  These tests use only CPython 3.12's
standard-library TOML parser and fail with dependency-specific assertions.
"""

from __future__ import annotations

import re
import tomllib
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import cast

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


def _discover_python_projects() -> tuple[str, ...]:
    """Every `packages/*` or `apps/*` directory with its own `pyproject.toml`. Kept local
    (not imported from `test_python_workspace.py`, a different test module in the same
    package) rather than shared, since the logic is a stable five-line glob unlikely to
    itself drift — unlike the hardcoded project *list* this replaces, which had silently
    diverged from disk once already (see that file's matching docstring, 2026-09-18).
    """

    projects: list[str] = []
    for parent in ("packages", "apps"):
        for manifest in sorted((REPOSITORY_ROOT / parent).glob("*/pyproject.toml")):
            projects.append(f"{parent}/{manifest.parent.name}")
    return tuple(projects)


PYTHON_PROJECTS = _discover_python_projects()


@dataclass(frozen=True)
class Pin:
    """One exact external distribution requirement."""

    version: str
    extras: frozenset[str] = frozenset()


EXPECTED_BY_OWNER: dict[str, dict[str, Pin]] = {
    "packages/contracts-codegen": {
        "pydantic": Pin("2.13.5"),
        "jsonschema": Pin("4.26.0"),
    },
    "packages/domain": {
        "icontract": Pin("2.7.3"),
    },
    "apps/api": {
        "fastapi": Pin("0.141.1"),
        "uvicorn": Pin("0.52.4"),
    },
    "apps/worker": {
        "pydantic-settings": Pin("2.15.0"),
    },
    "packages/storage": {
        "psycopg": Pin("3.3.5", frozenset({"binary"})),
        "pgvector": Pin("0.5.0"),
        "sqlalchemy": Pin("2.0.52"),
        "alembic": Pin("1.19.2"),
        "sqlglot": Pin("30.18.0"),
    },
    "packages/graph-projection": {
        "neo4j": Pin("6.3.0"),
    },
    "packages/models": {
        "litellm": Pin("1.100.0"),
    },
    "packages/orchestration": {
        "cryptography": Pin("50.0.1"),
        "rfc8785": Pin("0.1.4"),
    },
    "packages/observability": {
        "opentelemetry-api": Pin("1.44.0"),
        "opentelemetry-sdk": Pin("1.44.0"),
        "opentelemetry-exporter-otlp": Pin("1.44.0"),
        "langfuse": Pin("4.15.1"),
    },
    "packages/sources": {
        "httpx": Pin("0.28.1"),
    },
    "apps/cli": {
        "typer": Pin("0.27.2"),
    },
}

TEST_TOOLS = frozenset(
    {
        "hypothesis",
        "import-linter",
        "mypy",
        "pytest",
        "pytest-bdd",
        "ruff",
    }
)

DEFERRED_DISTRIBUTIONS = frozenset(
    {
        "crewai",
        "deep-agent",
        "deepagents",
        "gpt-researcher",
        "ragas",
        "splink",
    }
)

PIN_PATTERN = re.compile(
    r"^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)"
    r"(?:\[(?P<extras>[A-Za-z0-9._,-]+)\])?"
    r"==(?P<version>[^\s;]+)\s*$"
)
NAME_PATTERN = re.compile(r"^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)")


def _normalise_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).casefold()


def _required_table(test: unittest.TestCase, value: object, context: str) -> dict[str, object]:
    test.assertIsInstance(value, dict, f"{context} must be a TOML table")
    table = cast(dict[object, object], value)
    test.assertTrue(
        all(isinstance(key, str) for key in table),
        f"{context} must use string keys",
    )
    return cast(dict[str, object], table)


def _required_string_list(test: unittest.TestCase, value: object, context: str) -> list[str]:
    test.assertIsInstance(value, list, f"{context} must be a TOML array")
    values = cast(list[object], value)
    test.assertTrue(
        all(isinstance(item, str) for item in values),
        f"{context} must contain requirement strings only",
    )
    return cast(list[str], values)


def _load_toml(test: unittest.TestCase, relative_path: str) -> dict[str, object]:
    path = REPOSITORY_ROOT / relative_path
    test.assertTrue(path.is_file(), f"ARC-008 requires committed {relative_path}")
    try:
        with path.open("rb") as stream:
            parsed: object = tomllib.load(stream)
    except tomllib.TOMLDecodeError as error:
        test.fail(f"{relative_path} must be valid TOML: {error}")
    return _required_table(test, parsed, relative_path)


def _requirement_name(test: unittest.TestCase, requirement: str, context: str) -> str:
    match = NAME_PATTERN.match(requirement)
    test.assertIsNotNone(match, f"{context} has invalid requirement {requirement!r}")
    if match is None:
        raise AssertionError("unreachable after assertIsNotNone")
    return _normalise_name(match.group("name"))


def _exact_pin(test: unittest.TestCase, requirement: str, context: str) -> tuple[str, Pin]:
    match = PIN_PATTERN.fullmatch(requirement)
    test.assertIsNotNone(
        match,
        f"{context} dependency {requirement!r} must use one exact '==' pin",
    )
    if match is None:
        raise AssertionError("unreachable after assertIsNotNone")
    extras_text = match.group("extras")
    extras = (
        frozenset(_normalise_name(extra) for extra in extras_text.split(","))
        if extras_text
        else frozenset()
    )
    return (
        _normalise_name(match.group("name")),
        Pin(version=match.group("version"), extras=extras),
    )


def _project_requirements(test: unittest.TestCase, project: str) -> list[str]:
    manifest = _load_toml(test, f"{project}/pyproject.toml")
    project_table = _required_table(
        test,
        manifest.get("project"),
        f"{project}/pyproject.toml [project]",
    )
    return _required_string_list(
        test,
        project_table.get("dependencies"),
        f"{project}/pyproject.toml [project].dependencies",
    )


def _expected_names() -> frozenset[str]:
    return frozenset(name for dependencies in EXPECTED_BY_OWNER.values() for name in dependencies)


class MilestoneOneDependencyContract(unittest.TestCase):
    """MIL-1 capabilities must be pinned once, owned once, and locked."""

    def test_each_mil1_dependency_is_exactly_pinned_by_its_owner(self) -> None:
        for owner, expected_dependencies in EXPECTED_BY_OWNER.items():
            requirements = _project_requirements(self, owner)
            by_name = {
                _requirement_name(self, requirement, owner): requirement
                for requirement in requirements
                if _requirement_name(self, requirement, owner) in expected_dependencies
            }
            for name, expected_pin in expected_dependencies.items():
                self.assertIn(
                    name,
                    by_name,
                    f"{owner} must directly own {name} for its MIL-1 boundary",
                )
                actual_name, actual_pin = _exact_pin(self, by_name[name], owner)
                self.assertEqual(actual_name, name)
                self.assertEqual(
                    actual_pin,
                    expected_pin,
                    f"{owner} must pin {name} with the accepted version and extras",
                )

    def test_mil1_dependencies_do_not_leak_into_another_package(self) -> None:
        expected_names = _expected_names()
        actual_owners: dict[str, set[str]] = {name: set() for name in expected_names}
        for project in PYTHON_PROJECTS:
            for requirement in _project_requirements(self, project):
                name = _requirement_name(self, requirement, project)
                if name in actual_owners:
                    actual_owners[name].add(project)

        for intended_owner, dependencies in EXPECTED_BY_OWNER.items():
            for name in dependencies:
                self.assertEqual(
                    actual_owners[name],
                    {intended_owner},
                    f"{name} belongs only at the {intended_owner} boundary",
                )

    def test_uv_lock_contains_every_accepted_mil1_version(self) -> None:
        lock = _load_toml(self, "uv.lock")
        raw_packages = lock.get("package")
        self.assertIsInstance(raw_packages, list, "uv.lock must contain [[package]] entries")
        package_values = cast(list[object], raw_packages)

        locked_versions: dict[str, set[str]] = {}
        for index, raw_package in enumerate(package_values):
            package = _required_table(self, raw_package, f"uv.lock package[{index}]")
            name = package.get("name")
            version = package.get("version")
            if not isinstance(name, str):
                self.fail(f"uv.lock package[{index}] needs a name")
            if not isinstance(version, str):
                self.fail(f"uv.lock package[{index}] needs a resolved version")
            locked_versions.setdefault(_normalise_name(name), set()).add(version)

        for owner_dependencies in EXPECTED_BY_OWNER.values():
            for name, expected_pin in owner_dependencies.items():
                self.assertEqual(
                    locked_versions.get(name, set()),
                    {expected_pin.version},
                    f"uv.lock must resolve {name} only at {expected_pin.version}",
                )

    def test_test_tooling_remains_in_the_named_dev_group_with_exact_pins(self) -> None:
        root = _load_toml(self, "pyproject.toml")
        groups = _required_table(
            self,
            root.get("dependency-groups"),
            "pyproject.toml [dependency-groups]",
        )
        dev_requirements = _required_string_list(
            self,
            groups.get("dev"),
            "pyproject.toml dependency-groups.dev",
        )
        dev_by_name = {
            _requirement_name(self, requirement, "dependency-groups.dev"): requirement
            for requirement in dev_requirements
        }

        self.assertEqual(
            TEST_TOOLS - dev_by_name.keys(),
            set(),
            "the named dev group must retain every required test/quality tool",
        )
        for tool in TEST_TOOLS:
            actual_name, pin = _exact_pin(
                self,
                dev_by_name[tool],
                "dependency-groups.dev",
            )
            self.assertEqual(actual_name, tool)
            self.assertTrue(pin.version, f"{tool} must have a non-empty exact version")

    def test_deferred_research_and_evaluation_frameworks_are_not_in_mil1(self) -> None:
        direct_names: set[str] = set()
        for project in PYTHON_PROJECTS:
            direct_names.update(
                _requirement_name(self, requirement, project)
                for requirement in _project_requirements(self, project)
            )

        root = _load_toml(self, "pyproject.toml")
        groups = _required_table(
            self,
            root.get("dependency-groups"),
            "pyproject.toml [dependency-groups]",
        )
        for group_name, raw_requirements in groups.items():
            requirements = _required_string_list(
                self,
                raw_requirements,
                f"pyproject.toml dependency-groups.{group_name}",
            )
            direct_names.update(
                _requirement_name(
                    self,
                    requirement,
                    f"dependency-groups.{group_name}",
                )
                for requirement in requirements
            )

        self.assertEqual(
            direct_names & DEFERRED_DISTRIBUTIONS,
            set(),
            "GPT Researcher, CrewAI/deep-agent, Splink, and RAGAS are deferred after MIL-1",
        )


if __name__ == "__main__":
    unittest.main()
