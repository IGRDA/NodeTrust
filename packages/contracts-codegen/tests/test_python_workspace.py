"""Contract tests for the ARC-008 Python workspace bootstrap.

These tests intentionally use only the Python 3.9 standard library so the RED
run can execute before the repository's pinned CPython and uv workspace exist.
"""

from __future__ import annotations

import fnmatch
import re
import unittest
from collections.abc import Iterable
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


def _discover_python_projects() -> tuple[str, ...]:
    """Every `packages/*` or `apps/*` directory with its own `pyproject.toml` — the same
    "real project, possibly still a source-less placeholder" criterion ARC-008 uses for
    `apps/mcp-server`. This used to be a hand-maintained tuple, duplicated verbatim in
    `test_mil1_dependency_lock.py`; removing a package meant remembering to edit both
    (found the hard way — see `packages/ner`/`packages/research`/`packages/extraction`/
    `packages/worldclock`'s removal, 2026-09-18). Deriving it from disk here means the two
    files can never drift apart again, and this file stays stdlib-only (its own docstring's
    constraint) since `pathlib.Path.glob` needs nothing else.
    """

    projects: list[str] = []
    for parent in ("packages", "apps"):
        for manifest in sorted((REPOSITORY_ROOT / parent).glob("*/pyproject.toml")):
            projects.append(f"{parent}/{manifest.parent.name}")
    return tuple(projects)


PYTHON_PROJECTS = _discover_python_projects()

APP_ENTRY_POINTS = {
    "apps/api": {"nodetrust-api"},
    "apps/worker": {
        "nodetrust-workbench-worker",
        "nodetrust-planner",
        "nodetrust-research-worker",
        "nodetrust-claimset-signer",
        "nodetrust-committer",
        "nodetrust-projector",
    },
    "apps/mcp-server": {"nodetrust-mcp"},
    "apps/cli": {"nodetrust"},
}


def _required_text(test: unittest.TestCase, relative_path: str) -> str:
    path = REPOSITORY_ROOT / relative_path
    test.assertTrue(path.is_file(), f"ARC-008 requires committed {relative_path}")
    text = path.read_text(encoding="utf-8")
    test.assertTrue(text.strip(), f"ARC-008 requires non-empty {relative_path}")
    return text


def _toml_section(text: str, section_name: str) -> str:
    match = re.search(
        rf"(?ms)^\[{re.escape(section_name)}\]\s*$\n(.*?)(?=^\[|\Z)", text
    )
    return match.group(1) if match else ""


def _toml_array(section: str, key: str) -> list[str]:
    match = re.search(
        rf"(?ms)^\s*{re.escape(key)}\s*=\s*\[(.*?)\]", section
    )
    if not match:
        return []
    return re.findall(r"['\"]([^'\"]+)['\"]", match.group(1))


def _toml_scalar(section: str, key: str) -> str:
    match = re.search(
        rf"(?m)^\s*{re.escape(key)}\s*=\s*['\"]([^'\"]+)['\"]\s*$",
        section,
    )
    return match.group(1) if match else ""


def _toml_keys(section: str) -> dict[str, str]:
    entries: dict[str, str] = {}
    for match in re.finditer(
        r"(?m)^\s*(?:['\"]([^'\"]+)['\"]|([A-Za-z0-9_.-]+))\s*=\s*(.+?)\s*$",
        section,
    ):
        entries[match.group(1) or match.group(2)] = match.group(3)
    return entries


def _member_covers(project: str, member_patterns: Iterable[str]) -> bool:
    return any(
        project == pattern.rstrip("/") or fnmatch.fnmatchcase(project, pattern)
        for pattern in member_patterns
    )


