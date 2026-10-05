"""Contract tests for ARC-008's browser-only Node workspace.

The tests use only Python's standard library so they can prove RED before Node,
pnpm, or any JavaScript dependency has been installed.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, cast
from unittest.mock import patch

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


def _required_text(test: unittest.TestCase, relative_path: str) -> str:
    path = REPOSITORY_ROOT / relative_path
    test.assertTrue(path.is_file(), f"ARC-008 requires committed {relative_path}")
    text = path.read_text(encoding="utf-8")
    test.assertTrue(text.strip(), f"ARC-008 requires non-empty {relative_path}")
    return text


def _required_json(test: unittest.TestCase, relative_path: str) -> dict[str, Any]:
    text = _required_text(test, relative_path)
    try:
        value: object = json.loads(text)
    except json.JSONDecodeError as error:
        test.fail(f"{relative_path} must be valid JSON: {error}")
    test.assertIsInstance(value, dict, f"{relative_path} must contain a JSON object")
    return cast(dict[str, Any], value)


def _yaml_list(text: str, key: str) -> list[str]:
    header = re.search(rf"(?m)^{re.escape(key)}:\s*$", text)
    if not header:
        return []
    values: list[str] = []
    for line in text[header.end() :].splitlines():
        if line and not line[0].isspace():
            break
        match = re.match(r"\s+-\s+['\"]?([^'\"#]+?)['\"]?\s*(?:#.*)?$", line)
        if match:
            values.append(match.group(1).strip().rstrip("/"))
    return values


def _yaml_boolean_mapping(text: str, key: str) -> dict[str, bool]:
    """Return a small, root-level YAML boolean mapping without a parser dependency."""
    header = re.search(rf"(?m)^{re.escape(key)}:\s*$", text)
    if not header:
        return {}
    values: dict[str, bool] = {}
    for line in text[header.end() :].splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            break
        match = re.fullmatch(
            r"\s+['\"]?([^'\"#:]+?)['\"]?\s*:\s*(true|false)\s*(?:#.*)?",
            line,
        )
        if not match:
            continue
        values[match.group(1).strip()] = match.group(2) == "true"
    return values


class NodeWorkspaceContract(unittest.TestCase):
    """ARC-008 gives browser TypeScript a pinned, isolated pnpm workspace."""

    def test_required_json_rejects_malformed_fixture_and_restores_repository_root(self) -> None:
        with TemporaryDirectory() as temporary_directory:
            fixture_root = Path(temporary_directory)
            (fixture_root / "malformed.json").write_text("{", encoding="utf-8")
            with patch.object(sys.modules[__name__], "REPOSITORY_ROOT", fixture_root):
                with self.assertRaisesRegex(
                    AssertionError,
                    r"malformed\.json must be valid JSON:",
                ):
                    _required_json(self, "malformed.json")

    def test_node_24_20_0_lts_and_pnpm_11_25_0_are_pinned(self) -> None:
        node_version = _required_text(self, ".node-version").strip()
        self.assertEqual(
            node_version,
            "24.20.0",
            "the Node runtime must be pinned to the 24.20.0 LTS patch release",
        )

        root_package = _required_json(self, "package.json")
        self.assertTrue(root_package.get("private"), "the monorepo root must not publish")
        self.assertEqual(
            root_package.get("packageManager"),
            "pnpm@11.25.0",
            "Corepack must select pnpm 11.25.0 exactly",
        )
        self.assertEqual(
            root_package.get("engines", {}).get("node"),
            "24.20.0",
            "package metadata must reject a different Node release",
        )
        self.assertEqual(
            root_package.get("engines", {}).get("pnpm"),
            "11.25.0",
            "package metadata must reject a different pnpm release",
        )

    def test_pnpm_workspace_contains_the_browser_app_and_no_server_runtime(self) -> None:
        workspace = _required_text(self, "pnpm-workspace.yaml")
        members = _yaml_list(workspace, "packages")
        self.assertEqual(
            members,
            ["apps/web"],
            "only the browser app belongs to the TypeScript workspace",
        )

        web_package = _required_json(self, "apps/web/package.json")
        self.assertTrue(web_package.get("private"), "the browser app must not publish")

    def test_pnpm_workspace_approves_only_esbuild_for_frozen_bootstrap(self) -> None:
        """OPS-005 must bootstrap non-interactively without opening every build script."""
        workspace = _required_text(self, "pnpm-workspace.yaml")
        self.assertRegex(
            workspace,
            r"(?m)^engineStrict:\s*true\s*(?:#.*)?$",
            "the workspace must retain strict Node and pnpm engine enforcement",
        )
        self.assertEqual(
            _yaml_boolean_mapping(workspace, "allowBuilds"),
            {"esbuild": True},
            "the frozen local bootstrap may approve esbuild only; arbitrary dependency "
            "build scripts must remain denied",
        )

    def test_boolean_mapping_parser_handles_absence_comments_and_non_entries(self) -> None:
        self.assertEqual(_yaml_boolean_mapping("packages:\n  - apps/web\n", "allowBuilds"), {})
        self.assertEqual(
            _yaml_boolean_mapping(
                """allowBuilds:
  # esbuild is the sole approved native dependency.

  esbuild: true # Needed by Vite during frozen bootstrap.
  optional-helper: false
  invalid-scalar: truthy
