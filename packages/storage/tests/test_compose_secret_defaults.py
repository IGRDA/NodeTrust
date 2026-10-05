"""Fail-closed credential contract for the local Compose topology (OPS-005)."""

from __future__ import annotations

import functools
import json
import re
import subprocess
import unittest
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
COMPOSE_FILENAMES = (
    "compose.yaml",
    "compose.yml",
    "docker-compose.yaml",
    "docker-compose.yml",
)
INTERPOLATION = re.compile(
    r"(?<!\$)\$\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)"
    r"(?:(?P<operator>:-|:\?|-|\?)(?P<operand>[^}]*))?\}"
)
CREDENTIAL_URI = re.compile(
    r"(?:postgres(?:ql)?|neo4j(?:\+s)?|bolt|redis|mysql|mongodb)://"
    r"[^:/\s]+:(?P<password>[^@/\s]+)@",
    re.IGNORECASE,
)
ZERO_KEY = re.compile(r"(?<![0-9A-Fa-f])0{32,}(?![0-9A-Fa-f])")


def _compose_path() -> Path:
    candidates = [
        REPOSITORY_ROOT / filename
        for filename in COMPOSE_FILENAMES
        if (REPOSITORY_ROOT / filename).is_file()
    ]
    if len(candidates) != 1:
        names = ", ".join(COMPOSE_FILENAMES)
        raise AssertionError(
            "OPS-005 requires exactly one repository-root Compose definition "
            f"({names}); found {len(candidates)}"
        )
    return candidates[0]


@functools.lru_cache(maxsize=1)
def _compose_model() -> Mapping[str, Any]:
    try:
        completed = subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                str(_compose_path()),
                "config",
                "--no-interpolate",
                "--format",
                "json",
            ],
            cwd=REPOSITORY_ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        raise AssertionError(
            "OPS-005 credential verification requires the Docker Compose CLI"
        ) from error

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise AssertionError(
            "OPS-005 Compose definition must parse without resolving credentials; "
            f"docker compose config --no-interpolate failed: {detail}"
        )
    try:
        parsed = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise AssertionError(
            "OPS-005 Compose definition did not render as machine-readable JSON"
        ) from error
    if not isinstance(parsed, dict):
        raise AssertionError("OPS-005 Compose configuration must be a mapping")
    return parsed


def _is_sensitive_name(name: str) -> bool:
    normalized = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")
    segments = set(normalized.split("_"))
    return bool(
        segments
        & {
            "PASSWORD",
            "PASSWD",
            "SECRET",
            "SALT",
            "TOKEN",
            "CREDENTIAL",
            "CREDENTIALS",
            "APIKEY",
        }
        or "API_KEY" in normalized
        or "ENCRYPTION_KEY" in normalized
        or "PRIVATE_KEY" in normalized
        or normalized == "AUTH"
        or normalized.endswith("_AUTH")
    )


def _walk_scalars(
    value: object, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], str]]:
    if isinstance(value, Mapping):
        for key, child in value.items():
            yield from _walk_scalars(child, (*path, str(key)))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk_scalars(child, (*path, str(index)))
    elif isinstance(value, str):
        yield path, value


def _services() -> Mapping[str, Any]:
    services = _compose_model().get("services")
    if not isinstance(services, dict):
        raise AssertionError("OPS-005 Compose configuration must declare services")
    return services


class TestComposeSecretDefaults(unittest.TestCase):
    """Credentials enter from the environment and fail closed when absent or empty."""

    def test_ops_005_secret_references_are_required_without_usable_defaults(
        self,
    ) -> None:
        violations: list[str] = []
        for path, value in _walk_scalars(_compose_model()):
            for match in INTERPOLATION.finditer(value):
                variable = match.group("name")
                if not _is_sensitive_name(variable):
                    continue
                operator = match.group("operator")
                message = match.group("operand")
                if operator != ":?" or not message.strip():
                    violations.append(
                        f"{'.'.join(path)} references {variable} with "
                        f"{operator or 'no guard'} instead of a non-empty :? guard"
                    )

        self.assertEqual(
            violations,
            [],
            "OPS-005 secrets must fail closed when missing or empty; "
            "usable defaults are forbidden:\n- " + "\n- ".join(violations),
        )

    def test_ops_005_secret_bearing_values_are_never_literal_credentials(
        self,
    ) -> None:
        violations: list[str] = []
        for service_name, service in _services().items():
            if not isinstance(service, dict):
                continue
            environment = service.get("environment", {})
            if not isinstance(environment, dict):
                continue
            for key, raw_value in environment.items():
                if not _is_sensitive_name(str(key)):
                    continue
                value = str(raw_value)
                sensitive_references = [
                    match
                    for match in INTERPOLATION.finditer(value)
                    if _is_sensitive_name(match.group("name"))
                ]
                if not sensitive_references:
                    violations.append(
                        f"services.{service_name}.environment.{key} contains a "
                        "literal credential instead of a sensitive environment reference"
                    )

        for path, value in _walk_scalars(_compose_model()):
            for match in CREDENTIAL_URI.finditer(value):
                if not INTERPOLATION.search(match.group("password")):
                    violations.append(f"{'.'.join(path)} embeds a literal URI password")
            if ZERO_KEY.search(value):
                violations.append(f"{'.'.join(path)} embeds an all-zero key")

        self.assertEqual(
            violations,
            [],
            "OPS-005 forbids committed credentials, including placeholder passwords "
            "and zero encryption keys:\n- " + "\n- ".join(violations),
        )

    def test_ops_005_image_builds_receive_no_secret_arguments(self) -> None:
        violations: list[str] = []
        for service_name, service in _services().items():
            if not isinstance(service, dict):
                continue
            build = service.get("build")
            if not isinstance(build, dict):
                continue
            arguments = build.get("args", {})
            argument_items: Iterator[tuple[str, str]]
            if isinstance(arguments, list):
                argument_items = ((str(item), "") for item in arguments)
            elif isinstance(arguments, dict):
                argument_items = ((str(key), str(value)) for key, value in arguments.items())
            else:
                argument_items = iter(())

            for key, value in argument_items:
                sensitive_reference = any(
                    _is_sensitive_name(match.group("name"))
                    for match in INTERPOLATION.finditer(value)
                )
                if _is_sensitive_name(key) or sensitive_reference:
                    violations.append(f"services.{service_name}.build.args.{key}")

        self.assertEqual(
            violations,
            [],
            "OPS-005 secrets must be supplied at runtime, never persisted in image "
            "build arguments:\n- " + "\n- ".join(violations),
        )


if __name__ == "__main__":
    unittest.main()
