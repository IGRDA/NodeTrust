"""OPS-005 deployed role-secret materialization contract (T410)."""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
import subprocess
import tempfile
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
COMPOSE_PATH = REPOSITORY_ROOT / "compose.yaml"
PROVISIONER = "database-role-provisioner"
MIGRATION_SERVICE = "database-migrations"
RUNTIME_ROLES = ("api", "planner", "committer", "projector")
ROLE_SECRET_NAMES = {role: f"nodetrust_{role}_database_password" for role in RUNTIME_ROLES}
ROLE_SECRET_FILE_VARIABLES = {
    role: f"NODETRUST_{role.upper()}_DATABASE_PASSWORD_FILE" for role in RUNTIME_ROLES
}
SELECTED_RUN_CONFIG_FILE = REPOSITORY_ROOT / "experiments/configs/m1-synthetic.json"
MODEL_ROLE_CREDENTIALS = (
    "NODETRUST_PLANNER_API_KEY",
    "NODETRUST_EXTRACTOR_API_KEY",
    "NODETRUST_JUDGE_API_KEY",
)
REQUIRED_FILE_REFERENCE = re.compile(
    r"\$\{(?P<variable>[A-Z][A-Z0-9_]*)(?P<operator>:\?)"
    r"(?P<message>[^}\r\n]+)\}$"
)
SAFE_INHERITED_ENVIRONMENT = (
    "DOCKER_CONFIG",
    "DOCKER_CONTEXT",
    "DOCKER_HOST",
    "HOME",
    "PATH",
    "TMPDIR",
    "XDG_CONFIG_HOME",
)


def _run(
    arguments: Sequence[str],
    *,
    environment: Mapping[str, str] | None = None,
    timeout: float = 60.0,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            tuple(arguments),
            cwd=REPOSITORY_ROOT,
            env=None if environment is None else dict(environment),
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as error:
        raise AssertionError("OPS-005 requires the pinned local Docker Compose runtime") from error


def _compose_model_without_interpolation() -> Mapping[str, Any]:
    result = _run(
        (
            "docker",
            "compose",
            "--project-directory",
            str(REPOSITORY_ROOT),
            "--file",
            str(COMPOSE_PATH),
            "config",
            "--no-interpolate",
            "--format",
            "json",
        ),
        timeout=30.0,
    )
    assert result.returncode == 0, (
        "the checked-in Compose deployment must render without resolving secrets: "
        + (result.stderr.strip() or result.stdout.strip())
    )
    parsed = json.loads(result.stdout)
    assert isinstance(parsed, dict), "the normalized Compose model must be an object"
    return cast(Mapping[str, Any], parsed)


def _mapping(value: object, label: str) -> Mapping[str, Any]:
    assert isinstance(value, Mapping), f"{label} must be a mapping"
    return cast(Mapping[str, Any], value)


def _sequence(value: object, label: str) -> Sequence[object]:
    assert isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)), (
        f"{label} must be a sequence"
    )
    return cast(Sequence[object], value)


def _provisioner(model: Mapping[str, Any]) -> Mapping[str, Any]:
    services = _mapping(model.get("services"), "services")
    return _mapping(services.get(PROVISIONER), f"services.{PROVISIONER}")


def _mounted_role_secrets(provisioner: Mapping[str, Any]) -> Mapping[str, str]:
    mounted: dict[str, str] = {}
    for index, raw_mount in enumerate(
        _sequence(provisioner.get("secrets", ()), f"services.{PROVISIONER}.secrets")
    ):
        mount = _mapping(raw_mount, f"services.{PROVISIONER}.secrets.{index}")
        source = mount.get("source")
        target = mount.get("target")
        assert isinstance(source, str) and source, "every mounted secret needs one source"
        assert isinstance(target, str) and target, "every mounted secret needs one target"
        assert source not in mounted, f"secret {source} must be mounted only once"
        mounted[source] = target
    return mounted


