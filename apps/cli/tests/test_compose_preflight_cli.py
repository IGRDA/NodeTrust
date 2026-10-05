"""PRO-001 contract for the installed, non-executing Compose preflight command.

The preflight is deliberately a parsing/configuration boundary.  These tests use
temporary Compose documents only: a result must never be obtained by starting a
container, contacting a daemon, or resolving a configured service.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from subprocess import CompletedProcess, run

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SECRET_SENTINEL = "do-not-render-this-secret-value"
REQUIRED_VARIABLES = frozenset(
    {
        "NODETRUST_EXTRACTOR_PROVIDER",
        "NODETRUST_JUDGE_PROVIDER",
        "NODETRUST_GCS_RECOVERY_PROJECT",
        "NODETRUST_GCS_RECOVERY_BUCKET",
        "NODETRUST_RUN_CONFIG",
        "NODETRUST_SIGNING_KEY_PATH",
    }
)
REQUIRED_INTERPOLATION = re.compile(r"\$\{([A-Z][A-Z0-9_]*):\?[^}]*\}")


def _clean_environment(**values: str) -> dict[str, str]:
    """Keep process launch possible while removing all inherited NodeTrust state."""

    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("NODETRUST_")
    }
    environment.update(values)
    return environment


def _invoke(compose_file: Path, *, environment: Mapping[str, str]) -> CompletedProcess[str]:
    return run(
        [
            "uv",
            "run",
            "--no-sync",
            "nodetrust",
            "compose",
            "preflight",
            "--compose-file",
            str(compose_file),
        ],
        cwd=REPOSITORY_ROOT,
        env=dict(environment),
        check=False,
        capture_output=True,
        text=True,
    )


def _canonical_json(process: CompletedProcess[str]) -> dict[str, object]:
    assert process.stdout, process.stderr
    result = json.loads(process.stdout)
    assert isinstance(result, dict)
    assert process.stdout == json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n"
    return result


def _names(value: object) -> Iterable[str]:
    assert isinstance(value, dict)
    assert list(value) == sorted(value)
    for category, names in value.items():
        assert isinstance(category, str) and category
        assert isinstance(names, list)
        assert names == sorted(names)
        assert all(
            isinstance(name, str) and re.fullmatch(r"[A-Z][A-Z0-9_]*", name) for name in names
        )
        yield from names


def _assert_no_service_interaction(result: Mapping[str, object]) -> None:
    """The command reports a local parse only, rather than an implied dry run."""

    assert result["service_interaction"] == "none"


def _fixture_compose_file(tmp_path: Path) -> Path:
    compose_file = tmp_path / "compose.yaml"
    compose_file.write_text(
        """\
services:
  isolated-fixture:
    image: "${NODETRUST_RUN_CONFIG:?run config required}"
    environment:
      NODETRUST_RUN_CONFIG: "${NODETRUST_RUN_CONFIG:?run config required}"
      NODETRUST_SIGNING_KEY_PATH: "${NODETRUST_SIGNING_KEY_PATH:?signing key required}"
      NODETRUST_EXTRACTOR_PROVIDER: "${NODETRUST_EXTRACTOR_PROVIDER:?extractor provider required}"
      NODETRUST_JUDGE_PROVIDER: "${NODETRUST_JUDGE_PROVIDER:?judge provider required}"
      NODETRUST_GCS_RECOVERY_PROJECT: "${NODETRUST_GCS_RECOVERY_PROJECT:?GCS recovery project required}"
      NODETRUST_GCS_RECOVERY_BUCKET: "${NODETRUST_GCS_RECOVERY_BUCKET:?GCS recovery bucket required}"