next-root-key: retained
  ignored-after-root-key: true
""",
                "allowBuilds",
            ),
            {"esbuild": True, "optional-helper": False},
        )

    def test_yaml_list_returns_empty_when_the_requested_key_is_absent(self) -> None:
        self.assertEqual(_yaml_list("packages:\n  - apps/web\n", "catalog"), [])

    def test_pnpm_lock_records_workspace_and_frozen_install_command(self) -> None:
        lock = _required_text(self, "pnpm-lock.yaml")
        self.assertRegex(
            lock,
            r"(?m)^lockfileVersion:\s*['\"]?9\.0['\"]?\s*$",
            "pnpm 11 must commit its lockfile format metadata",
        )
        self.assertRegex(
            lock,
            r"(?m)^\s{2}['\"]?apps/web['\"]?:\s*(?:\{\s*\})?\s*$",
            "pnpm-lock.yaml must contain an apps/web workspace importer",
        )

        scripts = _required_json(self, "package.json").get("scripts", {})
        frozen_commands = [
            command
            for command in scripts.values()
            if isinstance(command, str)
            and re.search(r"\bpnpm\s+install\s+--frozen-lockfile\b", command)
        ]
        self.assertTrue(
            frozen_commands,
            "root scripts must expose a reproducible pnpm install --frozen-lockfile command",
        )

    def test_browser_e2e_runner_is_pinned_in_manifest_and_lock_resolution(self) -> None:
        """OPS-005 must make browser acceptance tests reproducible from a clean checkout."""
        web_package = _required_json(self, "apps/web/package.json")
        self.assertEqual(
            web_package.get("devDependencies", {}).get("playwright"),
            "1.58.2",
            "the browser app must declare the exact Playwright version used by its E2E tests",
        )

        lock = _required_text(self, "pnpm-lock.yaml")
        importer = re.search(
            r"(?ms)^  apps/web:\n(?P<contents>.*?)(?=^packages:)",
            lock,
        )
        self.assertIsNotNone(
            importer,
            "pnpm-lock.yaml must retain the browser workspace importer through packages",
        )
        importer_contents = cast(re.Match[str], importer).group("contents")
        self.assertRegex(
            importer_contents,
            r"(?m)^      playwright:\n        specifier: 1\.58\.2\n"
            r"        version: 1\.58\.2\s*$",
            "the browser workspace importer must resolve the declared Playwright version exactly",
        )
        self.assertRegex(
            lock,
            r"(?m)^  playwright@1\.58\.2:\n    resolution: ",
            "the lockfile must retain the exact Playwright package resolution",
        )

    def test_typescript_configuration_targets_browsers_not_node(self) -> None:
        config = _required_json(self, "apps/web/tsconfig.json")
        compiler = config.get("compilerOptions", {})
        libraries = {str(value).casefold() for value in compiler.get("lib", [])}
        declared_types = {
            str(value).casefold() for value in compiler.get("types", [])
        }

        self.assertIn("dom", libraries, "browser TypeScript must include DOM APIs")
        self.assertIn(
            "dom.iterable",
            libraries,
            "browser TypeScript must include iterable DOM collections",
        )
        self.assertEqual(
            str(compiler.get("moduleResolution", "")).casefold(),
            "bundler",
            "browser imports must be resolved by the bundler",
        )
        self.assertNotIn(
            "node",
            declared_types,
            "Node globals must not leak into browser TypeScript",
        )

        web_package = _required_json(self, "apps/web/package.json")
        all_dependencies = {
            **web_package.get("dependencies", {}),
            **web_package.get("devDependencies", {}),
        }
        self.assertNotIn(
            "@types/node",
            all_dependencies,
            "the browser-only TypeScript project must not acquire Node ambient globals",
        )


if __name__ == "__main__":
    unittest.main()
