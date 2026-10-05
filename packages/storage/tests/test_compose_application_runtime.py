"""Built-application deployment fitness for OPS-005 and ARC-003 (T267)."""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlencode

import pytest
from nodetrust_storage import production_roles

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
# Imported, not re-declared — this dict used to be hand-typed twice in this file, plus
# again in test_production_role_ports.py and test_deployed_database_identities.py, all
# independent of production_roles.py's own constants of the same name.
_DATABASE_ROLE_USERS = {
    "planner": production_roles._PLANNER_ROLE,
    "committer": production_roles._COMMITTER_ROLE,
    "projector": production_roles._PROJECTOR_ROLE,
}
COMPOSE_PATH = REPOSITORY_ROOT / "compose.yaml"
APPLICATION_SERVICES = (
    "api",
    "web",
    "planner",
    "research-worker",
    "claimset-signer",
    "committer",
    "projector",
)
WORKER_COMMANDS = {
    "planner": "nodetrust-planner",
    "research-worker": "nodetrust-research-worker",
    "claimset-signer": "nodetrust-claimset-signer",
    "committer": "nodetrust-committer",
    "projector": "nodetrust-projector",
}
T388_WORKER_SERVICES = tuple(WORKER_COMMANDS)
T388_RUN_CONFIG_PATH = REPOSITORY_ROOT / "experiments/configs/m1-synthetic.json"
T507_RUNTIME_ENTRYPOINT_PATH = (
    REPOSITORY_ROOT / "infra/containers/python-service/runtime-entrypoint.sh"
)
T423_RUN_CONFIG_CONSUMERS = ("api", "planner", "research-worker", "committer")
T462_MODEL_ROLE_CREDENTIALS: Mapping[str, str] = {
    "planner": "NODETRUST_PLANNER_API_KEY",
    "research-worker": "NODETRUST_EXTRACTOR_API_KEY",
    "committer": "NODETRUST_JUDGE_API_KEY",
}
T462_MODEL_CREDENTIAL_KEYS = frozenset(T462_MODEL_ROLE_CREDENTIALS.values())
T388_MAILBOX_ROUTES: Mapping[str, tuple[str, frozenset[str]]] = {
    "research-task": (
        "NODETRUST_RESEARCH_TASK_MAILBOX_ROOT",
        frozenset({"planner", "research-worker"}),
    ),
    "evidence-pack": (
        "NODETRUST_EVIDENCE_PACK_MAILBOX_ROOT",
        frozenset({"research-worker"}),
    ),
    "unsigned-claimset": (
        "NODETRUST_UNSIGNED_CLAIMSET_MAILBOX_ROOT",
        frozenset({"research-worker", "claimset-signer"}),
    ),
    "signed-claimset": (
        "NODETRUST_SIGNED_CLAIMSET_MAILBOX_ROOT",
        frozenset({"claimset-signer", "committer"}),
    ),
}
T388_ROLE_CAPABILITIES: Mapping[str, frozenset[str]] = {
    "planner": frozenset(
        {
            "NODETRUST_PLANNER_API_KEY",
            "NODETRUST_PLANNER_DATABASE_URL",
            "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST",
            "NODETRUST_RUN_CONFIG_HASH",
            "NODETRUST_RUN_CONFIG_PATH",
        }
    ),
    "research-worker": frozenset(
        {
            "NODETRUST_EXTRACTOR_API_KEY",
            "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST",
            "NODETRUST_RETAINED_BLOB_ROOT",
            "NODETRUST_RUN_CONFIG_HASH",
            "NODETRUST_RUN_CONFIG_PATH",
            "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST",
        }
    ),
    "claimset-signer": frozenset(
        {
            "NODETRUST_SIGNING_KEY_ID",
            "NODETRUST_SIGNING_KEY_PATH",
        }
    ),
    "committer": frozenset(
        {
            "NODETRUST_COMMITTER_DATABASE_URL",
            "NODETRUST_JUDGE_API_KEY",
            "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST",
            "NODETRUST_RESTRICTED_MODEL_PROXY_URL",
            "NODETRUST_RUN_CONFIG_HASH",
            "NODETRUST_RUN_CONFIG_PATH",
        }
    ),
    "projector": frozenset(
        {
            "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST",
            "NODETRUST_GRAPH_PASSWORD",
            "NODETRUST_GRAPH_USERNAME",
            "NODETRUST_PROJECTOR_DATABASE_URL",
        }
    ),
}
REPLAY_ENVIRONMENT_KEYS = frozenset(
    {
        "NODETRUST_REPLAY_CONFIG_ROOT",
        "NODETRUST_REPLAY_CONFIG_PATH",
        "NODETRUST_REPLAY_SCENARIO_ROOT",
        "NODETRUST_REPLAY_SCENARIO_PATH",
        "NODETRUST_REPLAY_RECORDINGS_ROOT",
        "NODETRUST_REPLAY_MAX_FILE_BYTES",
    }
)
_ROLE_SECRET_DIRECTORY = tempfile.TemporaryDirectory(prefix="nodetrust-t267-role-secrets-")

T349_SUBJECT_ID = uuid.UUID("34900000-0000-4000-8000-000000000001")
T349_OBJECT_ID = uuid.UUID("34900000-0000-4000-8000-000000000002")
T349_CHECKED_SOURCE_ID = uuid.UUID("34900000-0000-4000-8000-000000000003")
T349_OVERDUE_SOURCE_ID = uuid.UUID("34900000-0000-4000-8000-000000000004")
T349_FACT_ID = uuid.UUID("34900000-0000-4000-8000-000000000005")
T349_RUN_ID = uuid.UUID("34900000-0000-4000-8000-000000000006")
T349_CLAIM_ID = uuid.UUID("34900000-0000-4000-8000-000000000007")
T349_DECISION_ID = uuid.UUID("34900000-0000-4000-8000-000000000008")
T349_EVIDENCE_ID = uuid.UUID("34900000-0000-4000-8000-000000000009")
T349_DOCUMENT_ID = uuid.UUID("34900000-0000-4000-8000-00000000000a")
T349_DOCUMENT_VERSION_ID = uuid.UUID("34900000-0000-4000-8000-00000000000b")
T349_VALID_FROM = "2026-07-03"
T349_RECORDED_AT = "2026-07-08T09:30:00Z"
T349_PROFILE_AS_OF = "2026-07-10T12:00:00Z"
T349_DELTA_FROM = "2026-07-03T00:00:00Z"
T349_DELTA_TO = "2026-07-04T00:00:00Z"
T349_UNKNOWN_REASON = "The checked filing does not disclose an ownership percentage."
T349_OPEN_QUESTION = f"Check overdue source {T349_OVERDUE_SOURCE_ID} for ownership percentage."
T349_SOURCE_TEXT = "Áda owns an undisclosed percentage of Acme."
T349_QUOTE = "Áda owns an undisclosed percentage of Acme."
T349_DISPOSABLE_TRUSTED_NETWORKS: Mapping[str, tuple[str, str, str, str]] = {
    "postgres-data": (
        "172.30.61.0/24",
        "172.31.249.0/24",
        "postgres",
        "172.31.249.2",
    ),
    "model-allowlist-egress": (
        "172.30.62.0/24",
        "172.31.250.0/24",
        "model-egress-proxy",
        "172.31.250.2",
    ),
}


