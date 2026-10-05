"""CI fitness gate for the non-skippable live PostgreSQL permission suite."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import urlsplit

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CI_WORKFLOW = REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml"

DESTRUCTIVE_DSN_VARIABLE = "NODETRUST_TEST_DATABASE_URL"
EXPECTED_DATABASE = "nodetrust_test"
EXPECTED_BOOTSTRAP_ROLE = "nodetrust_bootstrap"
PERMISSION_TEST_PATHS = (
    "packages/storage/tests/integration/test_database_contract.py",
    "packages/storage/tests/test_deployed_database_identities.py",
    "packages/storage/tests/test_ops_003_permission_coherence.py",
)
POSTGRES_17_TAG = re.compile(r"(?:^|[-_])(?:pg)?17(?:[.-]|$)", re.IGNORECASE)
MIGRATION_COMMAND = re.compile(
    r"\bapply_migrations\b|\bnodetrust\s+(?:database|db|storage)\s+migrate\b|"
    r"packages/storage/migrations/versions",
    re.IGNORECASE,
)
PYTEST_COMMAND = re.compile(r"\bpytest\b")
SKIP_OR_MASK_FAILURE = re.compile(
    r"\|\|\s*true\b|\bcontinue-on-error\b|--ignore(?:=|\s)|"
    r"(?:^|\s)-k(?:\s|=)|(?:^|\s)-m(?:\s|=)|--deselect(?:=|\s)",
    re.IGNORECASE | re.MULTILINE,
)


class _YamlModule(Protocol):
    def safe_load(self, stream: str) -> object: ...


def _mapping(value: object, label: str) -> Mapping[str, Any]:
    assert isinstance(value, Mapping), f"{label} must be a mapping"
    return value


def _sequence(value: object, label: str) -> Sequence[object]:
    assert isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)), (
        f"{label} must be an array"
    )
    return value


def _workflow() -> Mapping[str, Any]:
    assert CI_WORKFLOW.is_file(), "the required CI workflow is missing: .github/workflows/ci.yml"
    yaml = cast(_YamlModule, import_module("yaml"))
    document = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    return _mapping(document, ".github/workflows/ci.yml")


def _jobs() -> Mapping[str, Any]:
    return _mapping(_workflow().get("jobs"), "jobs")


def _steps(job: Mapping[str, Any], job_name: str) -> Sequence[object]:
    return _sequence(job.get("steps"), f"jobs.{job_name}.steps")


def _run_text(step: object) -> str:
    if not isinstance(step, Mapping):
        return ""
    command = step.get("run")
    return command if isinstance(command, str) else ""


def _permission_step_indexes(job: Mapping[str, Any], job_name: str) -> list[int]:
    indexes: list[int] = []
    for index, step in enumerate(_steps(job, job_name)):
        command = _run_text(step)
        if PYTEST_COMMAND.search(command) and all(
            path in command for path in PERMISSION_TEST_PATHS
        ):
            indexes.append(index)
    return indexes


def _permission_job() -> tuple[str, Mapping[str, Any], int]:
    matches: list[tuple[str, Mapping[str, Any], int]] = []
    for raw_name, raw_job in _jobs().items():
        if not isinstance(raw_job, Mapping):
            continue
        name = str(raw_name)
        indexes = _permission_step_indexes(raw_job, name)
        matches.extend((name, raw_job, index) for index in indexes)

    assert len(matches) == 1, (
        "CI must contain exactly one explicit permission-suite step naming all live/static "
        f"OPS-003 tests; found {len(matches)}"
    )
    return matches[0]


def _postgres_service(job: Mapping[str, Any], job_name: str) -> Mapping[str, Any]:
    services = _mapping(job.get("services"), f"jobs.{job_name}.services")
    postgres = services.get("postgres")
    assert isinstance(postgres, Mapping), (
        f"the permission job {job_name!r} must declare a PostgreSQL service named 'postgres'"
    )
    return postgres


def _environment(container: Mapping[str, Any], label: str) -> Mapping[str, Any]:
    return _mapping(container.get("env", {}), f"{label}.env")


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and value.strip().casefold() not in {"", "false", "0", "no"}


def _trigger_names(workflow: Mapping[str, Any]) -> set[str]:
    yaml_mapping = cast(Mapping[object, Any], workflow)
    raw_triggers = yaml_mapping.get("on", yaml_mapping.get(True))
    if isinstance(raw_triggers, str):
        return {raw_triggers}
    if isinstance(raw_triggers, Mapping):
        return {str(name) for name in raw_triggers}
    if isinstance(raw_triggers, Sequence) and not isinstance(raw_triggers, (str, bytes, bytearray)):
        return {str(name) for name in raw_triggers}
    return set()


def _destructive_dsn(job: Mapping[str, Any], job_name: str) -> str:
    raw_dsn = _environment(job, f"jobs.{job_name}").get(DESTRUCTIVE_DSN_VARIABLE)
    assert isinstance(raw_dsn, str) and raw_dsn.strip(), (
        f"jobs.{job_name}.env must explicitly set {DESTRUCTIVE_DSN_VARIABLE}"
    )
    return raw_dsn


def test_ci_permission_job_runs_a_healthy_postgresql_17_service() -> None:
    postgres_jobs: list[tuple[str, Mapping[str, Any]]] = []
    for raw_name, raw_job in _jobs().items():
        if not isinstance(raw_job, Mapping):
            continue
        services = raw_job.get("services")
        if isinstance(services, Mapping) and isinstance(services.get("postgres"), Mapping):
            postgres_jobs.append((str(raw_name), raw_job))

    assert postgres_jobs, "CI must provision PostgreSQL as a job service"
    permission_jobs = [
        (name, job) for name, job in postgres_jobs if _permission_step_indexes(job, name)
    ]
    assert len(permission_jobs) == 1, (
        "one PostgreSQL-backed job must run the explicit OPS-003 permission suite"
    )
    job_name, job = permission_jobs[0]
    service = _postgres_service(job, job_name)

    image = service.get("image")
    assert isinstance(image, str) and ":" in image and "latest" not in image.casefold(), (
        "the PostgreSQL service image must use an explicit immutable major-version tag"
    )
    tag = image.rsplit(":", 1)[1]
    assert POSTGRES_17_TAG.search(tag) is not None, (
        f"the permission suite requires PostgreSQL 17, found image {image!r}"
    )

    options = service.get("options")
    assert isinstance(options, str) and "pg_isready" in options, (
        "the PostgreSQL 17 service must declare a pg_isready health check"
    )
    ports = service.get("ports")
    assert isinstance(ports, Sequence) and not isinstance(ports, (str, bytes, bytearray))
    assert any("5432" in str(port) for port in ports), (
        "the PostgreSQL service must expose its ephemeral port to the permission job"
    )


def test_ci_permission_job_uses_an_explicit_local_destructive_test_dsn() -> None:
    job_name, job, _ = _permission_job()
    dsn = _destructive_dsn(job, job_name)

    assert "${{ secrets." not in dsn.casefold(), (
        "destructive database tests must target the job service, never an external secret DSN"
    )
    parsed = urlsplit(dsn)
    assert parsed.scheme in {"postgres", "postgresql"}
    assert parsed.hostname in {"127.0.0.1", "localhost"}, (
        "the destructive test DSN must resolve only to the local CI service"
    )
    assert parsed.port is not None
    assert parsed.username == EXPECTED_BOOTSTRAP_ROLE, (
        "migration and permission setup must authenticate as the ephemeral bootstrap role"
    )
    assert parsed.password, "the ephemeral PostgreSQL service must require a password"
    assert parsed.path.removeprefix("/") == EXPECTED_DATABASE, (
        f"destructive tests must target the unmistakable database {EXPECTED_DATABASE!r}"
    )

    service = _postgres_service(job, job_name)
    service_env = _environment(service, f"jobs.{job_name}.services.postgres")
    assert service_env.get("POSTGRES_DB") == EXPECTED_DATABASE
    assert service_env.get("POSTGRES_USER") == EXPECTED_BOOTSTRAP_ROLE
    assert service_env.get("POSTGRES_PASSWORD") == parsed.password, (
        "the explicit test DSN must identify the same ephemeral service credentials"
    )


def test_ci_executes_migrations_before_the_permission_suite() -> None:
    job_name, job, permission_index = _permission_job()
    migration_indexes: list[int] = []
    for index, raw_step in enumerate(_steps(job, job_name)):
        command = _run_text(raw_step)
        if MIGRATION_COMMAND.search(command):
            migration_indexes.append(index)
            step = _mapping(raw_step, f"jobs.{job_name}.steps[{index}]")
            assert not _truthy(step.get("continue-on-error", False)), (
                "the migration step must fail the job on any migration error"
            )
            assert "if" not in step, "the migration step must be unconditional"
            assert "uv run --frozen --all-packages" in " ".join(command.split()), (
                "the migration step must execute through the frozen all-package environment"
            )

    assert len(migration_indexes) == 1, (
        "the PostgreSQL permission job must execute migrations in one explicit required step"
    )
    assert migration_indexes[0] < permission_index, (
        "migrations must complete before the permission suite starts"
    )
    _destructive_dsn(job, job_name)


def test_ci_permission_suite_is_required_and_cannot_silently_skip() -> None:
    job_name, job, permission_index = _permission_job()
    sync_indexes = [
        index
        for index, raw_step in enumerate(_steps(job, job_name))
        if "uv sync --frozen --all-packages"
        in " ".join(_run_text(raw_step).split())
    ]
    step = _mapping(
        _steps(job, job_name)[permission_index],
        f"jobs.{job_name}.steps[{permission_index}]",
    )
    command = _run_text(step)

    assert len(sync_indexes) == 1, (
        "the permission job must synchronize the frozen all-package environment exactly once"
    )
    assert sync_indexes[0] < permission_index, (
        "the frozen all-package environment must be synchronized before the permission suite"
    )
    assert "uv run --no-sync pytest" in " ".join(command.split()), (
        "the required permission suite must reuse the synchronized environment"
    )
    assert SKIP_OR_MASK_FAILURE.search(command) is None, (
        "the permission command must not deselect tests, ignore paths, or mask failure"
    )
    assert not _truthy(step.get("continue-on-error", False)), (
        "the permission step must fail the CI check"
    )
    assert "if" not in step, "the permission step must not be conditional"
    assert not _truthy(job.get("continue-on-error", False)), (
        "the PostgreSQL permission job must be a required check"
    )
    assert "if" not in job, "the PostgreSQL permission job must not be conditional"
    pytest_addopts = _environment(job, f"jobs.{job_name}").get("PYTEST_ADDOPTS", "")
    assert (
        not isinstance(pytest_addopts, str) or SKIP_OR_MASK_FAILURE.search(pytest_addopts) is None
    ), "job-level pytest options must not silently filter the permission suite"
    assert "pull_request" in _trigger_names(_workflow()), (
        "the required PostgreSQL permission check must run for pull requests"
    )
    _destructive_dsn(job, job_name)