class PythonWorkspaceContract(unittest.TestCase):
    """ARC-008 must make every Python component one reproducible workspace."""

    def test_cpython_3_12_13_is_pinned_for_the_workspace(self) -> None:
        version = _required_text(self, ".python-version").strip()
        self.assertIn(
            version,
            {"3.12.13", "cpython-3.12.13"},
            "the workspace interpreter must be CPython 3.12.13 exactly",
        )

    def test_uv_discovers_every_planned_python_project_as_a_workspace_source(
        self,
    ) -> None:
        root_manifest = _required_text(self, "pyproject.toml")
        workspace = _toml_section(root_manifest, "tool.uv.workspace")
        members = _toml_array(workspace, "members")
        self.assertTrue(members, "[tool.uv.workspace] must declare members")

        uncovered = [
            project
            for project in PYTHON_PROJECTS
            if not _member_covers(project, members)
        ]
        self.assertEqual(
            uncovered,
            [],
            "every planned Python package and app must be covered by uv workspace members",
        )

        project_names: dict[str, str] = {}
        for project in PYTHON_PROJECTS:
            manifest = _required_text(self, f"{project}/pyproject.toml")
            name = _toml_scalar(_toml_section(manifest, "project"), "name")
            self.assertTrue(name, f"{project}/pyproject.toml must declare [project].name")
            project_names[project] = name

        self.assertEqual(
            len(set(project_names.values())),
            len(project_names),
            "workspace project names must be unique",
        )

        sources = _toml_keys(_toml_section(root_manifest, "tool.uv.sources"))
        missing_sources = [
            name
            for name in project_names.values()
            if not re.search(r"\bworkspace\s*=\s*true\b", sources.get(name, ""))
        ]
        self.assertEqual(
            missing_sources,
            [],
            "every workspace project must be discoverable through a workspace=true uv source",
        )

    def test_uv_lock_covers_every_workspace_distribution(self) -> None:
        lock = _required_text(self, "uv.lock")
        locked_names = set(
            re.findall(r"(?m)^name\s*=\s*['\"]([^'\"]+)['\"]\s*$", lock)
        )

        missing = []
        for project in PYTHON_PROJECTS:
            manifest = _required_text(self, f"{project}/pyproject.toml")
            name = _toml_scalar(_toml_section(manifest, "project"), "name")
            self.assertTrue(name, f"{project} must declare a distribution name")
            if name not in locked_names:
                missing.append(name)

        self.assertEqual(
            missing,
            [],
            "uv.lock must include every local workspace distribution",
        )

    def test_each_runnable_python_app_declares_its_public_entry_points(self) -> None:
        for app, required_commands in APP_ENTRY_POINTS.items():
            manifest = _required_text(self, f"{app}/pyproject.toml")
            scripts = _toml_keys(_toml_section(manifest, "project.scripts"))
            self.assertTrue(scripts, f"{app} must declare [project.scripts]")
            self.assertEqual(
                scripts.keys(),
                required_commands,
                f"{app}'s [project.scripts] and this roster have drifted apart — "
                "a subset check here previously let a real entry point "
                "(nodetrust-claimset-signer) go unlisted silently",
            )
            for command in required_commands:
                target = scripts[command].strip().strip("'\"")
                self.assertRegex(
                    target,
                    r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*$",
                    f"{command} must resolve to a Python module:function target",
                )

    def test_packages_and_apps_use_agents_briefs_without_readme_duplication(self) -> None:
        missing_briefs = [
            project
            for project in PYTHON_PROJECTS
            if not (REPOSITORY_ROOT / project / "AGENTS.md").is_file()
        ]
        duplicated_readmes = [
            project
            for project in PYTHON_PROJECTS
            if (REPOSITORY_ROOT / project / "README.md").exists()
        ]
        self.assertEqual(
            missing_briefs,
            [],
            "each package/app boundary must be explained by its AGENTS.md",
        )
        self.assertEqual(
            duplicated_readmes,
            [],
            "package-local README files duplicate the authoritative AGENTS.md brief",
        )

    def test_uv_sources_has_no_stale_workspace_entries(self) -> None:
        """The reverse of `test_uv_discovers_every_planned_python_project_as_a_workspace_source`'s
        `missing_sources` check: that one catches a real project with no `[tool.uv.sources]`
        entry, but not the opposite — an entry left behind for a project that no longer
        exists. `[tool.mypy] mypy_path` had exactly this staleness once already (four
        entries for deleted packages, caught only by a full test-suite run, 2026-09-18).
        """

        root_manifest = _required_text(self, "pyproject.toml")
        sources = _toml_keys(_toml_section(root_manifest, "tool.uv.sources"))
        workspace_source_names = {
            name
            for name, value in sources.items()
            if re.search(r"\bworkspace\s*=\s*true\b", value)
        }

        real_names: set[str] = set()
        for project in PYTHON_PROJECTS:
            manifest = _required_text(self, f"{project}/pyproject.toml")
            name = _toml_scalar(_toml_section(manifest, "project"), "name")
            self.assertTrue(name, f"{project} must declare a distribution name")
            real_names.add(name)

        self.assertEqual(
            workspace_source_names - real_names,
            set(),
            "[tool.uv.sources] names a workspace project that no longer exists",
        )

    def test_mypy_path_covers_exactly_the_importable_workspace_sources(self) -> None:
        root_manifest = _required_text(self, "pyproject.toml")
        mypy_path = _toml_array(_toml_section(root_manifest, "tool.mypy"), "mypy_path")

        expected_src_dirs = {
            f"{project}/src"
            for project in PYTHON_PROJECTS
            if (REPOSITORY_ROOT / project / "src").is_dir()
        }
        # The one non-source-directory entry mypy_path legitimately carries: the generated
        # Pydantic bindings, which have no pyproject.toml of their own to be discovered by.
        generated_only = {"packages/contracts-codegen/generated/python"}

        self.assertEqual(
            set(mypy_path) - generated_only,
            expected_src_dirs,
            "[tool.mypy] mypy_path must list exactly the src/ directory of every importable "
            "workspace project (plus the generated-bindings entry), no more and no less",
        )



if __name__ == "__main__":
    unittest.main()