def _t388_run_config_hash() -> str:
    payload = json.loads(T388_RUN_CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    config_hash = payload.get("config_hash")
    assert isinstance(config_hash, str) and re.fullmatch(r"[0-9a-f]{64}", config_hash)
    return config_hash


@functools.lru_cache(maxsize=1)
def _role_secret_file_environment() -> dict[str, str]:
    root = Path(_ROLE_SECRET_DIRECTORY.name)
    environment: dict[str, str] = {}
    for role in ("API", "PLANNER", "COMMITTER", "PROJECTOR"):
        path = root / f"{role.casefold()}.password"
        path.write_text(uuid.uuid4().hex, encoding="utf-8")
        path.chmod(0o600)
        environment[f"NODETRUST_{role}_DATABASE_PASSWORD_FILE"] = str(path)
    return environment


def _compose_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("OPENAI_API_KEY", None)
    environment.pop("GEMINI_API_KEY", None)
    environment.update(
        {
            "LANGFUSE_ENCRYPTION_KEY": "a" * 64,
            "LANGFUSE_NEXTAUTH_SECRET": "t267-build-only",
            "LANGFUSE_SALT": "t267-build-only",
            "NEO4J_AUTH": "neo4j/t267-build-only",
            "NODETRUST_API_DATABASE_PASSWORD": "t267-build-only",
            "NODETRUST_AS_OF": "2026-06-01",
            "NODETRUST_CHECKPOINT_ENCRYPTION_REQUIRED": "true",
            "NODETRUST_CHECKPOINT_MOUNT": "/t267-external-medium-not-mounted",
            "NODETRUST_CHECKPOINT_STORE_ID": "t267-secondary",
            "NODETRUST_COMMITTER_DATABASE_PASSWORD": "t267-build-only",
            "NODETRUST_ENTITY_ID": "t388-entity",
            "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST": (
                "https://extractor-model.t388.invalid/v1"
            ),
            "NODETRUST_EXTRACTOR_API_KEY": "t462-extractor-only",
            "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST": "bolt://neo4j:7687",
            "NODETRUST_GRAPH_PASSWORD": "t388-build-only",
            "NODETRUST_GRAPH_USERNAME": "nodetrust_projector",
            "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": ("https://judge-model.t267.invalid/v1"),
            "NODETRUST_JUDGE_API_KEY": "t462-judge-only",
            "NODETRUST_PLANNER_API_KEY": "t462-planner-only",
            "NODETRUST_PLANNER_DATABASE_PASSWORD": "t267-build-only",
            "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST": (
                "https://planner-model.t388.invalid/v1"
            ),
            "NODETRUST_PRIMARY_STORE_ID": "t267-primary",
            "NODETRUST_PROJECTOR_DATABASE_PASSWORD": "t267-build-only",
            "NODETRUST_RECOVERY_ENCRYPTION_SECRET": "t267-build-only",
            "NODETRUST_REPLAY_CONFIG_PATH": "run-config.json",
            "NODETRUST_REPLAY_CONFIG_ROOT": str(REPOSITORY_ROOT / "experiments/configs"),
            "NODETRUST_REPLAY_MAX_FILE_BYTES": "1048576",
            "NODETRUST_REPLAY_RECORDINGS_ROOT": str(REPOSITORY_ROOT / "experiments/recordings"),
            "NODETRUST_REPLAY_SCENARIO_PATH": "one-day.json",
            "NODETRUST_REPLAY_SCENARIO_ROOT": str(REPOSITORY_ROOT / "experiments/scenarios"),
            "NODETRUST_RUN_CONFIG_HASH": _t388_run_config_hash(),
            "NODETRUST_RUN_CONFIG_FILE": str(T388_RUN_CONFIG_PATH),
            "NODETRUST_SIGNING_KEY_ID": "claimset-2026-09",
            "NODETRUST_SIGNING_KEY_PATH": "/t388-signing-key-not-mounted",
            "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST": "https://source.t388.invalid/v1",
            "NODETRUST_WORKER_POLL_SECONDS": "0.01",
            "POSTGRES_PASSWORD": "t267-build-only",
        }
    )
    environment.update(_role_secret_file_environment())
    return environment


def _run(
    arguments: Sequence[str],
    *,
    timeout: int = 300,
    environment: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            list(arguments),
            cwd=REPOSITORY_ROOT,
            env=dict(environment) if environment is not None else _compose_environment(),
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as error:
        raise AssertionError("T267 requires Docker and Docker Compose") from error


def _require_success(
    completed: subprocess.CompletedProcess[str],
    *,
    action: str,
) -> str:
    assert completed.returncode == 0, (
        f"{action} failed: {completed.stderr.strip() or completed.stdout.strip()}"
    )
    return completed.stdout


@functools.lru_cache(maxsize=1)
def _compose_config() -> Mapping[str, Any]:
    rendered = _require_success(
        _run(
            (
                "docker",
                "compose",
                "--file",
                str(COMPOSE_PATH),
                "config",
                "--format",
                "json",
            ),
            timeout=30,
        ),
        action="render application deployment",
    )
    decoded = json.loads(rendered)
    assert isinstance(decoded, dict)
    return cast(Mapping[str, Any], decoded)


@functools.lru_cache(maxsize=1)
def _replay_profile_compose_config() -> Mapping[str, Any]:
    rendered = _require_success(
        _run(
            (
                "docker",
                "compose",
                "--file",
                str(COMPOSE_PATH),
                "--profile",
                "replay",
                "config",
                "--format",
                "json",
            ),
            timeout=30,
        ),
        action="render caller-selected replay deployment",
    )
    decoded = json.loads(rendered)
    assert isinstance(decoded, dict)
    return cast(Mapping[str, Any], decoded)


def _compose_config_for_run_config(path: Path, config_hash: str) -> Mapping[str, Any]:
    environment = _compose_environment()
    environment["NODETRUST_RUN_CONFIG_FILE"] = str(path)
    environment["NODETRUST_RUN_CONFIG_HASH"] = config_hash
    rendered = _require_success(
        _run(
            (
                "docker",
                "compose",
                "--file",
                str(COMPOSE_PATH),
                "config",
                "--format",
                "json",
            ),
            timeout=30,
            environment=environment,
        ),
        action="render operator-selected RunConfig deployment",
    )
    decoded = json.loads(rendered)
    assert isinstance(decoded, dict)
    return cast(Mapping[str, Any], decoded)


def _services() -> Mapping[str, Mapping[str, Any]]:
    raw = _compose_config().get("services")
    assert isinstance(raw, dict), "Compose must render a service mapping"
    return cast(Mapping[str, Mapping[str, Any]], raw)


def _replay_profile_services() -> Mapping[str, Mapping[str, Any]]:
    raw = _replay_profile_compose_config().get("services")
    assert isinstance(raw, dict), "activated replay profile must render a service mapping"
    return cast(Mapping[str, Mapping[str, Any]], raw)


def _service(name: str) -> Mapping[str, Any]:
    value = _services().get(name)
    assert isinstance(value, dict), f"missing deployed service {name}"
    return value


def _replay_profile_service(name: str) -> Mapping[str, Any]:
    value = _replay_profile_services().get(name)
    assert isinstance(value, dict), f"missing deployed replay-profile service {name}"
    return value


def _environment(service: Mapping[str, Any]) -> Mapping[str, str]:
    value = service.get("environment", {})
    assert isinstance(value, dict), "service environment must be an explicit mapping"
    return {str(key): str(item) for key, item in value.items()}


def _command(service: Mapping[str, Any]) -> tuple[str, ...]:
    value = service.get("command", ())
    if isinstance(value, str):
        return tuple(value.split())
    assert isinstance(value, list), "service command must be an exec-form list"
    return tuple(str(item) for item in value)


def _networks(service: Mapping[str, Any]) -> set[str]:
    value = service.get("networks", {})
    if isinstance(value, dict):
        return {str(item) for item in value}
    assert isinstance(value, list), "service networks must be explicit"
    return {str(item) for item in value}


def _published_ports(service: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    value = service.get("ports", [])
    assert isinstance(value, list)
    assert all(isinstance(item, dict) for item in value)
    return cast(list[Mapping[str, Any]], value)


def _mounts(service: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    value = service.get("volumes", [])
    assert isinstance(value, list), "service mounts must be explicit"
    assert all(isinstance(item, dict) for item in value)
    return cast(list[Mapping[str, Any]], value)


def _mount_text(mount: Mapping[str, Any]) -> str:
    return " ".join(str(mount.get(key, "")) for key in ("source", "target")).casefold()


def _security_options(service: Mapping[str, Any]) -> set[str]:
    value = service.get("security_opt", [])
    assert isinstance(value, list)
    return {str(item) for item in value}


def _build_definition(service: Mapping[str, Any]) -> Mapping[str, Any]:
    value = service.get("build")
    assert isinstance(value, dict), "application services must build from the locked workspace"
    return value


def _mounts_at(
    service: Mapping[str, Any],
    target: str,
) -> list[Mapping[str, Any]]:
    return [mount for mount in _mounts(service) if str(mount.get("target", "")) == target]


def _read_only_file_capabilities(
    service: Mapping[str, Any],
    target: str,
) -> list[tuple[str, str, bool]]:
    capabilities = [
        (
            str(mount.get("type", "volume")),
            str(mount.get("source", "")),
            mount.get("read_only") is True,
        )
        for mount in _mounts_at(service, target)
    ]
    for capability_kind in ("configs", "secrets"):
        raw_capabilities = service.get(capability_kind, [])
        assert isinstance(raw_capabilities, list)
        for raw_capability in raw_capabilities:
            assert isinstance(raw_capability, dict), (
                f"{capability_kind} must name an explicit source and target"
            )
            if str(raw_capability.get("target", "")) == target:
                capabilities.append(
                    (
                        capability_kind[:-1],
                        str(raw_capability.get("source", "")),
                        True,
                    )
                )
    return capabilities


def _inspect_existing_image(image: str) -> Mapping[str, Any]:
    inspected_text = _require_success(
        _run(("docker", "image", "inspect", image), timeout=20),
        action=f"inspect already-built deployed image {image} without building it",
    )
    inspected = json.loads(inspected_text)
    assert isinstance(inspected, list) and len(inspected) == 1
    result = inspected[0]
    assert isinstance(result, dict)
    return cast(Mapping[str, Any], result)


@functools.lru_cache(maxsize=1)
def _build_locked_images() -> None:
    _require_success(
        _run(
            (
                "docker",
                "compose",
                "--file",
                str(COMPOSE_PATH),
                "build",
                "api",
                "planner",
                "web",
            )
        ),
        action="build locked API, worker, and web images",
    )


def test_t267_compose_invokes_real_installed_application_roles() -> None:
    api = _service("api")
    assert _command(api) == ("nodetrust-api",), (
        "the API container must execute its installed production composition root"
    )

    worker_images: set[str] = set()
    worker_targets: set[str] = set()
    for service_name, entrypoint in WORKER_COMMANDS.items():
        service = _service(service_name)
        assert _command(service) == (entrypoint,), (
            f"{service_name} must execute its fixed installed role entry point"
        )
        worker_images.add(str(service.get("image", "")))
        target = _build_definition(service).get("target")
        assert isinstance(target, str) and target
        worker_targets.add(target)

    api_target = _build_definition(api).get("target")
    assert isinstance(api_target, str) and api_target
    assert len(worker_images) == 1, "all fixed worker roles must share one locked worker image"
    assert len(worker_targets) == 1
    assert api_target not in worker_targets, "API and worker runtime targets must remain distinct"
    assert str(api.get("image", "")) not in worker_images

    expected_database_keys = {
        "planner": "NODETRUST_PLANNER_DATABASE_URL",
        "committer": "NODETRUST_COMMITTER_DATABASE_URL",
        "projector": "NODETRUST_PROJECTOR_DATABASE_URL",
    }
    expected_database_users = _DATABASE_ROLE_USERS
    for role, key in expected_database_keys.items():
        role_environment = _environment(_service(role))
        assert key in role_environment
        assert f"postgresql://{expected_database_users[role]}:" in role_environment[key]
        assert "NODETRUST_DATABASE_URL" not in role_environment

    research_environment = _environment(_service("research-worker"))
    assert not any("DATABASE" in key.upper() for key in research_environment)


def test_t267_built_images_contain_only_locked_runtime_packages() -> None:
    _build_locked_images()
    api_image = str(_service("api").get("image", ""))
    worker_image = str(_service("planner").get("image", ""))
    assert api_image and worker_image and api_image != worker_image

    probes = {
        api_image: {
            "fastapi": "0.141.1",
            "nodetrust-api": "0.1.0",
            "uvicorn": "0.52.4",
        },
        worker_image: {
            "nodetrust-worker": "0.1.0",
            "pydantic-settings": "2.15.0",
        },
    }
    for image, expected in probes.items():
        program = (
            "import importlib.util,json;"
            "from importlib.metadata import version;"
            f"expected={expected!r};"
            "actual={name:version(name) for name in expected};"
            "assert actual==expected,(actual,expected);"
            "assert importlib.util.find_spec('pytest') is None;"
            "print(json.dumps(actual,sort_keys=True))"
        )
        _require_success(
            _run(
                (
                    "docker",
                    "run",
                    "--rm",
                    "--network",
                    "none",
                    "--read-only",
                    "--entrypoint",
                    "python",
                    image,
                    "-c",
                    program,
                ),
                timeout=60,
            ),
            action=f"verify locked runtime packages in {image}",
        )


def test_t267_built_web_image_serves_the_real_spa_root() -> None:
    _build_locked_images()
    image = str(_service("web").get("image", ""))
    assert image
    container_name = f"nodetrust-t267-web-{uuid.uuid4().hex[:12]}"
    try:
        started = _run(
            (
                "docker",
                "run",
                "--detach",
                "--name",
                container_name,
                "--read-only",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges:true",
                "--tmpfs",
                "/tmp:size=16m,mode=1777",
                "--publish",
                "127.0.0.1::5173",
                "--env",
                "NODETRUST_API_ORIGIN=http://127.0.0.1:9",
                image,
            ),
            timeout=30,
        )
        _require_success(started, action="start built web image")
        port_output = _require_success(
            _run(("docker", "port", container_name, "5173/tcp"), timeout=10),
            action="inspect built web loopback port",
        ).strip()
        host, separator, port = port_output.rpartition(":")
        assert separator and host in {"127.0.0.1", "localhost", "::1"}
        root_url = f"http://127.0.0.1:{int(port)}/"
        body = b""
        status = 0
        for _ in range(40):
            try:
                with urllib.request.urlopen(root_url, timeout=1) as response:
                    status = response.status
                    body = response.read(1_000_000)
                break
            except (OSError, urllib.error.HTTPError):
                time.sleep(0.1)
        assert status == 200
        decoded = body.decode("utf-8")
        assert '<div id="root"></div>' in decoded
        assert "health-only" not in decoded.casefold()
    finally:
        _run(("docker", "rm", "--force", container_name), timeout=20)


def test_t267_effective_application_security_and_networks_remain_closed() -> None:
    _build_locked_images()
    for service_name in APPLICATION_SERVICES:
        service = _service(service_name)
        assert service.get("read_only") is True
        assert {str(item).upper() for item in cast(list[object], service.get("cap_drop", []))} == {
            "ALL"
        }
        assert "no-new-privileges:true" in _security_options(service)

    for service_name in ("api", "web"):
        ports = _published_ports(_service(service_name))
        assert ports
        assert all(str(port.get("host_ip")) in {"127.0.0.1", "::1"} for port in ports)

    postgres_networks = _networks(_service("postgres"))
    source_networks = _networks(_service("research-worker"))
    assert _networks(_service("planner")) & postgres_networks
    assert _networks(_service("committer")) & postgres_networks
    assert _networks(_service("projector")) & postgres_networks
    assert not source_networks & postgres_networks
    assert not _networks(_service("committer")) & source_networks
    assert _service("claimset-signer").get("network_mode") == "none"

    for service_name in APPLICATION_SERVICES:
        image = str(_service(service_name).get("image", ""))
        assert image
        inspected = json.loads(
            _require_success(
                _run(("docker", "image", "inspect", image), timeout=20),
                action=f"inspect {service_name} image",
            )
        )
        assert isinstance(inspected, list) and len(inspected) == 1
        config = inspected[0].get("Config", {})
        assert isinstance(config, dict)
        user = str(config.get("User", ""))
        assert user and user not in {"0", "0:0", "root"}, (
            f"{service_name} image must declare a non-root runtime user"
        )


def test_t326_replay_profile_has_only_file_inputs_and_an_isolated_network() -> None:
    assert "replay" not in _services(), (
        "replay must be excluded from the default live topology until explicitly selected"
    )
    replay = _replay_profile_service("replay")

    profiles = replay.get("profiles", [])
    assert isinstance(profiles, list)
    assert {str(profile) for profile in profiles} == {"replay"}, (
        "replay must be caller-selected and must not join the default live stack"
    )
    assert _command(replay) == ("nodetrust-replay-runtime",), (
        "replay must execute the installed bounded stdin/stdout process, not a server"
    )
    assert _published_ports(replay) == []
    assert replay.get("expose", []) == []
    assert replay.get("depends_on", {}) == {}

    assert replay.get("read_only") is True
    assert {str(item).upper() for item in cast(list[object], replay.get("cap_drop", []))} == {"ALL"}
    assert "no-new-privileges:true" in _security_options(replay)

    replay_environment = _environment(replay)
    assert set(replay_environment) == REPLAY_ENVIRONMENT_KEYS, (
        "replay receives only its six non-secret, caller-authorized file bounds"
    )
    caller_environment = _compose_environment()
    assert replay_environment == {
        key: caller_environment[key] for key in REPLAY_ENVIRONMENT_KEYS
    }, "Compose must not substitute broader or image-owned replay paths"
    maximum_bytes = replay_environment["NODETRUST_REPLAY_MAX_FILE_BYTES"]
    assert maximum_bytes.isdecimal() and int(maximum_bytes) > 0

    bounded_files = (
        ("NODETRUST_REPLAY_CONFIG_ROOT", "NODETRUST_REPLAY_CONFIG_PATH"),
        ("NODETRUST_REPLAY_SCENARIO_ROOT", "NODETRUST_REPLAY_SCENARIO_PATH"),
    )
    for root_key, path_key in bounded_files:
        root = Path(replay_environment[root_key])
        path = Path(replay_environment[path_key])
        assert root.is_absolute()
        assert not path.is_absolute()
        assert path.parts and path != Path(".")
        assert not any(part in {".", ".."} for part in path.parts), (
            f"{path_key} must be a non-traversing path relative to {root_key}"
        )
    recordings_root = Path(replay_environment["NODETRUST_REPLAY_RECORDINGS_ROOT"])
    assert recordings_root.is_absolute()

    replay_mounts = _mounts(replay)
    expected_roots = {
        replay_environment["NODETRUST_REPLAY_CONFIG_ROOT"],
        replay_environment["NODETRUST_REPLAY_SCENARIO_ROOT"],
        replay_environment["NODETRUST_REPLAY_RECORDINGS_ROOT"],
    }
    assert len(replay_mounts) == 3
    assert {str(mount.get("target", "")) for mount in replay_mounts} == expected_roots
    assert all(mount.get("type") == "bind" for mount in replay_mounts)
    assert all(mount.get("read_only") is True for mount in replay_mounts)
    assert {str(mount.get("source", "")) for mount in replay_mounts} == expected_roots
    assert replay.get("secrets", []) == []
    assert replay.get("configs", []) == []
    assert "env_file" not in replay
    assert not any(
        marker in _mount_text(mount)
        for mount in replay_mounts
        for marker in ("checkpoint", "recovery", "postgres", "neo4j", "signing")
    )

    replay_networks = _networks(replay)
    assert len(replay_networks) == 1, (
        "replay needs one explicit internal network, never a live capability network"
    )
    network_definitions = _replay_profile_compose_config().get("networks")
    assert isinstance(network_definitions, dict)
    replay_network_name = next(iter(replay_networks))
    replay_network = network_definitions.get(replay_network_name)
    assert isinstance(replay_network, dict)
    assert replay_network.get("internal") is True
    for service_name, service in _replay_profile_services().items():
        if service_name != "replay":
            assert replay_networks.isdisjoint(_networks(service)), (
                f"replay network must not be shared with live service {service_name}"
            )


def test_t326_deployed_replay_image_contains_the_installed_runtime() -> None:
    replay = _replay_profile_service("replay")
    image = str(replay.get("image", ""))
    assert image, "the replay process must use an immutable application image"
    inspected_text = _require_success(
        _run(("docker", "image", "inspect", image), timeout=20),
        action="inspect the already-built replay application image",
    )
    inspected = json.loads(inspected_text)
    assert isinstance(inspected, list) and len(inspected) == 1
    image_config = inspected[0].get("Config", {})
    assert isinstance(image_config, dict)
    image_environment = image_config.get("Env", [])
    assert isinstance(image_environment, list)
    forbidden_ambient_markers = (
        "API_KEY",
        "DATABASE",
        "MODEL_ENDPOINT",
        "NEO4J",
        "POSTGRES",
        "SECRET",
        "SIGNING",
        "TOKEN",
    )
    for assignment in image_environment:
        key = str(assignment).partition("=")[0].upper()
        assert not any(marker in key for marker in forbidden_ambient_markers), (
            f"replay image must not bake in ambient live capability {key}"
        )

    program = (
        "import shutil;"
        "from importlib.metadata import distribution,entry_points;"
        "dist=distribution('nodetrust-simulation');"
        "matches=list(entry_points(group='console_scripts',"
        "name='nodetrust-replay-runtime'));"
        "assert len(matches)==1,matches;"
        "assert matches[0].value=='nodetrust_simulation.runtime:main',matches[0];"
        "assert shutil.which('nodetrust-replay-runtime') is not None;"
        "matches[0].load();"
        "print(dist.version)"
    )
    _require_success(
        _run(
            (
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--read-only",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges:true",
                "--entrypoint",
                "python",
                image,
                "-c",
                program,
            ),
            timeout=30,
        ),
        action="load the installed replay runtime from its deployed image",
    )


@pytest.mark.parametrize("service_name", T388_WORKER_SERVICES)
def test_t388_worker_receives_its_exact_runtime_identity_and_capabilities(
    service_name: str,
) -> None:
    service = _service(service_name)
    environment = _environment(service)
    expected_capabilities = T388_ROLE_CAPABILITIES[service_name]
    all_role_capabilities = frozenset().union(*T388_ROLE_CAPABILITIES.values())

    assert _command(service) == (WORKER_COMMANDS[service_name],)
    assert environment.get("NODETRUST_WORKER_ROLE") == service_name, (
        f"{service_name} must receive the identity enforced by its fixed entry point"
    )
    assert environment.get("NODETRUST_WORKER_MODE") == "service"
    assert environment.get("NODETRUST_ENTITY_ID") == _compose_environment()["NODETRUST_ENTITY_ID"]
    as_of = environment.get("NODETRUST_AS_OF", "")
    assert as_of, f"{service_name} must receive its bounded as-of date"
    assert date.fromisoformat(as_of).isoformat() == as_of
    assert as_of == _compose_environment()["NODETRUST_AS_OF"]
    poll_value = environment.get("NODETRUST_WORKER_POLL_SECONDS", "")
    assert poll_value, f"{service_name} must receive an explicit service poll interval"
    poll_seconds = float(poll_value)
    assert poll_seconds >= 0
    assert environment.keys() & all_role_capabilities == expected_capabilities, (
        f"{service_name} must receive every required role capability and no other role's"
    )
    assert all(environment[key].strip() for key in expected_capabilities)
    assert "NODETRUST_ROLE" not in environment, (
        "worker identity must have one authoritative environment key"
    )
    if expected_user := _DATABASE_ROLE_USERS.get(service_name):
        database_key = f"NODETRUST_{service_name.upper()}_DATABASE_URL"
        assert f"postgresql://{expected_user}:" in environment[database_key]
    else:
        assert not any("DATABASE" in key.upper() for key in environment), (
            f"{service_name} is a database-free trust boundary"
        )

    endpoint_keys = {key for key in expected_capabilities if key.endswith("ENDPOINT_ALLOWLIST")}
    caller_environment = _compose_environment()
    for key in endpoint_keys:
        assert environment[key] == caller_environment[key]
        expected_scheme = "bolt://" if key.startswith("NODETRUST_GRAPH_") else "https://"
        assert all(endpoint.startswith(expected_scheme) for endpoint in environment[key].split(","))

    if service_name == "research-worker":
        retained_root = environment["NODETRUST_RETAINED_BLOB_ROOT"]
        retained_mounts = _mounts_at(service, retained_root)
        assert len(retained_mounts) == 1
        assert retained_mounts[0].get("source") == "retained-blobs"
        assert retained_mounts[0].get("read_only") is not True


@pytest.mark.parametrize("route_name", tuple(T388_MAILBOX_ROUTES))
def test_t388_one_way_mailbox_route_is_mounted_only_for_its_actors(
    route_name: str,
) -> None:
    environment_key, route_actors = T388_MAILBOX_ROUTES[route_name]
    deployed_processes = ("api", *T388_WORKER_SERVICES)

    for service_name in deployed_processes:
        service = _service(service_name)
        environment = _environment(service)
        route_mounts = [
            mount for mount in _mounts(service) if str(mount.get("source", "")) == route_name
        ]
        if service_name == "api":
            if route_name == "research-task":
                submission_root = environment.get("NODETRUST_MAILBOX_ROOT", "")
                assert Path(submission_root).is_absolute()
                assert len(route_mounts) == 1
                assert str(route_mounts[0].get("target", "")) == submission_root
                assert route_mounts[0].get("read_only") is not True
            else:
                assert environment_key not in environment
                assert route_mounts == []
            continue
        if service_name in route_actors:
            runtime_root = environment.get(environment_key, "")
            assert Path(runtime_root).is_absolute(), (
                f"{service_name} must configure the exact {route_name} runtime root"
            )
            assert len(route_mounts) == 1
            mount = route_mounts[0]
            assert mount.get("type") == "volume"
            assert str(mount.get("target", "")) == runtime_root
            assert mount.get("read_only") is not True, (
                f"{service_name} must claim/release/complete {route_name} leases atomically"
            )
        else:
            assert environment_key not in environment
            assert route_mounts == [], (
                f"{service_name} must not receive the {route_name} capability"
            )


@pytest.mark.parametrize("service_name", T388_WORKER_SERVICES)
def test_t388_worker_has_a_distinct_writable_operational_checkpoint_root(
    service_name: str,
) -> None:
    service = _service(service_name)
    environment = _environment(service)
    checkpoint_root = environment.get("NODETRUST_OPERATIONAL_CHECKPOINT_ROOT", "")
    assert Path(checkpoint_root).is_absolute(), (
        f"{service_name} needs an explicit operational retry checkpoint root"
    )
    checkpoint_mounts = _mounts_at(service, checkpoint_root)
    assert len(checkpoint_mounts) == 1
    checkpoint_mount = checkpoint_mounts[0]
    assert checkpoint_mount.get("type") == "volume"
    assert checkpoint_mount.get("read_only") is not True
    checkpoint_source = str(checkpoint_mount.get("source", ""))
    assert checkpoint_source
    assert checkpoint_source not in {
        "completed-checkpoints",
        "postgres-data",
        "retained-blobs",
        *T388_MAILBOX_ROUTES,
    }
    volumes = _compose_config().get("volumes")
    assert isinstance(volumes, dict) and checkpoint_source in volumes


def test_t388_operational_checkpoint_roots_are_not_shared_between_roles() -> None:
    roots_and_sources: set[tuple[str, str]] = set()
    for service_name in T388_WORKER_SERVICES:
        service = _service(service_name)
        checkpoint_root = _environment(service).get("NODETRUST_OPERATIONAL_CHECKPOINT_ROOT", "")
        assert checkpoint_root, f"{service_name} lacks its operational checkpoint root"
        checkpoint_mounts = _mounts_at(service, checkpoint_root)
        assert len(checkpoint_mounts) == 1
        roots_and_sources.add((checkpoint_root, str(checkpoint_mounts[0].get("source", ""))))
    assert len(roots_and_sources) == len(T388_WORKER_SERVICES), (
        "each fixed role needs a distinct retry-state capability"
    )


def test_t388_no_worker_receives_a_generic_shared_mailbox_root() -> None:
    for service_name in T388_WORKER_SERVICES:
        service = _service(service_name)
        environment = _environment(service)
        assert "NODETRUST_MAILBOX_ROOT" not in environment
        typed_targets = {
            environment[key] for key, _actors in T388_MAILBOX_ROUTES.values() if key in environment
        }
        for mount in _mounts(service):
            target = str(mount.get("target", ""))
            if "mailbox" in target.casefold():
                assert target in typed_targets, (
                    f"{service_name} exposes an unowned mailbox parent or route"
                )


def test_t388_api_uses_only_postgres_accepted_read_models() -> None:
    api = _service("api")
    environment = _environment(api)
    assert _command(api) == ("nodetrust-api",)
    assert environment.get("NODETRUST_ROLE") == "api"
    assert "NODETRUST_API_DATABASE_URL" not in environment
    assert "NODETRUST_DATABASE_URL" not in environment
    assert "NODETRUST_API_DATABASE_PASSWORD" not in environment
    assert _secret_names(api) == {"nodetrust_api_database_password"}
    entrypoint = T507_RUNTIME_ENTRYPOINT_PATH.read_text(encoding="utf-8")
    assert "/run/secrets/nodetrust_api_database_password" in entrypoint
    assert "postgresql://nodetrust_api:" in entrypoint
    assert "NODETRUST_API_DATABASE_PASSWORD is forbidden" in entrypoint
    assert environment.get("NODETRUST_API_HOST") == "0.0.0.0"
    assert environment.get("NODETRUST_API_PORT") == "8000"
    assert any(
        str(port.get("target", "")) == environment["NODETRUST_API_PORT"]
        and str(port.get("host_ip", "")) in {"127.0.0.1", "::1"}
        for port in _published_ports(api)
    )
    assert _networks(api) == {"api-data", "postgres-data"}
    assert not any(
        marker in key.upper() for key in environment for marker in ("GRAPH", "NEO4J", "SIGNING_KEY")
    ), "the accepted-read API must not receive graph or signing capability"
    submission_root = environment.get("NODETRUST_MAILBOX_ROOT", "")
    assert Path(submission_root).is_absolute()
    mailbox_mounts = [mount for mount in _mounts(api) if "mailbox" in _mount_text(mount)]
    assert len(mailbox_mounts) == 1
    assert mailbox_mounts[0].get("source") == "research-task"
    assert mailbox_mounts[0].get("target") == submission_root
    assert mailbox_mounts[0].get("read_only") is not True
    retained_root = environment.get("NODETRUST_RETAINED_BLOB_ROOT", "")
    assert Path(retained_root).is_absolute()
    retained_mounts = _mounts_at(api, retained_root)
    assert len(retained_mounts) == 1
    assert retained_mounts[0].get("source") == "retained-blobs"
    assert retained_mounts[0].get("read_only") is True
    assert not any(
        any(marker in _mount_text(mount) for marker in ("graph", "neo4j")) for mount in _mounts(api)
    )
    dependencies = api.get("depends_on", {})
    assert isinstance(dependencies, dict)
    assert "postgres" in dependencies
    assert "neo4j" not in dependencies


def test_t388_api_and_committer_share_the_pinned_read_only_run_config() -> None:
    config_sources: set[str] = set()
    for service_name in ("api", "committer"):
        service = _service(service_name)
        environment = _environment(service)
        config_target = environment.get("NODETRUST_RUN_CONFIG_PATH", "")
        assert Path(config_target).is_absolute(), (
            f"{service_name} must receive the exact mounted RunConfig"
        )
        capabilities = _read_only_file_capabilities(service, config_target)
        assert len(capabilities) == 1
        capability_kind, source, read_only = capabilities[0]
        assert capability_kind in {"bind", "config"}
        assert source and read_only
        config_sources.add(source)
    assert len(config_sources) == 1, "API and Committer must pin the same RunConfig"

    config_source = Path(next(iter(config_sources)))
    assert config_source.is_file()
    payload = json.loads(config_source.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    accepted_config_hash = _t388_run_config_hash()
    assert payload.get("config_hash") == accepted_config_hash
    committer_environment = _environment(_service("committer"))
    assert committer_environment.get("NODETRUST_RUN_CONFIG_HASH") == accepted_config_hash


@pytest.mark.parametrize(
    "missing_input",
    ("NODETRUST_RUN_CONFIG_FILE", "NODETRUST_RUN_CONFIG_HASH"),
)
def test_t423_run_config_selection_inputs_are_required(missing_input: str) -> None:
    environment = _compose_environment()
    environment.pop(missing_input)

    rendered = _run(
        (
            "docker",
            "compose",
            "--file",
            str(COMPOSE_PATH),
            "config",
            "--format",
            "json",
        ),
        timeout=30,
        environment=environment,
    )

    assert rendered.returncode != 0, (
        f"Compose accepted a deployment without required operator input {missing_input}"
    )
    diagnostic = f"{rendered.stderr}\n{rendered.stdout}"
    assert missing_input in diagnostic


def test_t423_operator_selected_run_config_is_shared_by_exact_consumers() -> None:
    selected_path = REPOSITORY_ROOT / "experiments/configs/m1-live.json"
    selected_payload = json.loads(selected_path.read_text(encoding="utf-8"))
    assert isinstance(selected_payload, dict)
    selected_hash = selected_payload.get("config_hash")
    assert isinstance(selected_hash, str) and re.fullmatch(r"[0-9a-f]{64}", selected_hash)
    rendered = _compose_config_for_run_config(selected_path, selected_hash)
    raw_services = rendered.get("services")
    assert isinstance(raw_services, dict)
    services = cast(Mapping[str, Mapping[str, Any]], raw_services)

    for service_name in T423_RUN_CONFIG_CONSUMERS:
        service = services.get(service_name)
        assert isinstance(service, dict), f"missing RunConfig consumer {service_name}"
        environment = _environment(service)
        assert environment.get("NODETRUST_RUN_CONFIG_HASH") == selected_hash
        target = environment.get("NODETRUST_RUN_CONFIG_PATH", "")
        assert Path(target).is_absolute(), (
            f"{service_name} must receive one absolute mounted RunConfig path"
        )
        capabilities = _read_only_file_capabilities(service, target)
        assert capabilities == [("bind", str(selected_path.resolve()), True)], (
            f"{service_name} did not receive the operator-selected read-only RunConfig"
        )

    for service_name, service in services.items():
        if service_name in T423_RUN_CONFIG_CONSUMERS:
            continue
        environment = _environment(service)
        assert "NODETRUST_RUN_CONFIG_PATH" not in environment
        assert "NODETRUST_RUN_CONFIG_HASH" not in environment
        assert all(
            str(mount.get("source", "")) != str(selected_path.resolve())
            for mount in _mounts(service)
        ), f"unrelated service {service_name} received the selected RunConfig"


def test_t462_model_credentials_are_exactly_role_scoped_and_have_no_legacy_fallback() -> None:
    caller_environment = _compose_environment()

    for service_name, service in _services().items():
        environment = _environment(service)
        received_credentials = environment.keys() & T462_MODEL_CREDENTIAL_KEYS
        expected_credential = T462_MODEL_ROLE_CREDENTIALS.get(service_name)
        assert received_credentials == (
            frozenset() if expected_credential is None else {expected_credential}
        ), f"{service_name} received a model credential outside its fixed role boundary"
        if expected_credential is not None:
            assert environment[expected_credential] == caller_environment[expected_credential]
        assert "OPENAI_API_KEY" not in environment
        assert "GEMINI_API_KEY" not in environment

    for credential_key in T462_MODEL_CREDENTIAL_KEYS:
        environment = _compose_environment()
        environment.pop(credential_key)
        environment.update(
            {
                "OPENAI_API_KEY": "legacy-shared-credential",
                "GEMINI_API_KEY": "legacy-shared-credential",
            }
        )
        rendered = _run(
            (
                "docker",
                "compose",
                "--file",
                str(COMPOSE_PATH),
                "config",
                "--format",
                "json",
            ),
            timeout=30,
            environment=environment,
        )

        assert rendered.returncode != 0, (
            f"Compose accepted legacy shared credentials in place of {credential_key}"
        )
        diagnostic = f"{rendered.stderr}\n{rendered.stdout}"
        assert credential_key in diagnostic


def test_t423_retained_blob_volume_has_only_source_writer_and_api_reader() -> None:
    expected_access = {"api": True, "research-worker": False}
    for service_name, service in _services().items():
        environment = _environment(service)
        mounts = [
            mount
            for mount in _mounts(service)
            if str(mount.get("source", "")) == "retained-blobs"
        ]
        if service_name not in expected_access:
            assert "NODETRUST_RETAINED_BLOB_ROOT" not in environment
            assert mounts == [], f"unrelated service {service_name} received retained bytes"
            continue
        root = environment.get("NODETRUST_RETAINED_BLOB_ROOT", "")
        assert Path(root).is_absolute()
        assert len(mounts) == 1
        assert mounts[0].get("target") == root
        assert (mounts[0].get("read_only") is True) is expected_access[service_name]


def test_t388_signer_alone_receives_its_read_only_private_key_file() -> None:
    signer = _service("claimset-signer")
    signer_environment = _environment(signer)
    assert (
        signer_environment.get("NODETRUST_SIGNING_KEY_ID")
        == _compose_environment()["NODETRUST_SIGNING_KEY_ID"]
    )
    key_target = signer_environment.get("NODETRUST_SIGNING_KEY_PATH", "")
    assert Path(key_target).is_absolute()
    key_capabilities = _read_only_file_capabilities(signer, key_target)
    assert len(key_capabilities) == 1
    _kind, source, read_only = key_capabilities[0]
    assert source and read_only

    for service_name in ("api", "planner", "research-worker", "committer", "projector"):
        service = _service(service_name)
        environment = _environment(service)
        assert "NODETRUST_SIGNING_KEY_PATH" not in environment
        assert "NODETRUST_SIGNING_KEY_ID" not in environment
        assert not any(
            _is_signer_private_key_reference(_mount_text(mount)) for mount in _mounts(service)
        )


def test_t388_networks_preserve_role_and_proxy_isolation() -> None:
    expected_networks = {
        "api": {"api-data", "postgres-data"},
        "planner": {"postgres-data"},
        "research-worker": {"source-egress"},
        "committer": {"model-allowlist-egress", "postgres-data"},
        "projector": {"graph-data", "postgres-data"},
    }
    for service_name, networks in expected_networks.items():
        assert _networks(_service(service_name)) == networks

    signer = _service("claimset-signer")
    assert signer.get("network_mode") == "none"
    assert _networks(signer) == set()
    assert not any("API_KEY" in key for key in _environment(signer))

    committer_environment = _environment(_service("committer"))
    restricted_proxy = committer_environment.get("NODETRUST_RESTRICTED_MODEL_PROXY_URL")
    assert restricted_proxy
    assert committer_environment.get("HTTP_PROXY") == restricted_proxy
    assert committer_environment.get("HTTPS_PROXY") == restricted_proxy
    assert "source-egress" not in _networks(_service("committer"))
    assert "model-upstream-egress" not in _networks(_service("committer"))
    assert "model-upstream-egress" in _networks(_service("model-egress-proxy"))


def test_t388_completed_recovery_uses_the_operator_second_medium() -> None:
    committer = _service("committer")
    committer_environment = _environment(committer)
    for untrusted_recovery_input in (
        "NODETRUST_PRIMARY_STORE_ID",
        "NODETRUST_CHECKPOINT_STORE_ID",
        "NODETRUST_CHECKPOINT_ENCRYPTION_REQUIRED",
        "NODETRUST_RECOVERY_ENCRYPTION_SECRET",
    ):
        assert untrusted_recovery_input not in committer_environment, (
            f"{untrusted_recovery_input} is not file-backed proof of recovery topology"
        )
    completed_mounts = [
        mount
        for mount in _mounts(committer)
        if str(mount.get("source", "")) == "completed-checkpoints"
    ]
    assert len(completed_mounts) == 1
    completed_mount = completed_mounts[0]
    assert completed_mount.get("read_only") is not True
    assert str(completed_mount.get("target", "")).startswith("/")

    volumes = _compose_config().get("volumes")
    assert isinstance(volumes, dict)
    completed_volume = volumes.get("completed-checkpoints")
    assert isinstance(completed_volume, dict)
    assert completed_volume.get("driver") == "local"
    driver_options = completed_volume.get("driver_opts", {})
    assert isinstance(driver_options, dict)
    assert driver_options.get("type") == "none"
    assert "bind" in str(driver_options.get("o", "")).split(",")
    device = Path(str(driver_options.get("device", "")))
    assert device.is_absolute()
    assert str(device) == _compose_environment()["NODETRUST_CHECKPOINT_MOUNT"]
    assert not device.is_relative_to(REPOSITORY_ROOT), (
        "completed recovery must not silently fall back to the primary workspace disk"
    )

    primary_sources = {"postgres-data", "retained-blobs", *T388_MAILBOX_ROUTES}
    for service_name in T388_WORKER_SERVICES:
        operational_root = _environment(_service(service_name)).get(
            "NODETRUST_OPERATIONAL_CHECKPOINT_ROOT"
        )
        if operational_root:
            primary_sources.update(
                str(mount.get("source", ""))
                for mount in _mounts_at(_service(service_name), operational_root)
            )
    assert "completed-checkpoints" not in primary_sources


@pytest.mark.parametrize("deployment_kind", ("api", "worker"))
def test_t388_prebuilt_image_contains_all_installed_entrypoints_without_implicit_build(
    deployment_kind: str,
) -> None:
    _build_locked_images()
    service_names: tuple[str, ...]
    expected_commands: tuple[str, ...]
    if deployment_kind == "api":
        service_names = ("api",)
        expected_commands = ("nodetrust-api",)
    else:
        service_names = T388_WORKER_SERVICES
        expected_commands = tuple(WORKER_COMMANDS.values())
    images = {str(_service(name).get("image", "")) for name in service_names}
    assert "" not in images and len(images) == 1
    image_name = next(iter(images))
    inspected = _inspect_existing_image(image_name)
    image_config = inspected.get("Config", {})
    assert isinstance(image_config, dict)
    image_environment = image_config.get("Env", [])
    assert isinstance(image_environment, list)
    forbidden_baked_capabilities = (
        "API_KEY",
        "CHECKPOINT_ROOT",
        "DATABASE_URL",
        "GRAPH_PASSWORD",
        "MAILBOX_ROOT",
        "SIGNING_KEY",
    )
    for assignment in image_environment:
        key = str(assignment).partition("=")[0].upper()
        assert not any(marker in key for marker in forbidden_baked_capabilities)

    program = (
        "import shutil;"
        "from importlib.metadata import entry_points;"
        f"expected={expected_commands!r};"
        "matches={name:list(entry_points(group='console_scripts',name=name)) "
        "for name in expected};"
        "assert all(len(items)==1 for items in matches.values()),matches;"
        "assert all(shutil.which(name) is not None for name in expected),expected;"
        "loaded=[items[0].load() for items in matches.values()];"
        "assert all(callable(item) for item in loaded),loaded"
    )
    _require_success(
        _run(
            (
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--read-only",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges:true",
                "--entrypoint",
                "python",
                image_name,
                "-c",
                program,
            ),
            timeout=30,
        ),
        action=f"load installed {deployment_kind} entry points from the deployed image",
    )


@pytest.mark.parametrize("service_name", T388_WORKER_SERVICES)
def test_t388_worker_deployment_preserves_the_persistent_idle_health_contract(
    service_name: str,
) -> None:
    service = _service(service_name)
    environment = _environment(service)
    assert _command(service) == (WORKER_COMMANDS[service_name],)
    assert environment.get("NODETRUST_WORKER_ROLE") == service_name
    assert environment.get("NODETRUST_WORKER_MODE") == "service", (
        "idle is a normal service state, not a one-shot process exit"
    )
    healthcheck = service.get("healthcheck", {})
    assert isinstance(healthcheck, dict)
    assert healthcheck.get("test") == [
        "CMD",
        "python",
        "/opt/nodetrust/bin/worker-healthcheck.py",
    ]
    assert healthcheck.get("interval")
    assert healthcheck.get("timeout")
    assert int(str(healthcheck.get("retries", "0"))) >= 2, (
        "deployment must tolerate repeated healthy idle observations"
    )
    assert service.get("restart") == "unless-stopped"


def test_t349_api_mounts_exact_runtime_inputs_without_giving_committer_signer_keys() -> None:
    api = _service("api")
    api_environment = _environment(api)
    api_mounts = _mounts(api)

    run_config_target = api_environment.get("NODETRUST_RUN_CONFIG_PATH")
    assert run_config_target and run_config_target.startswith("/"), (
        "the deployed API must receive one explicit RunConfig file path"
    )
    run_config_mounts = [
        mount for mount in api_mounts if str(mount.get("target", "")) == run_config_target
    ]
    assert len(run_config_mounts) == 1, (
        "NODETRUST_RUN_CONFIG_PATH must resolve to exactly one mounted file"
    )
    run_config_mount = run_config_mounts[0]
    assert run_config_mount.get("type") == "bind"
    assert run_config_mount.get("read_only") is True
    run_config_source = Path(str(run_config_mount.get("source", "")))
    assert run_config_source.is_file(), "the RunConfig mount must pin one existing host file"
    run_config_payload = json.loads(run_config_source.read_text(encoding="utf-8"))
    assert isinstance(run_config_payload, dict)
    config_hash = run_config_payload.get("config_hash")
    assert isinstance(config_hash, str) and re.fullmatch(r"[0-9a-f]{64}", config_hash), (
        "the exact mounted RunConfig must carry its canonical hash pin"
    )

    retained_blob_mounts = [
        mount
        for mount in api_mounts
        if any(marker in _mount_text(mount) for marker in ("retained", "blob"))
    ]
    assert len(retained_blob_mounts) == 1, (
        "the API must receive exactly one narrow retained-blob mount"
    )
    retained_blob_mount = retained_blob_mounts[0]
    assert retained_blob_mount.get("read_only") is True
    assert str(retained_blob_mount.get("source", ""))
    assert str(retained_blob_mount.get("target", "")).startswith("/")

    committer = _service("committer")
    committer_environment = _environment(committer)
    signer_key_environment = {
        key: value
        for key, value in committer_environment.items()
        if _is_signer_private_key_reference(f"{key}={value}")
    }
    signer_key_mounts = [
        mount
        for mount in _mounts(committer)
        if _is_signer_private_key_reference(_mount_text(mount))
    ]
    assert signer_key_environment == {}, (
        "the Committer verifies signed ClaimSets but must receive no signer private-key value"
    )
    assert signer_key_mounts == [], (
        "the Committer verifies signed ClaimSets but must receive no signer private-key mount"
    )

    checkpoint_mounts = [
        mount
        for mount in _mounts(committer)
        if any(marker in _mount_text(mount) for marker in ("checkpoint", "recovery"))
    ]
    assert len(checkpoint_mounts) == 1, (
        "the external completed-checkpoint medium must remain structurally present"
    )
    checkpoint_source = str(checkpoint_mounts[0].get("source", ""))
    assert checkpoint_source != str(retained_blob_mount.get("source", "")), (
        "retained source bytes and completed recovery checkpoints are distinct capabilities"
    )
    volumes = _compose_config().get("volumes")
    assert isinstance(volumes, dict)
    checkpoint_volume = volumes.get(checkpoint_source)
    assert isinstance(checkpoint_volume, dict)
    driver_options = checkpoint_volume.get("driver_opts", {})
    assert isinstance(driver_options, dict)
    assert (
        checkpoint_volume.get("external") is True
        or str(driver_options.get("device", ""))
        == (_compose_environment()["NODETRUST_CHECKPOINT_MOUNT"])
    )


def test_t505_api_exposes_only_the_runtime_consumed_database_dsn() -> None:
    api = _service("api")
    provisioner = _service("database-role-provisioner")
    environment = _environment(api)

    assert environment.get("NODETRUST_ROLE") == "api"
    assert "NODETRUST_API_DATABASE_URL" not in environment, (
        "the API must not receive the legacy database variable that RuntimeSettings does not consume"
    )
    assert "NODETRUST_DATABASE_URL" not in environment, (
        "the canonical API DSN is process-local after entrypoint secret consumption"
    )
    assert "NODETRUST_API_DATABASE_PASSWORD" not in environment, (
        "the API cannot accept an independent password outside the shared mounted secret"
    )
    assert _secret_names(api) == {"nodetrust_api_database_password"}
    assert "nodetrust_api_database_password" in _secret_names(provisioner)

    entrypoint = T507_RUNTIME_ENTRYPOINT_PATH.read_text(encoding="utf-8")
    assert "/run/secrets/nodetrust_api_database_password" in entrypoint
    assert "NODETRUST_DATABASE_URL" in entrypoint
    assert "postgresql://nodetrust_api:" in entrypoint


def _secret_names(service: Mapping[str, Any]) -> set[str]:
    configured = service.get("secrets", [])
    assert isinstance(configured, list), "service secrets must be an explicit list"
    names: set[str] = set()
    for secret in configured:
        if isinstance(secret, str):
            names.add(secret)
            continue
        assert isinstance(secret, Mapping), "each service secret must name its source"
        source = secret.get("source")
        assert isinstance(source, str) and source
        names.add(source)
    return names


def test_t510_api_database_dsn_derives_only_from_the_shared_mounted_secret() -> None:
    """The API and provisioner share one password source, never an environment duplicate."""
    secret_name = "nodetrust_api_database_password"
    api = _service("api")
    provisioner = _service("database-role-provisioner")
    api_environment = _environment(api)

    assert _secret_names(api) == {secret_name}
    assert secret_name in _secret_names(provisioner)
    assert "NODETRUST_DATABASE_URL" not in api_environment
    assert "NODETRUST_API_DATABASE_PASSWORD" not in api_environment
    assert not any(
        key.startswith("NODETRUST_API_DATABASE_PASSWORD") for key in api_environment
    ), "Compose must not accept an independent API database-password environment input"

    entrypoint = T507_RUNTIME_ENTRYPOINT_PATH.read_text(encoding="utf-8")
    assert "/run/secrets/nodetrust_api_database_password" in entrypoint
    assert "postgresql://nodetrust_api:" in entrypoint

    separate_password = _t507_entrypoint_result(
        "nodetrust-api", {"NODETRUST_API_DATABASE_PASSWORD": "separate-password"}
    )
    assert separate_password.returncode != 0
    assert "NODETRUST_API_DATABASE_PASSWORD is forbidden" in separate_password.stderr


def _t507_entrypoint_result(
    role_command: str,
    environment: Mapping[str, str],
) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(prefix="nodetrust-t507-") as directory:
        command_path = Path(directory) / role_command
        command_path.write_text(
            "#!/bin/sh\nprintf '%s' \"${NODETRUST_DATABASE_URL-}\"\n",
            encoding="utf-8",
        )
        command_path.chmod(0o700)
        return subprocess.run(
            ("/bin/sh", str(T507_RUNTIME_ENTRYPOINT_PATH), role_command),
            check=False,
            capture_output=True,
            env={"PATH": directory, **environment},
            text=True,
            timeout=10,
        )


def test_t507_runtime_entrypoint_accepts_only_canonical_api_dsn_and_preserves_role_maps() -> None:
    canonical_api_dsn = "postgresql://nodetrust_api:api-password@postgres:5432/nodetrust"
    api = _t507_entrypoint_result(
        "nodetrust-api", {"NODETRUST_DATABASE_URL": canonical_api_dsn}
    )
    assert api.returncode == 0, api.stderr
    assert api.stdout == canonical_api_dsn

    forbidden_api_password = _t507_entrypoint_result(
        "nodetrust-api",
        {"NODETRUST_API_DATABASE_PASSWORD": "test-only-password"},
    )
    assert forbidden_api_password.returncode != 0, (
        "an independent API database password must be refused"
    )
    assert "NODETRUST_API_DATABASE_PASSWORD is forbidden" in forbidden_api_password.stderr

    for role_command, role_key, role_dsn in (
        (
            "nodetrust-planner",
            "NODETRUST_PLANNER_DATABASE_URL",
            "postgresql://nodetrust_planner:planner-password@postgres:5432/nodetrust",
        ),
        (
            "nodetrust-committer",
            "NODETRUST_COMMITTER_DATABASE_URL",
            "postgresql://nodetrust_committer:committer-password@postgres:5432/nodetrust",
        ),
        (
            "nodetrust-projector",
            "NODETRUST_PROJECTOR_DATABASE_URL",
            "postgresql://nodetrust_projector:projector-password@postgres:5432/nodetrust",
        ),
    ):
        mapped = _t507_entrypoint_result(role_command, {role_key: role_dsn})
        assert mapped.returncode == 0, mapped.stderr
        assert mapped.stdout == role_dsn

        missing = _t507_entrypoint_result(role_command, {})
        assert missing.returncode != 0, f"{role_command} must fail closed without {role_key}"
        assert f"{role_key} is required" in missing.stderr


def test_t349_loopback_gateway_rewrites_unversioned_accepted_knowledge_routes() -> None:
    with _t349_deployed_runtime() as (gateway_origin, compose):
        profile_status, profile_payload = _gateway_json(
            gateway_origin,
            f"/api/v1/profiles/{T349_SUBJECT_ID}?" + urlencode({"as_of": T349_PROFILE_AS_OF}),
            compose=compose,
        )
        delta_status, delta_payload = _gateway_json(
            gateway_origin,
            f"/api/v1/deltas/{T349_SUBJECT_ID}?"
            + urlencode(
                {
                    "from": T349_DELTA_FROM,
                    "to": T349_DELTA_TO,
                    "temporal_view": "world",
                }
            ),
            compose=compose,
        )
        explanation_status, explanation_payload = _gateway_json(
            gateway_origin,
            f"/api/v1/facts/{T349_FACT_ID}/explanation?" + urlencode({"version": 1}),
            compose=compose,
        )
        content_status, content_payload = _gateway_json(
            gateway_origin,
            f"/api/v1/facts/{T349_FACT_ID}/versions/1/evidence/{T349_EVIDENCE_ID}/content",
            compose=compose,
        )

    assert profile_status == 200
    assert isinstance(profile_payload, dict)
    assert profile_payload["document_type"] == "PROFILE_RESULT"
    assert profile_payload["entity_ref"] == str(T349_SUBJECT_ID)
    accepted_facts = profile_payload["accepted_facts"]
    assert isinstance(accepted_facts, list) and len(accepted_facts) == 1
    assert accepted_facts[0]["fact"]["fact_id"] == str(T349_FACT_ID)
    assert accepted_facts[0]["fact"]["evidence_ids"] == [str(T349_EVIDENCE_ID)]

    assert delta_status == 200
    assert isinstance(delta_payload, dict)
    assert delta_payload["kind"] == "delta_result"
    assert delta_payload["outcome"] == "changes"
    changes = delta_payload["changes"]
    assert isinstance(changes, list) and len(changes) == 1
    assert changes[0]["cause"] == "new_evidence"
    assert changes[0]["citations"] == [
        {"fact_id": str(T349_FACT_ID), "evidence_id": str(T349_EVIDENCE_ID)}
    ]

    assert explanation_status == 409
    assert explanation_payload == {
        "detail": {
            "code": "CITATION_CHAIN_NOT_READY",
            "run_id": str(T349_RUN_ID),
            "run_state": "checkpointing",
            "verification_state": "pending",
            "next_option": "Retry after checkpoint verification completes.",
        }
    }
    assert content_status == 404
    assert content_payload == {"detail": {"code": "EVIDENCE_CONTENT_NOT_FOUND"}}


def _is_signer_private_key_reference(value: str) -> bool:
    tokens = set(re.sub(r"[^a-z0-9]+", " ", value.casefold()).split())
    return "private" in tokens and "key" in tokens and bool(tokens & {"signer", "signing"})


def _t349_overlay_disposable_trusted_networks(runtime_config: dict[str, Any]) -> None:
    networks = runtime_config.get("networks")
    services = runtime_config.get("services")
    assert isinstance(networks, dict) and isinstance(services, dict)

    for network_name, (base_subnet, disposable_subnet, peer_service, peer_address) in (
        T349_DISPOSABLE_TRUSTED_NETWORKS.items()
    ):
        network = networks.get(network_name)
        assert isinstance(network, dict), f"base Compose input is missing {network_name}"
        ipam = network.get("ipam")
        assert isinstance(ipam, dict)
        raw_config = ipam.get("config")
        assert isinstance(raw_config, list) and len(raw_config) == 1
        base_config = raw_config[0]
        assert isinstance(base_config, dict)
        assert base_config.get("subnet") == base_subnet, (
            f"base Compose {network_name} must retain its trusted fixed subnet"
        )
        network["ipam"] = {
            "config": [
                {
                    "subnet": disposable_subnet,
                    "ip_range": f"{disposable_subnet.rsplit('.', 1)[0]}.128/25",
                }
            ]
        }

        service = services.get(peer_service)
        assert isinstance(service, dict), f"base Compose input is missing {peer_service}"
        service_networks = service.get("networks")
        assert isinstance(service_networks, dict)
        peer_network = service_networks.get(network_name)
        assert isinstance(peer_network, dict)
        assert peer_network.get("ipv4_address") == f"{base_subnet.rsplit('.', 1)[0]}.2", (
            f"base Compose {peer_service} must retain its trusted fixed peer address"
        )
        peer_network["ipv4_address"] = peer_address


@contextmanager
def _t349_deployed_runtime() -> Iterator[tuple[str, tuple[str, ...]]]:
    project_name = f"nodetrust_t349_{uuid.uuid4().hex[:12]}"
    label_key = "org.nodetrust.contract-test"
    disposable_names: list[str] = []
    runtime_config = json.loads(json.dumps(_compose_config()))
    assert isinstance(runtime_config, dict)
    runtime_config["name"] = project_name
    runtime_services = runtime_config.get("services")
    assert isinstance(runtime_services, dict)
    _t349_overlay_disposable_trusted_networks(runtime_config)
    runtime_web = runtime_services.get("web")
    assert isinstance(runtime_web, dict)
    runtime_web["ports"] = ["127.0.0.1:5173:5173"]

    for section in ("volumes", "networks"):
        definitions = runtime_config.get(section, {})
        assert isinstance(definitions, dict)
        for logical_name, raw_definition in definitions.items():
            assert isinstance(raw_definition, dict)
            if raw_definition.get("external") is True or logical_name == "completed-checkpoints":
                continue
            resource_name = f"{project_name}_{logical_name}"
            disposable_names.append(resource_name)
            raw_definition["name"] = resource_name
            raw_definition["labels"] = {label_key: project_name}

    with tempfile.TemporaryDirectory(
        prefix=".nodetrust-t349-",
        dir=REPOSITORY_ROOT,
    ) as directory:
        secret_definitions = runtime_config.get("secrets", {})
        assert isinstance(secret_definitions, dict)
        for logical_name, raw_definition in secret_definitions.items():
            assert isinstance(raw_definition, dict)
            environment_name = raw_definition.pop("environment", None)
            configured_file = raw_definition.pop("file", None)
            assert (environment_name is None) != (configured_file is None), (
                "each deployed secret must have exactly one environment or file source"
            )
            if environment_name is not None:
                assert isinstance(environment_name, str)
                secret_payload = _compose_environment()[environment_name].encode("utf-8")
            else:
                source_path = Path(str(configured_file))
                assert source_path.is_file() and not source_path.is_symlink()
                secret_payload = source_path.read_bytes()
            secret_path = Path(directory) / f"{logical_name}.secret"
            secret_path.write_bytes(secret_payload)
            raw_definition["name"] = f"{project_name}_{logical_name}"
            raw_definition["file"] = str(secret_path)
        runtime_path = Path(directory) / "compose.runtime.json"
        runtime_path.write_text(json.dumps(runtime_config), encoding="utf-8")
        compose = (
            "docker",
            "compose",
            "--project-name",
            project_name,
            "--file",
            str(runtime_path),
        )
        try:
            _require_success(
                _run(
                    (*compose, "up", "--detach", "--build", "--wait", "web"),
                    timeout=300,
                ),
                action="start disposable T349 web/API/PostgreSQL runtime",
            )
            running_services = _require_success(
                _run(
                    (
                        "docker",
                        "ps",
                        "--filter",
                        f"label=com.docker.compose.project={project_name}",
                        "--format",
                        '{{.Label "com.docker.compose.service"}}',
                    ),
                    timeout=20,
                ),
                action="inspect disposable T349 services",
            ).splitlines()
            assert "committer" not in running_services, (
                "the checkpoint-writing Committer must not run in this incomplete-run scenario"
            )
            _seed_t349_database(compose)
            yield "http://127.0.0.1:5173", compose
        finally:
            _run((*compose, "down", "--volumes", "--remove-orphans", "--timeout", "5"), timeout=60)
            for resource_name in disposable_names:
                _run(("docker", "volume", "rm", "--force", resource_name), timeout=10)
                _run(("docker", "network", "rm", resource_name), timeout=10)


def _seed_t349_database(compose: Sequence[str]) -> None:
    commit_batch = json.dumps(_t349_commit_batch(), separators=(",", ":"))
    statement = (
        "SET ROLE nodetrust_committer; "
        "SELECT public.commit_claimset('" + commit_batch.replace("'", "''") + "'::jsonb);"
    )
    output = _require_success(
        _run(
            (
                *compose,
                "exec",
                "--no-TTY",
                "postgres",
                "psql",
                "--username",
                "nodetrust_bootstrap",
                "--dbname",
                "nodetrust",
                "--set",
                "ON_ERROR_STOP=1",
                "--tuples-only",
                "--no-align",
                "--command",
                statement,
            ),
            timeout=30,
        ),
        action="seed accepted knowledge through public.commit_claimset",
    )
    assert '"status": "committed"' in output


def _gateway_json(
    origin: str,
    target: str,
    *,
    compose: Sequence[str],
) -> tuple[int, object]:
    url = f"{origin}{target}"
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        response = urllib.request.urlopen(request, timeout=5)
    except urllib.error.HTTPError as error:
        response = error
    except urllib.error.URLError:
        program = (
            "const url=process.argv[1];"
            "fetch(url,{headers:{accept:'application/json'}})"
            ".then(async response=>process.stdout.write(JSON.stringify("
            "{status:response.status,body:await response.text()})))"
            ".catch(error=>{console.error(error);process.exit(1)})"
        )
        rendered = _require_success(
            _run(
                (
                    *compose,
                    "exec",
                    "--no-TTY",
                    "web",
                    "node",
                    "--eval",
                    program,
                    url,
                ),
                timeout=10,
            ),
            action=f"request deployed loopback gateway route {target}",
        )
        result = json.loads(rendered)
        assert isinstance(result, dict)
        status = result.get("status")
        body = result.get("body")
        assert isinstance(status, int) and isinstance(body, str)
        return status, _decode_json_or_raw(body)
    with response:
        payload = _decode_json_or_raw(response.read().decode("utf-8"))
        return response.status, payload


def _decode_json_or_raw(payload: str) -> object:
    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        return payload


def _t349_commit_batch() -> dict[str, Any]:
    config_hash = _t349_digest("T349 runtime config")
    semantic_digest = _t349_digest("T349 accepted OWNS claim")
    artifact_digest = _t349_digest("T349 semantic artifact")
    claimset_id = uuid.uuid5(uuid.NAMESPACE_URL, "T349 claimset")
    document_digest = f"sha256:{hashlib.sha256(T349_SOURCE_TEXT.encode()).hexdigest()}"
    start_offset = T349_SOURCE_TEXT.index(T349_QUOTE)
    end_offset = start_offset + len(T349_QUOTE)

    return {
        "signed_claimset": {
            "envelope": {
                "protected": {
                    "claimset_id": str(claimset_id),
                    "run_id": str(T349_RUN_ID),
                }
            },
            "payload": {
                "claimset_id": str(claimset_id),
                "run_id": str(T349_RUN_ID),
                "producer_config_hash": config_hash,
                "claims": [
                    {
                        "claim_id": str(T349_CLAIM_ID),
                        "subject_ref": {"kind": "resolved", "entity_id": str(T349_SUBJECT_ID)},
                        "predicate": "OWNS",
                        "object_ref": {"kind": "resolved", "entity_id": str(T349_OBJECT_ID)},
                        "qualifiers": {
                            "percentage": None,
                            "percentage_unknown_reason": T349_UNKNOWN_REASON,
                        },
                        "evidence_ids": [str(T349_EVIDENCE_ID)],
                        "extractor_provider": "mistral",
                        "extractor_version": "extractor-1",
                        "extractor_model": "mistral-large",
                        "prompt_version": "extract-1",
                        "run_id": str(T349_RUN_ID),
                        "semantic_digest": semantic_digest,
                    }
                ],
                "evidence": [
                    {
                        "evidence_id": str(T349_EVIDENCE_ID),
                        "document_version_id": str(T349_DOCUMENT_VERSION_ID),
                        "source_id": str(T349_CHECKED_SOURCE_ID),
                        "start_offset": start_offset,
                        "end_offset": end_offset,
                        "quoted_text": T349_QUOTE,
                    }
                ],
                "document_versions": [{"document_version_id": str(T349_DOCUMENT_VERSION_ID)}],
            },
        },
        "source_records": [
            _t349_source_record(T349_CHECKED_SOURCE_ID, "t349-checked-source"),
            _t349_source_record(T349_OVERDUE_SOURCE_ID, "t349-overdue-source"),
        ],
        "document_versions": [
            {
                "document_version_id": str(T349_DOCUMENT_VERSION_ID),
                "document_id": str(T349_DOCUMENT_ID),
                "source_id": str(T349_CHECKED_SOURCE_ID),
                "content_digest": document_digest,
                "blob_ref": f"blob:{document_digest}",
                "retrieval_context": {
                    "locator": "https://example.test/t349/filing",
                    "mode": "synthetic",
                },
                "published_at": "2026-07-04T08:00:00Z",
                "fetched_at": T349_RECORDED_AT,
            }
        ],
        "judged_evidence": [
            {
                "evidence_id": str(T349_EVIDENCE_ID),
                "document_version_id": str(T349_DOCUMENT_VERSION_ID),
                "start_offset": start_offset,
                "end_offset": end_offset,
                "quoted_text": T349_QUOTE,
                "entailment": {"verdict": "entailed"},
                "independence_group": "official-filing",
            }
        ],
        "decision_events": [
            {
                "decision_id": str(T349_DECISION_ID),
                "claim_id": str(T349_CLAIM_ID),
                "run_id": str(T349_RUN_ID),
                "config_hash": config_hash,
                "policy_version": "policy-1",
                "decided_at": T349_RECORDED_AT,
                "disposition": "accept",
                "reason_codes": ["authoritative_source"],
                "extractor_provider": "mistral",
                "judge_provider": "openai",
                "accepted_fact_refs": [str(T349_FACT_ID)],
            }
        ],
        "fact_projections": [
            {
                "fact_id": str(T349_FACT_ID),
                "version_no": 1,
                "subject_id": str(T349_SUBJECT_ID),
                "predicate": "OWNS",
                "object_id": str(T349_OBJECT_ID),
                "qualifiers": {
                    "percentage": None,
                    "percentage_unknown_reason": T349_UNKNOWN_REASON,
                },
                "valid_from": T349_VALID_FROM,
                "valid_to": None,
                "date_unknown_reason": None,
                "recorded_from": T349_RECORDED_AT,
                "recorded_to": None,
                "status": "accepted",
                "change_op": "create",
                "evidence_ids": [str(T349_EVIDENCE_ID)],
                "confidence": 0.91,
                "retirement_evidence_id": None,
                "policy_version": "policy-1",
                "extractor_version": "extractor-1",
                "taxonomy_version": "taxonomy-1",
                "run_id": str(T349_RUN_ID),
            }
        ],
        "follow_up_tasks": [],
        "run_state": {
            "run_id": str(T349_RUN_ID),
            "attempt_number": 1,
            "predecessor_run_id": None,
            "config_hash": config_hash,
            "code_commit": "3" * 40,
            "execution": {"mode": "synthetic"},
            "state": {
                "state": "checkpointing",
                "checkpoint_id": str(uuid.uuid5(uuid.NAMESPACE_URL, "T349 pending checkpoint")),
                "verification_state": "pending",
            },
            "semantic_projection": {
                "projection_version": "1.0.0",
                "canonicalization": "RFC8785",
                "digest_algorithm": "sha256",
                "semantic_digest": artifact_digest,
                "artifact_id": str(uuid.uuid5(uuid.NAMESPACE_URL, "T349 semantic artifact")),
            },
            "source_snapshot": {
                "snapshot_id": "t349-two-source-snapshot",
                "digest_algorithm": "sha256",
                "digest": _t349_digest("T349 source snapshot"),
            },
            "coverage": {
                "status": "complete",
                "scope_total": 2,
                "checked": 1,
                "failed": 0,
                "unresolved": 1,
                "open_questions": [T349_OPEN_QUESTION],
            },
            "started_at": T349_RECORDED_AT,
            "finished_at": None,
            "recorded_from": T349_RECORDED_AT,
            "recorded_to": None,
        },
    }


def _t349_source_record(source_id: uuid.UUID, source_key: str) -> dict[str, Any]:
    return {
        "source_id": str(source_id),
        "source_key": source_key,
        "source_version": 1,
        "name": source_key.replace("-", " ").title(),
        "kind": "filing_system",
        "eligibility": {
            "source_class": "primary",
            "producer_use": "evidence",
            "policy_version": "source-policy-1",
            "reason": "Approved public source.",
        },
        "legal": {
            "licence": {"identifier": "public-record"},
            "terms": {"url": "https://example.test/terms"},
        },
        "status": {"state": "active", "reason": None},
    }


def _t349_digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()