def _selected_run_config_hash() -> str:
    source_stat = SELECTED_RUN_CONFIG_FILE.stat(follow_symlinks=False)
    assert stat.S_ISREG(source_stat.st_mode) and not SELECTED_RUN_CONFIG_FILE.is_symlink(), (
        "the selected RunConfig fixture must be one regular operator file"
    )
    payload = json.loads(SELECTED_RUN_CONFIG_FILE.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    config_hash = payload.get("config_hash")
    assert isinstance(config_hash, str) and re.fullmatch(r"[0-9a-f]{64}", config_hash)
    return config_hash


def _operator_environment(secret_root: Path) -> tuple[dict[str, str], tuple[str, ...]]:
    environment = {
        key: value
        for key in SAFE_INHERITED_ENVIRONMENT
        if (value := os.environ.get(key)) is not None
    }
    generated_values: list[str] = []

    def generated() -> str:
        value = secrets.token_urlsafe(32)
        generated_values.append(value)
        return value

    encryption_key = secrets.token_hex(32)
    generated_values.append(encryption_key)

    environment.update(
        {
            "LANGFUSE_ENCRYPTION_KEY": encryption_key,
            "LANGFUSE_NEXTAUTH_SECRET": generated(),
            "LANGFUSE_SALT": generated(),
            "NEO4J_AUTH": f"neo4j/{generated()}",
            "NODETRUST_API_DATABASE_PASSWORD": generated(),
            "NODETRUST_CHECKPOINT_MOUNT": str(secret_root / "unused-checkpoint"),
            "NODETRUST_COMMITTER_DATABASE_PASSWORD": generated(),
            "NODETRUST_GRAPH_PASSWORD": generated(),
            "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": ("https://judge.t410.invalid/v1"),
            "NODETRUST_PLANNER_DATABASE_PASSWORD": generated(),
            "NODETRUST_PLANNER_API_KEY": generated(),
            "NODETRUST_PROJECTOR_DATABASE_PASSWORD": generated(),
            "NODETRUST_RECOVERY_ENCRYPTION_SECRET": generated(),
            "NODETRUST_REPLAY_CONFIG_PATH": "run-config.json",
            "NODETRUST_REPLAY_CONFIG_ROOT": str(secret_root / "unused-configs"),
            "NODETRUST_REPLAY_MAX_FILE_BYTES": "1048576",
            "NODETRUST_REPLAY_RECORDINGS_ROOT": str(secret_root / "unused-recordings"),
            "NODETRUST_REPLAY_SCENARIO_PATH": "scenario.json",
            "NODETRUST_REPLAY_SCENARIO_ROOT": str(secret_root / "unused-scenarios"),
            "NODETRUST_RUN_CONFIG_FILE": str(SELECTED_RUN_CONFIG_FILE),
            "NODETRUST_RUN_CONFIG_HASH": _selected_run_config_hash(),
            "NODETRUST_SIGNING_KEY_PATH": str(secret_root / "unused-key.pem"),
            "NODETRUST_EXTRACTOR_API_KEY": generated(),
            "NODETRUST_JUDGE_API_KEY": generated(),
            "POSTGRES_PASSWORD": generated(),
        }
    )

    for role in RUNTIME_ROLES:
        secret_value = generated()
        secret_path = secret_root / f"{role}.password"
        secret_path.write_text(secret_value, encoding="utf-8")
        secret_path.chmod(0o600)
        source_stat = secret_path.stat(follow_symlinks=False)
        assert stat.S_ISREG(source_stat.st_mode) and not secret_path.is_symlink()
        environment[ROLE_SECRET_FILE_VARIABLES[role]] = str(secret_path)

    return environment, tuple(generated_values)


def test_t465_legacy_shared_provider_keys_do_not_satisfy_role_credentials() -> None:
    with tempfile.TemporaryDirectory(
        prefix=".nodetrust-t465-secrets-",
        dir=REPOSITORY_ROOT,
    ) as directory:
        environment, redactions = _operator_environment(Path(directory))
        for credential in MODEL_ROLE_CREDENTIALS:
            environment.pop(credential, None)
        environment.update(
            {
                "OPENAI_API_KEY": "legacy-openai-key",
                "GEMINI_API_KEY": "legacy-gemini-key",
            }
        )
        result = _run(
            (
                "docker",
                "compose",
                "--project-directory",
                str(REPOSITORY_ROOT),
                "--file",
                str(COMPOSE_PATH),
                "config",
                "--format",
                "json",
            ),
            environment=environment,
            timeout=30.0,
        )

    diagnostics = _safe_diagnostics(
        result,
        redactions=redactions,
        secret_root=Path(directory),
    )
    assert result.returncode != 0, (
        "legacy shared provider keys must not satisfy role-scoped model credential inputs"
    )
    for credential in MODEL_ROLE_CREDENTIALS:
        assert credential in diagnostics and "required" in diagnostics, (
            f"Compose must fail closed for missing {credential}, not fall back to a shared key"
        )


def _safe_diagnostics(
    result: subprocess.CompletedProcess[str],
    *,
    redactions: Sequence[str],
    secret_root: Path,
) -> str:
    output = f"{result.stdout}\n{result.stderr}"
    for value in redactions:
        output = output.replace(value, "<redacted>")
    return output.replace(str(secret_root), "<operator-secret-root>").strip()


def _container_ids(project_name: str) -> frozenset[str]:
    result = _run(
        (
            "docker",
            "ps",
            "--all",
            "--quiet",
            "--filter",
            f"label=com.docker.compose.project={project_name}",
        ),
        timeout=20.0,
    )
    assert result.returncode == 0, "Docker container inventory must be inspectable"
    return frozenset(item for item in result.stdout.splitlines() if item)


def test_t410_compose_materializes_regular_file_secrets_in_read_only_provisioner() -> None:
    unique_suffix = uuid.uuid4().hex[:12]
    project_name = f"nodetrust-t410-{unique_suffix}"
    container_name = f"nodetrust-t410-provisioner-{unique_suffix}"
    resource_name = f"{project_name}_postgres-data"
    assert project_name.startswith("nodetrust-t410-")

    # Colima can bind only host paths shared into its VM; the repository workspace is
    # shared on every supported local runtime, unlike macOS's /var/folders temp root.
    with tempfile.TemporaryDirectory(
        prefix=".nodetrust-t410-secrets-",
        dir=REPOSITORY_ROOT,
    ) as directory:
        secret_root = Path(directory)
        environment, redactions = _operator_environment(secret_root)
        compose = (
            "docker",
            "compose",
            "--project-directory",
            str(REPOSITORY_ROOT),
            "--project-name",
            project_name,
            "--file",
            str(COMPOSE_PATH),
        )
        baseline_containers = _container_ids(project_name)
        assert not baseline_containers
        network = _run(
            (
                "docker",
                "network",
                "create",
                "--internal",
                "--label",
                f"com.docker.compose.project={project_name}",
                "--label",
                "com.docker.compose.network=postgres-data",
                resource_name,
            ),
            timeout=20.0,
        )
        assert network.returncode == 0, (
            "the uniquely named T410 project network must be disposable: " + network.stderr.strip()
        )
        result: subprocess.CompletedProcess[str] | None = None
        inspection: Mapping[str, Any] | None = None
        cleanup_errors: list[str] = []
        try:
            result = _run(
                (
                    *compose,
                    "run",
                    "--detach",
                    "--no-deps",
                    "--pull",
                    "never",
                    "--name",
                    container_name,
                    "--label",
                    "org.nodetrust.contract-test=T410",
                    "--entrypoint",
                    "/bin/sh",
                    PROVISIONER,
                    "-c",
                    "sleep 30",
                ),
                environment=environment,
            )
            raw_output = f"{result.stdout}\n{result.stderr}"
            for secret_value in redactions:
                assert secret_value not in raw_output, (
                    "Docker Compose diagnostics must never expose secret material"
                )
            if result.returncode == 0:
                inspected = _run(("docker", "inspect", container_name), timeout=20.0)
                assert inspected.returncode == 0, "created provisioner must be inspectable"
                decoded = json.loads(inspected.stdout)
                assert isinstance(decoded, list) and len(decoded) == 1
                inspection = _mapping(decoded[0], "container inspection")
        finally:
            _run(("docker", "rm", "--force", container_name), timeout=20.0)
            removed_network = _run(("docker", "network", "rm", resource_name), timeout=20.0)
            if removed_network.returncode != 0:
                cleanup_errors.append(removed_network.stderr.strip())
            volume = _run(("docker", "volume", "inspect", resource_name), timeout=20.0)
            if volume.returncode == 0:
                volume_details = json.loads(volume.stdout)
                assert isinstance(volume_details, list) and len(volume_details) == 1
                volume_labels = _mapping(volume_details[0], "volume inspection").get("Labels", {})
                assert isinstance(volume_labels, Mapping)
                assert volume_labels.get("com.docker.compose.project") == project_name
                removed_volume = _run(("docker", "volume", "rm", resource_name), timeout=20.0)
                if removed_volume.returncode != 0:
                    cleanup_errors.append(removed_volume.stderr.strip())

        assert _container_ids(project_name) == baseline_containers, (
            "the T410 probe must remove only its uniquely named one-off container"
        )
        assert not cleanup_errors, (
            "the uniquely named disposable Compose resources must be removed: "
            + "; ".join(cleanup_errors)
        )
        assert result is not None
        assert result.returncode == 0, (
            "the checked-in Compose service must create from operator regular files even "
            "with a read-only root filesystem; normalized-config rewriting is forbidden: "
            + _safe_diagnostics(
                result,
                redactions=redactions,
                secret_root=secret_root,
            )
        )
        assert inspection is not None

        host_config = _mapping(inspection.get("HostConfig"), "HostConfig")
        assert host_config.get("ReadonlyRootfs") is True
        assert {str(item).upper() for item in host_config.get("CapDrop", [])} == {"ALL"}

        raw_mounts = _sequence(inspection.get("Mounts", ()), "Mounts")
        mounts = {
            str(mount.get("Destination")): mount
            for raw_mount in raw_mounts
            if isinstance(raw_mount, Mapping)
            for mount in (cast(Mapping[str, Any], raw_mount),)
        }
        for role, secret_name in ROLE_SECRET_NAMES.items():
            target = f"/run/secrets/{secret_name}"
            mount = _mapping(mounts.get(target), f"Mounts[{target}]")
            expected_source = Path(environment[ROLE_SECRET_FILE_VARIABLES[role]])
            actual_source = Path(str(mount.get("Source", "")))
            assert actual_source.samefile(expected_source)
            assert mount.get("RW") is False

    assert not secret_root.exists(), "operator secret material must be removed after the probe"


def test_t410_role_password_secrets_are_distinct_required_operator_files() -> None:
    model = _compose_model_without_interpolation()
    provisioner = _provisioner(model)
    mounted = _mounted_role_secrets(provisioner)
    expected_targets = {
        secret_name: f"/run/secrets/{secret_name}" for secret_name in ROLE_SECRET_NAMES.values()
    }
    assert mounted == expected_targets, (
        "the finite provisioner must mount exactly one dedicated secret for each runtime role"
    )

    definitions = _mapping(model.get("secrets"), "secrets")
    observed_references: set[str] = set()
    observed_variables: set[str] = set()
    for role, secret_name in ROLE_SECRET_NAMES.items():
        definition = _mapping(definitions.get(secret_name), f"secrets.{secret_name}")
        forbidden_source_kinds = set(definition) - {"file", "name"}
        assert not forbidden_source_kinds, (
            f"{secret_name} must use only an operator file source; forbidden fields: "
            f"{sorted(forbidden_source_kinds)}"
        )
        file_reference = definition.get("file")
        assert isinstance(file_reference, str), (
            f"{secret_name} must not be materialized from an environment secret or literal"
        )
        match = REQUIRED_FILE_REFERENCE.search(file_reference)
        assert match is not None and match.group("message").strip(), (
            f"{secret_name}.file must be one explicitly required operator path"
        )
        normalized_prefix = file_reference[: match.start()]
        assert normalized_prefix in {"", f"{REPOSITORY_ROOT}{os.sep}"}, (
            f"{secret_name}.file must not add a literal path outside its required operator input"
        )
        expected_variable = ROLE_SECRET_FILE_VARIABLES[role]
        assert match.group("variable") == expected_variable
        observed_references.add(match.group(0))
        observed_variables.add(match.group("variable"))

    assert len(observed_references) == len(RUNTIME_ROLES)
    assert observed_variables == set(ROLE_SECRET_FILE_VARIABLES.values())


def test_t410_provisioner_remains_read_only_capability_dropped_and_post_migration() -> None:
    provisioner = _provisioner(_compose_model_without_interpolation())
    assert provisioner.get("read_only") is True
    cap_drop = _sequence(provisioner.get("cap_drop", ()), f"services.{PROVISIONER}.cap_drop")
    assert {str(item).upper() for item in cap_drop} == {"ALL"}

    dependencies = _mapping(provisioner.get("depends_on"), f"services.{PROVISIONER}.depends_on")
    migration = _mapping(
        dependencies.get(MIGRATION_SERVICE),
        f"services.{PROVISIONER}.depends_on.{MIGRATION_SERVICE}",
    )
    assert migration.get("condition") == "service_completed_successfully"
    assert migration.get("required") is not False