""",
        encoding="utf-8",
    )
    return compose_file


def _actions(result: Mapping[str, object]) -> set[str]:
    options = result["options"]
    assert isinstance(options, list) and options
    actions: set[str] = set()
    for option in options:
        assert isinstance(option, dict)
        action = option.get("action")
        assert isinstance(action, str) and action
        actions.add(action)
    return actions


def _required_interpolations(compose_file: Path) -> list[str]:
    """Return the distinct required-variable names declared by trusted Compose."""

    return sorted(set(REQUIRED_INTERPOLATION.findall(compose_file.read_text(encoding="utf-8"))))


def test_PRO_001_compose_preflight_reports_only_missing_names_and_actionable_options(
    tmp_path: Path,
) -> None:
    """A local parse exposes deterministic configuration work, never secret values."""

    process = _invoke(
        _fixture_compose_file(tmp_path),
        environment=_clean_environment(NODETRUST_UNRELATED_SECRET=SECRET_SENTINEL),
    )

    assert process.returncode != 0
    result = _canonical_json(process)
    assert result["kind"] == "compose_preflight"
    assert result["status"] == "incomplete"
    _assert_no_service_interaction(result)
    assert REQUIRED_VARIABLES <= set(_names(result["missing"]))
    assert _actions(result) >= {"configure_missing_environment"}
    assert SECRET_SENTINEL not in process.stdout
    assert SECRET_SENTINEL not in process.stderr


def test_PRO_001_compose_preflight_marks_gcs_recovery_configured(
    tmp_path: Path,
) -> None:
    """GCS project and bucket configuration is visible without contacting GCS."""

    run_config = tmp_path / "run-config.json"
    signing_key = tmp_path / "signing-key"
    run_config.write_text("{}", encoding="utf-8")
    signing_key.write_text("fixture-key", encoding="utf-8")
    process = _invoke(
        _fixture_compose_file(tmp_path),
        environment=_clean_environment(
            NODETRUST_RUN_CONFIG=str(run_config),
            NODETRUST_SIGNING_KEY_PATH=str(signing_key),
            NODETRUST_EXTRACTOR_PROVIDER="fixture-extractor",
            NODETRUST_JUDGE_PROVIDER="fixture-judge",
            NODETRUST_GCS_RECOVERY_PROJECT="nodetrust-recovery-20260910",
            NODETRUST_GCS_RECOVERY_BUCKET="nodetrust-recovery-test-eu",
        ),
    )

    assert process.returncode == 0, process.stderr
    result = _canonical_json(process)
    assert result["kind"] == "compose_preflight"
    assert result["status"] == "configured"
    _assert_no_service_interaction(result)
    assert result["missing"] == {}
    assert result["gcs_recovery"] == "configured"
    assert "verify_physical_recovery_medium" not in _actions(result)
    for value in (str(run_config), str(signing_key)):
        assert value not in process.stdout


@pytest.mark.parametrize(
    "fixture_name, content",
    [
        ("not-compose.yaml", "services: [this is not a service mapping]"),
        (
            "unsafe-compose.yaml",
            "services:\n  fixture:\n    image: fixture\n    env_file: ../../outside-the-trusted-compose-root.env\n",
        ),
    ],
)
def test_PRO_001_compose_preflight_rejects_invalid_or_unsafe_documents_before_services(
    tmp_path: Path, fixture_name: str, content: str
) -> None:
    compose_file = tmp_path / fixture_name
    compose_file.write_text(content, encoding="utf-8")

    process = _invoke(compose_file, environment=_clean_environment())

    assert process.returncode != 0
    result = _canonical_json(process)
    assert result["kind"] == "compose_preflight"
    assert result["status"] == "rejected"
    _assert_no_service_interaction(result)
    assert _actions(result) >= {"repair_compose_file"}


def test_PRO_001_compose_preflight_rejects_missing_file_before_services(tmp_path: Path) -> None:
    process = _invoke(tmp_path / "missing-compose.yaml", environment=_clean_environment())

    assert process.returncode != 0
    result = _canonical_json(process)
    assert result["kind"] == "compose_preflight"
    assert result["status"] == "rejected"
    _assert_no_service_interaction(result)
    assert _actions(result) >= {"repair_compose_file"}


def test_PRO_001_repository_compose_preflight_is_actionable_and_secret_safe() -> None:
    compose_files = [
        REPOSITORY_ROOT / name
        for name in ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
        if (REPOSITORY_ROOT / name).is_file()
    ]
    assert len(compose_files) == 1, "repository must expose one canonical Compose entrypoint"

    process = _invoke(
        compose_files[0],
        environment=_clean_environment(NODETRUST_UNRELATED_SECRET=SECRET_SENTINEL),
    )

    assert process.returncode != 0
    result = _canonical_json(process)
    assert result["kind"] == "compose_preflight"
    assert result["status"] == "incomplete"
    _assert_no_service_interaction(result)
    assert list(_names(result["missing"]))
    assert _actions(result)
    assert SECRET_SENTINEL not in process.stdout
    assert SECRET_SENTINEL not in process.stderr


def test_PRO_001_repository_preflight_reports_every_required_compose_interpolation_once() -> None:
    """A clean operator environment reports the whole trusted Compose contract by name only."""

    compose_file = REPOSITORY_ROOT / "compose.yaml"
    expected = _required_interpolations(compose_file)
    assert expected
    environment = _clean_environment(COMPOSE_PREFLIGHT_VALUE_SENTINEL=SECRET_SENTINEL)
    for name in expected:
        environment.pop(name, None)

    process = _invoke(compose_file, environment=environment)

    assert process.returncode != 0
    result = _canonical_json(process)
    assert result["kind"] == "compose_preflight"
    assert result["status"] == "incomplete"
    _assert_no_service_interaction(result)
    missing = result["missing"]
    assert isinstance(missing, dict)
    assert list(missing) == sorted(missing)
    reported: list[str] = []
    for category, names in missing.items():
        assert isinstance(category, str) and category
        assert isinstance(names, list)
        assert names == sorted(names)
        assert all(isinstance(name, str) and name for name in names)
        reported.extend(names)
    assert len(reported) == len(set(reported))
    assert sorted(reported) == expected
    assert SECRET_SENTINEL not in process.stdout
    assert SECRET_SENTINEL not in process.stderr


def test_PRO_001_repository_preflight_groups_missing_capabilities_without_generic_environment() -> None:
    """Operators receive stable, non-secret capability work rather than an env-var dump."""

    compose_file = REPOSITORY_ROOT / "compose.yaml"
    expected = _required_interpolations(compose_file)
    assert expected
    environment = _clean_environment(COMPOSE_PREFLIGHT_VALUE_SENTINEL=SECRET_SENTINEL)
    for name in expected:
        environment.pop(name, None)

    process = _invoke(compose_file, environment=environment)

    assert process.returncode != 0
    result = _canonical_json(process)
    assert result["kind"] == "compose_preflight"
    assert result["status"] == "incomplete"
    _assert_no_service_interaction(result)
    missing = result["missing"]
    assert isinstance(missing, dict)
    assert list(missing) == sorted(missing)
    assert "environment" not in missing

    categories: dict[str, set[str]] = {}
    for category, names in missing.items():
        assert isinstance(category, str) and category
        assert isinstance(names, list)
        assert names == sorted(names)
        assert all(isinstance(name, str) and re.fullmatch(r"[A-Z][A-Z0-9_]*", name) for name in names)
        categories[category] = set(names)

    reported = [name for names in categories.values() for name in names]
    assert len(reported) == len(set(reported))
    assert set(reported) == set(expected)

    database_names = {
        name
        for name in expected
        if name.startswith("NODETRUST_") and "DATABASE_PASSWORD" in name
    }
    assert database_names
    assert {"POSTGRES_PASSWORD", *database_names} <= categories["database"]
    assert {"NODETRUST_EXTRACTOR_API_KEY", "NODETRUST_JUDGE_API_KEY"} <= categories["model"]
    assert {"NODETRUST_RUN_CONFIG_FILE", "NODETRUST_RUN_CONFIG_HASH"} <= categories[
        "run_configuration"
    ]
    assert {"NODETRUST_SIGNING_KEY_PATH"} <= categories["signing"]
    replay_names = {name for name in expected if name.startswith("NODETRUST_REPLAY_")}
    assert replay_names
    assert replay_names <= categories["replay"]
    assert "NODETRUST_GCS_RECOVERY_PROJECT" not in expected
    assert "NODETRUST_GCS_RECOVERY_BUCKET" not in expected
    assert "NODETRUST_CHECKPOINT_MOUNT" not in expected
    observability_names = {name for name in expected if name.startswith("LANGFUSE_")}
    assert observability_names
    assert observability_names <= categories["observability"]
    assert {"NEO4J_AUTH"} <= categories["observability"]
    assert SECRET_SENTINEL not in process.stdout
    assert SECRET_SENTINEL not in process.stderr
