from __future__ import annotations

import importlib.util
import json
import os
import socket
import subprocess
import sys
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
COMPOSE_PATH = REPOSITORY_ROOT / "compose.yaml"
DATABASE_ROLE_SECRET_NAMES = {
    role: f"nodetrust_{role}_database_password"
    for role in ("api", "planner", "committer", "projector")
}
DATABASE_ROLE_SECRET_FILE_VARIABLES = {
    role: f"NODETRUST_{role.upper()}_DATABASE_PASSWORD_FILE"
    for role in DATABASE_ROLE_SECRET_NAMES
}
PROXY_MODULE_PATH = (
    REPOSITORY_ROOT
    / "infra"
    / "containers"
    / "model-egress-proxy"
    / "restricted_proxy.py"
)


def _compose_mapping() -> Mapping[str, Any]:
    safe_load = cast(
        Callable[[str], object],
        getattr(importlib.import_module("yaml"), "safe_load"),
    )
    document = safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    assert isinstance(document, dict), "compose.yaml must contain a mapping"
    return cast(Mapping[str, Any], document)


def _mapping(value: object, *, label: str) -> Mapping[str, Any]:
    assert isinstance(value, dict), f"{label} must be a mapping"
    return cast(Mapping[str, Any], value)


def _service_networks(service: Mapping[str, Any]) -> set[str]:
    networks = service.get("networks")
    if networks is None:
        return set()
    if isinstance(networks, dict):
        return {str(name) for name in networks}
    assert isinstance(networks, list), "service networks must be a list or mapping"
    return {str(name) for name in networks}


def _service_environment(service: Mapping[str, Any]) -> Mapping[str, str]:
    environment = service.get("environment", {})
    assert isinstance(environment, dict), "service environment must be a mapping"
    return {str(name): str(value) for name, value in environment.items()}


def _service_secrets(service: Mapping[str, Any]) -> set[str]:
    raw_secrets = service.get("secrets", [])
    assert isinstance(raw_secrets, list), "rendered service secrets must be a list"
    mounted: set[str] = set()
    for item in raw_secrets:
        if isinstance(item, str):
            mounted.add(item)
            continue
        secret = _mapping(item, label="rendered service secret")
        source = secret.get("source")
        assert isinstance(source, str) and source, (
            "rendered secret mounts need a source"
        )
        mounted.add(source)
    return mounted


def _load_restricted_proxy(
    monkeypatch: pytest.MonkeyPatch,
    *,
    allowlist: str,
) -> ModuleType:
    monkeypatch.setenv("NODETRUST_MODEL_ENDPOINT_ALLOWLIST", allowlist)
    spec = importlib.util.spec_from_file_location(
        "_nodetrust_inv_061_restricted_proxy",
        PROXY_MODULE_PATH,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _deny_without_network(
    proxy_module: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    *,
    target: str,
    credential: str,
) -> tuple[bytes, tuple[str, ...]]:
    client, proxy_side = socket.socketpair()
    attempted_network_operations: list[str] = []

    def forbidden_network_operation(name: str) -> Callable[..., object]:
        def fail(*_args: object, **_kwargs: object) -> object:
            attempted_network_operations.append(name)
            raise AssertionError(
                f"unlisted target reached the {name} seam before authorization"
            )

        return fail

    proxy_socket = cast(Any, proxy_module).socket
    for seam in (
        "getaddrinfo",
        "gethostbyname",
        "gethostbyname_ex",
        "gethostbyaddr",
        "create_connection",
        "socket",
    ):
        monkeypatch.setattr(
            proxy_socket,
            seam,
            forbidden_network_operation(seam),
        )

    request = (
        f"CONNECT {target} HTTP/1.1\r\n"
        f"Host: {target}\r\n"
        f"Proxy-Authorization: Basic {credential}\r\n"
        "\r\n"
    ).encode("ascii")
    client.settimeout(1.0)
    try:
        client.sendall(request)
        client.shutdown(socket.SHUT_WR)
        handler = cast(Any, proxy_module).RestrictedConnectHandler
        handler(proxy_side, ("127.0.0.1", 1), object())
        response = client.recv(16_384)
    finally:
        client.close()
        proxy_side.close()

    return response, tuple(attempted_network_operations)


@pytest.mark.parametrize(
    "unlisted_target",
    (
        "attacker.invalid:443",
        "judge.allowed.invalid.attacker.invalid:443",
        "203.0.113.17:443",
        "[2001:db8::17]:443",
    ),
)
def test_inv_061_unlisted_model_endpoint_is_refused_before_dns_or_connect(
    monkeypatch: pytest.MonkeyPatch,
    unlisted_target: str,
) -> None:
    proxy_module = _load_restricted_proxy(
        monkeypatch,
        allowlist="judge.allowed.invalid",
    )

    response, attempted_network_operations = _deny_without_network(
        proxy_module,
        monkeypatch,
        target=unlisted_target,
        credential="credential-that-must-not-escape",
    )

    assert response.startswith(b"HTTP/1.1 403 Forbidden")
    assert attempted_network_operations == ()


def test_inv_061_deployed_committer_has_only_restricted_proxy_external_route() -> None:
    compose = _compose_mapping()
    services = _mapping(compose.get("services"), label="compose services")
    networks = _mapping(compose.get("networks"), label="compose networks")
    committer = _mapping(services.get("committer"), label="committer service")
    proxy = _mapping(
        services.get("model-egress-proxy"),
        label="model-egress-proxy service",
    )

    committer_networks = _service_networks(committer)
    proxy_networks = _service_networks(proxy)
    shared_networks = committer_networks & proxy_networks

    assert len(shared_networks) == 1, (
        "the Committer and its restricted proxy must share exactly one bounded network"
    )
    model_network = next(iter(shared_networks))
    model_network_config = _mapping(
        networks.get(model_network),
        label=f"{model_network} network",
    )
    assert model_network_config.get("internal") is True

    direct_external_routes = {
        network_name
        for network_name in committer_networks
        if _mapping(
            networks.get(network_name),
            label=f"{network_name} network",
        ).get("internal")
        is not True
    }
    assert direct_external_routes == set()

    proxy_upstream_networks = {
        network_name
        for network_name in proxy_networks - shared_networks
        if _mapping(
            networks.get(network_name),
            label=f"{network_name} network",
        ).get("internal")
        is not True
    }
    assert len(proxy_upstream_networks) == 1, (
        "only the restricted proxy may bridge the internal model network to an "
        "upstream network"
    )

    peers = {
        service_name
        for service_name, raw_service in services.items()
        if model_network in _service_networks(
            _mapping(raw_service, label=f"{service_name} service")
        )
    }
    assert peers == {"committer", "model-egress-proxy"}


def test_inv_061_committer_boundary_excludes_source_and_web_capabilities() -> None:
    compose = _compose_mapping()
    services = _mapping(compose.get("services"), label="compose services")
    committer = _mapping(services.get("committer"), label="committer service")
    dependencies = committer.get("depends_on", {})
    if isinstance(dependencies, list):
        dependency_names = {str(name) for name in dependencies}
    else:
        dependency_names = set(
            _mapping(dependencies, label="committer dependencies")
        )

    assert not any(
        forbidden in dependency.lower()
        for dependency in dependency_names
        for forbidden in ("source", "research", "search", "browser", "web")
    )

    environment = _service_environment(committer)
    forbidden_capability_keys = {
        key
        for key in environment
        if any(
            forbidden in key.upper()
            for forbidden in ("SOURCE", "SEARCH", "BROWSER", "FETCH")
        )
    }
    assert forbidden_capability_keys == set()


def test_inv_061_proxy_allowlist_uses_exact_judge_endpoint_authorization() -> None:
    compose = _compose_mapping()
    services = _mapping(compose.get("services"), label="compose services")
    committer_environment = _service_environment(
        _mapping(services.get("committer"), label="committer service")
    )
    proxy_environment = _service_environment(
        _mapping(
            services.get("model-egress-proxy"),
            label="model-egress-proxy service",
        )
    )

    judge_endpoint_sources = {
        value
        for key, value in committer_environment.items()
        if "JUDGE" in key.upper() and "ENDPOINT" in key.upper()
    }
    assert len(judge_endpoint_sources) == 1, (
        "the Committer must declare one exact judge-endpoint authorization source"
    )
    judge_endpoint_source = next(iter(judge_endpoint_sources))
    assert judge_endpoint_source.startswith("${") and ":?" in judge_endpoint_source, (
        "the judge endpoint authorization must be supplied explicitly at deployment"
    )
    assert proxy_environment.get("NODETRUST_MODEL_ENDPOINT_ALLOWLIST") == (
        judge_endpoint_source
    ), (
        "the restricted proxy and Committer must use the same exact judge-endpoint "
        "authorization source"
    )


def test_inv_061_denial_diagnostics_redact_endpoint_and_credentials(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    endpoint_secret = "blocked-secret-endpoint.invalid:443"
    credential_secret = "proxy-credential-secret"
    proxy_module = _load_restricted_proxy(
        monkeypatch,
        allowlist="judge.allowed.invalid",
    )

    response, attempted_network_operations = _deny_without_network(
        proxy_module,
        monkeypatch,
        target=endpoint_secret,
        credential=credential_secret,
    )
    captured = capsys.readouterr()
    diagnostics = b"\n".join(
        (
            response,
            captured.out.encode("utf-8"),
            captured.err.encode("utf-8"),
        )
    )

    assert attempted_network_operations == ()
    assert endpoint_secret.encode("ascii") not in diagnostics
    assert credential_secret.encode("ascii") not in diagnostics


@pytest.mark.parametrize(
    ("malformed_endpoint", "endpoint_fragments"),
    (
        pytest.param(
            (
                "https://proxy-user:proxy-secret@judge-target.invalid"
                "\N{FULLWIDTH SOLIDUS}attacker-target.invalid"
            ),
            (
                "proxy-user",
                "proxy-secret",
                "judge-target.invalid",
                "attacker-target.invalid",
            ),
            id="credential-bearing-nfkc-invalid-authority",
        ),
        pytest.param(
            "https://judge-empty-port.invalid:/v1",
            ("judge-empty-port.invalid",),
            id="explicit-empty-port-authority",
        ),
    ),
)
def test_inv_061_malformed_allowlist_authority_fails_closed_without_leaks(
    tmp_path: Path,
    malformed_endpoint: str,
    endpoint_fragments: tuple[str, ...],
) -> None:
    network_marker = tmp_path / "network-seam-was-reached"
    child_program = """
import os
import runpy
import socket
from pathlib import Path

marker = Path(os.environ["NODETRUST_NETWORK_MARKER"])

def forbidden_network_operation(*_args: object, **_kwargs: object) -> object:
    marker.write_text("network seam reached", encoding="utf-8")
    raise RuntimeError("NETWORK_SEAM_REACHED")

for seam in (
    "getaddrinfo",
    "gethostbyname",
    "gethostbyname_ex",
    "gethostbyaddr",
    "create_connection",
    "socket",
):
    setattr(socket, seam, forbidden_network_operation)

runpy.run_path(os.environ["NODETRUST_PROXY_MODULE"], run_name="__main__")
"""
    child_environment = os.environ.copy()
    child_environment.update(
        {
            "NODETRUST_MODEL_ENDPOINT_ALLOWLIST": malformed_endpoint,
            "NODETRUST_NETWORK_MARKER": str(network_marker),
            "NODETRUST_PROXY_MODULE": str(PROXY_MODULE_PATH),
        }
    )

    completed = subprocess.run(
        [sys.executable, "-c", child_program],
        check=False,
        capture_output=True,
        env=child_environment,
        text=True,
        timeout=5,
    )
    diagnostics = f"{completed.stdout}\n{completed.stderr}"

    assert completed.returncode != 0, (
        "a malformed model endpoint authority must refuse proxy startup"
    )
    assert not network_marker.exists(), (
        "the malformed authority must be refused before any DNS or socket seam"
    )
    forbidden_diagnostics = endpoint_fragments + (
        "netloc",
        "NFKC",
        "contains invalid characters",
    )
    leaked_diagnostics = tuple(
        fragment for fragment in forbidden_diagnostics if fragment in diagnostics
    )
    assert leaked_diagnostics == (), (
        "startup diagnostics must not echo credentials, target authority text, "
        "or parser-controlled details"
    )
    assert "invalid model endpoint allowlist" in diagnostics.lower(), (
        "the refusal must report only a generic, actionable configuration error"
    )


def test_inv_061_committer_container_resolves_only_declared_internal_peers(
    tmp_path: Path,
) -> None:
    deployment_root = Path(
        os.environ.get("NODETRUST_T365_DEPLOYMENT_ROOT", str(REPOSITORY_ROOT))
    ).resolve()
    compose_path = deployment_root / "compose.yaml"
    role_secret_root = tmp_path / "database-role-secrets"
    role_secret_root.mkdir(mode=0o700)
    role_secret_paths: dict[str, Path] = {}
    for role, variable in DATABASE_ROLE_SECRET_FILE_VARIABLES.items():
        secret_path = role_secret_root / f"{role}.password"
        secret_path.write_text(uuid.uuid4().hex, encoding="utf-8")
        secret_path.chmod(0o600)
        assert secret_path.is_file() and not secret_path.is_symlink()
        role_secret_paths[variable] = secret_path

    selected_run_config = tmp_path / "selected-run-config.json"
    selected_run_config.write_text("{}\n", encoding="utf-8")
    selected_run_config.chmod(0o600)
    assert selected_run_config.is_file() and not selected_run_config.is_symlink()

    model_role_credentials = {
        "NODETRUST_PLANNER_API_KEY": "planner-api-key-for-t464",
        "NODETRUST_EXTRACTOR_API_KEY": "extractor-api-key-for-t464",
        "NODETRUST_JUDGE_API_KEY": "judge-api-key-for-t464",
    }

    docker_environment = {
        key: value
        for key, value in os.environ.items()
        if key == "PATH" or key == "HOME" or key.startswith("DOCKER_")
    }
    docker_environment.update(
        {
            "LANGFUSE_ENCRYPTION_KEY": "t365-render-only",
            "LANGFUSE_NEXTAUTH_SECRET": "t365-render-only",
            "LANGFUSE_SALT": "t365-render-only",
            "NEO4J_AUTH": "neo4j/t365-render-only",
            "NODETRUST_CHECKPOINT_ENCRYPTION_REQUIRED": "true",
            "NODETRUST_CHECKPOINT_MOUNT": "/t365-render-only-never-mounted",
            "NODETRUST_CHECKPOINT_STORE_ID": "t365-secondary",
            "NODETRUST_COMMITTER_DATABASE_PASSWORD": "t365-render-only",
            "NODETRUST_GRAPH_PASSWORD": "t365-render-only",
            "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": (
                "https://judge-model.t365.invalid/v1"
            ),
            "NODETRUST_RUN_CONFIG_FILE": str(selected_run_config),
            "NODETRUST_RUN_CONFIG_HASH": (
                "cc3d882572da9c2bc54a8705526205ebc6174ff72aa9024358912079edcd6265"
            ),
            "NODETRUST_PLANNER_DATABASE_PASSWORD": "t365-render-only",
            "NODETRUST_PRIMARY_STORE_ID": "t365-primary",
            "NODETRUST_PROJECTOR_DATABASE_PASSWORD": "t365-render-only",
            "NODETRUST_REPLAY_CONFIG_PATH": (
                "/t365-render-only/configs/run-config.json"
            ),
            "NODETRUST_REPLAY_CONFIG_ROOT": "/t365-render-only/configs",
            "NODETRUST_REPLAY_MAX_FILE_BYTES": "1048576",
            "NODETRUST_REPLAY_RECORDINGS_ROOT": "/t365-render-only/recordings",
            "NODETRUST_REPLAY_SCENARIO_PATH": (
                "/t365-render-only/scenarios/scenario.json"
            ),
            "NODETRUST_REPLAY_SCENARIO_ROOT": "/t365-render-only/scenarios",
            "NODETRUST_RECOVERY_ENCRYPTION_SECRET": "t365-render-only",
            "NODETRUST_SIGNING_KEY_PATH": (
                "/t365-render-only/claimset-signing-key.pem"
            ),
            "POSTGRES_PASSWORD": "t365-render-only",
        }
    )
    docker_environment.update(model_role_credentials)
    docker_environment.update(
        {
            variable: str(path)
            for variable, path in role_secret_paths.items()
        }
    )

    docker_version = subprocess.run(
        ["docker", "version", "--format", "{{.Server.Version}}"],
        check=False,
        capture_output=True,
        env=docker_environment,
        text=True,
        timeout=10,
    )
    assert docker_version.returncode == 0, (
        "T365 requires a reachable Docker daemon; Docker must not be skipped: "
        f"{docker_version.stderr.strip()}"
    )
    compose_version = subprocess.run(
        ["docker", "compose", "version"],
        check=False,
        capture_output=True,
        env=docker_environment,
        text=True,
        timeout=10,
    )
    assert compose_version.returncode == 0, (
        "T365 requires Docker Compose; Compose must not be skipped: "
        f"{compose_version.stderr.strip()}"
    )

    def render_compose(
        environment: Mapping[str, str],
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "docker",
                "compose",
                "--project-directory",
                str(deployment_root),
                "--file",
                str(compose_path),
                "config",
                "--format",
                "json",
            ],
            check=False,
            capture_output=True,
            env=dict(environment),
            text=True,
            timeout=20,
        )

    for missing_credential in model_role_credentials:
        legacy_only_environment = dict(docker_environment)
        legacy_only_environment.pop(missing_credential)
        legacy_only_environment.update(
            {
                "OPENAI_API_KEY": "legacy-shared-key-must-not-satisfy-a-role",
                "GEMINI_API_KEY": "legacy-shared-key-must-not-satisfy-a-role",
            }
        )
        rejected = render_compose(legacy_only_environment)
        assert rejected.returncode != 0, (
            f"a missing {missing_credential} must fail even when legacy shared "
            "provider credentials are supplied"
        )
        assert missing_credential in rejected.stderr, (
            "Compose must report the missing role-specific credential instead of "
            "falling back to a shared provider credential"
        )

    rendered = render_compose(docker_environment)
    assert rendered.returncode == 0, (
        "the Committer deployment must render before its DNS boundary is tested: "
        f"{rendered.stderr.strip()}"
    )
    deployment = _mapping(json.loads(rendered.stdout), label="rendered deployment")
    services = _mapping(deployment.get("services"), label="rendered services")
    network_specs = _mapping(
        deployment.get("networks"), label="rendered networks"
    )
    committer = _mapping(services.get("committer"), label="rendered committer")
    planner = _mapping(services.get("planner"), label="rendered planner")
    research_worker = _mapping(
        services.get("research-worker"), label="rendered research-worker"
    )
    postgres = _mapping(services.get("postgres"), label="rendered postgres")
    model_proxy = _mapping(
        services.get("model-egress-proxy"), label="rendered model-egress-proxy"
    )

    expected_model_credentials = {
        "planner": {"NODETRUST_PLANNER_API_KEY"},
        "research-worker": {"NODETRUST_EXTRACTOR_API_KEY"},
        "committer": {"NODETRUST_JUDGE_API_KEY"},
    }
    for service_name, service in {
        "planner": planner,
        "research-worker": research_worker,
        "committer": committer,
    }.items():
        service_environment = _service_environment(service)
        observed_credential_keys = set(service_environment) & set(
            model_role_credentials
        )
        assert observed_credential_keys == expected_model_credentials[service_name], (
            f"{service_name} must receive exactly its own role credential, never "
            "another role's key"
        )
        credential_name = next(iter(observed_credential_keys))
        assert service_environment[credential_name] == model_role_credentials[
            credential_name
        ]
        assert "OPENAI_API_KEY" not in service_environment
        assert "GEMINI_API_KEY" not in service_environment

    secret_definitions = _mapping(
        deployment.get("secrets"), label="rendered top-level secrets"
    )
    provisioner = _mapping(
        services.get("database-role-provisioner"),
        label="rendered database-role-provisioner",
    )
    assert provisioner.get("read_only") is True
    assert provisioner.get("restart") == "no", (
        "database role provisioning must remain a finite deployment step"
    )
    provisioner_cap_drop = provisioner.get("cap_drop", [])
    assert isinstance(provisioner_cap_drop, list)
    assert {str(item).upper() for item in provisioner_cap_drop} == {"ALL"}

    secret_consumers: dict[str, set[str]] = {
        secret_name: set()
        for secret_name in DATABASE_ROLE_SECRET_NAMES.values()
    }
    operator_paths = {str(path) for path in role_secret_paths.values()}
    for service_name, raw_service in services.items():
        service = _mapping(
            raw_service,
            label=f"rendered {service_name} service",
        )
        mounted = _service_secrets(service)
        for secret_name in secret_consumers:
            if secret_name in mounted:
                secret_consumers[secret_name].add(str(service_name))
        service_environment = _service_environment(service)
        assert not set(service_environment.values()) & operator_paths, (
            f"{service_name} must not receive an operator database-password "
            "file path through its environment"
        )

    observed_paths: set[Path] = set()
    for role, secret_name in DATABASE_ROLE_SECRET_NAMES.items():
        definition = _mapping(
            secret_definitions.get(secret_name),
            label=f"rendered secrets.{secret_name}",
        )
        assert "environment" not in definition, (
            f"{secret_name} must originate from its required operator regular file"
        )
        configured_file = definition.get("file")
        assert isinstance(configured_file, str) and configured_file
        configured_path = Path(configured_file)
        expected_path = role_secret_paths[
            DATABASE_ROLE_SECRET_FILE_VARIABLES[role]
        ]
        assert configured_path.is_file() and not configured_path.is_symlink()
        assert configured_path.samefile(expected_path)
        observed_paths.add(configured_path.resolve())
        expected_consumers = {"database-role-provisioner"}
        if role == "api":
            expected_consumers.add("api")
        assert secret_consumers[secret_name] == expected_consumers, (
            f"{secret_name} must be consumable only by its finite deployment roles, "
            "never by the Committer or an attacker-text process"
        )
    assert len(observed_paths) == len(DATABASE_ROLE_SECRET_NAMES), (
        "each runtime database role requires a distinct operator secret file"
    )

    def service_network_names(service: Mapping[str, Any]) -> set[str]:
        attached = service.get("networks", {})
        if isinstance(attached, dict):
            return {str(name) for name in attached}
        assert isinstance(attached, list), "rendered service networks must be explicit"
        return {str(name) for name in attached}

    def internal_service_network(service: Mapping[str, Any], *, label: str) -> str:
        candidates = {
            name
            for name in service_network_names(service)
            if _mapping(
                network_specs.get(name), label=f"rendered {name} network"
            ).get("internal")
            is True
        }
        assert len(candidates) == 1, (
            f"{label} must declare exactly one internal peer network"
        )
        return next(iter(candidates))

    def peer_network_attachment(
        service: Mapping[str, Any], *, network_name: str, alias: str
    ) -> dict[str, object]:
        attached = service.get("networks", {})
        assert isinstance(attached, dict), (
            "rendered peer network settings must be an explicit mapping"
        )
        raw_attachment = attached.get(network_name)
        if raw_attachment is None:
            attachment: dict[str, object] = {}
        else:
            attachment = dict(
                _mapping(
                    raw_attachment,
                    label=f"rendered {alias} attachment to {network_name}",
                )
            )
        for address_field in (
            "ipv4_address",
            "ipv6_address",
            "link_local_ips",
            "mac_address",
        ):
            attachment.pop(address_field, None)
        raw_aliases = attachment.get("aliases", [])
        assert isinstance(raw_aliases, list), (
            f"rendered {alias} network aliases must be a list"
        )
        attachment["aliases"] = sorted({str(item) for item in raw_aliases} | {alias})
        return attachment

    committer_networks = service_network_names(committer)
    postgres_network = internal_service_network(postgres, label="postgres")
    model_proxy_network = internal_service_network(
        model_proxy, label="model-egress-proxy"
    )
    assert committer_networks == {postgres_network, model_proxy_network}, (
        "the Committer must attach only to its Postgres and restricted-model-proxy "
        "internal networks"
    )
    for network_name in committer_networks:
        network = _mapping(
            network_specs.get(network_name),
            label=f"rendered {network_name} network",
        )
        assert network.get("internal") is True, (
            "the Committer fitness namespace may reproduce internal attachments only"
        )

    image = committer.get("image")
    assert isinstance(image, str) and image, (
        "the rendered Committer must name its deployment image"
    )
    assert committer.get("read_only") is True, (
        "the DNS probe must inherit the Committer's read-only root filesystem"
    )
    cap_drop = committer.get("cap_drop", [])
    security_opt = committer.get("security_opt", [])
    assert isinstance(cap_drop, list), "rendered Committer cap_drop must be a list"
    assert isinstance(security_opt, list), (
        "rendered Committer security_opt must be a list"
    )

    image_present = subprocess.run(
        ["docker", "image", "inspect", image],
        check=False,
        capture_output=True,
        env=docker_environment,
        text=True,
        timeout=10,
    )
    if image_present.returncode != 0:
        build = _mapping(
            committer.get("build"), label="rendered Committer image build"
        )
        build_context = Path(str(build.get("context")))
        if not build_context.is_absolute():
            build_context = deployment_root / build_context
        dockerfile = Path(str(build.get("dockerfile")))
        if not dockerfile.is_absolute():
            dockerfile = build_context / dockerfile
        image_build = subprocess.run(
            [
                "docker",
                "build",
                "--tag",
                image,
                "--file",
                str(dockerfile),
                str(build_context),
            ],
            check=False,
            capture_output=True,
            env=docker_environment,
            text=True,
            timeout=300,
        )
        assert image_build.returncode == 0, (
            "T365 must build the exact rendered Committer image on a clean runner: "
            f"{image_build.stderr.strip() or image_build.stdout.strip()}"
        )

    nonce = uuid.uuid4().hex[:12]
    resource_prefix = f"nodetrust-t365-{nonce}"
    project_name = f"ntt365{nonce}"
    postgres_disposable_network = f"{resource_prefix}-postgres-net"
    model_disposable_network = f"{resource_prefix}-model-net"
    postgres_target = f"{resource_prefix}-postgres"
    model_proxy_target = f"{resource_prefix}-model-proxy"
    control_target = f"{resource_prefix}-control-target"
    control_probe = f"{resource_prefix}-control-probe"
    committer_probe = f"{resource_prefix}-committer-probe"
    control_only_alias = "t365-control-only-peer"
    created_networks = [postgres_disposable_network, model_disposable_network]
    created_volumes: list[str] = []
    created_containers = [
        postgres_target,
        model_proxy_target,
        control_target,
        control_probe,
        committer_probe,
    ]

    derived_committer_keys = (
        "cap_add",
        "cap_drop",
        "dns",
        "dns_opt",
        "dns_search",
        "domainname",
        "environment",
        "extra_hosts",
        "group_add",
        "hostname",
        "image",
        "init",
        "ipc",
        "isolation",
        "network_mode",
        "networks",
        "pids_limit",
        "privileged",
        "read_only",
        "security_opt",
        "sysctls",
        "ulimits",
        "user",
        "userns_mode",
        "working_dir",
    )
    disposable_committer = {
        key: committer[key]
        for key in derived_committer_keys
        if key in committer and committer[key] is not None
    }
    assert "volumes" not in disposable_committer

    raw_committer_mounts = committer.get("volumes", [])
    assert isinstance(raw_committer_mounts, list), (
        "rendered Committer volumes must be a list"
    )
    recovery_sources: set[str] = set()
    recovery_targets: set[str] = set()
    safe_mount_targets: set[str] = set()
    disposable_mounts: list[dict[str, object]] = []
    disposable_volumes: dict[str, dict[str, object]] = {}
    for index, raw_mount in enumerate(raw_committer_mounts):
        mount = dict(
            _mapping(raw_mount, label=f"rendered Committer mount {index}")
        )
        source = str(mount.get("source", ""))
        target = str(mount.get("target", ""))
        if "checkpoint" in source.lower() or "checkpoint" in target.lower():
            recovery_sources.add(source)
            recovery_targets.add(target)
            continue
        if mount.get("read_only") is not True:
            continue
        if mount.get("type") == "volume":
            logical_volume = f"t365-safe-mount-{index}"
            disposable_volume = f"{resource_prefix}-safe-mount-{index}"
            mount["source"] = logical_volume
            disposable_volumes[logical_volume] = {"name": disposable_volume}
            created_volumes.append(disposable_volume)
        disposable_mounts.append(mount)
        safe_mount_targets.add(target)
    if disposable_mounts:
        disposable_committer["volumes"] = disposable_mounts

    def disposable_network(
        *, logical_name: str, disposable_name: str
    ) -> dict[str, object]:
        rendered_network = _mapping(
            network_specs.get(logical_name),
            label=f"rendered {logical_name} network",
        )
        copied_keys = (
            "attachable",
            "driver",
            "driver_opts",
            "enable_ipv4",
            "enable_ipv6",
            "labels",
        )
        clone: dict[str, object] = {
            key: rendered_network[key]
            for key in copied_keys
            if key in rendered_network and rendered_network[key] is not None
        }
        clone.update({"internal": True, "name": disposable_name})
        return clone

    peer_command = ["python", "-c", "import time; time.sleep(60)"]
    minimal_deployment = {
        "services": {
            "committer": disposable_committer,
            "t365-postgres-peer": {
                "container_name": postgres_target,
                "entrypoint": peer_command,
                "image": image,
                "networks": {
                    postgres_network: peer_network_attachment(
                        postgres,
                        network_name=postgres_network,
                        alias="postgres",
                    )
                },
            },
            "t365-model-proxy-peer": {
                "container_name": model_proxy_target,
                "entrypoint": peer_command,
                "image": image,
                "networks": {
                    model_proxy_network: peer_network_attachment(
                        model_proxy,
                        network_name=model_proxy_network,
                        alias="model-egress-proxy",
                    )
                },
            },
            "t365-unlisted-peer": {
                "container_name": control_target,
                "entrypoint": peer_command,
                "image": image,
                "networks": {
                    model_proxy_network: {"aliases": [control_only_alias]}
                },
            },
            "t365-control-probe": {
                "entrypoint": ["python"],
                "image": image,
                "networks": [model_proxy_network],
            },
        },
        "networks": {
            postgres_network: disposable_network(
                logical_name=postgres_network,
                disposable_name=postgres_disposable_network,
            ),
            model_proxy_network: disposable_network(
                logical_name=model_proxy_network,
                disposable_name=model_disposable_network,
            ),
        },
    }
    if disposable_volumes:
        minimal_deployment["volumes"] = disposable_volumes
    disposable_compose_path = tmp_path / "t365.compose.json"
    disposable_compose_path.write_text(
        json.dumps(minimal_deployment, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    compose = (
        "compose",
        "--project-directory",
        str(tmp_path),
        "--project-name",
        project_name,
        "--file",
        str(disposable_compose_path),
    )

    def docker(*arguments: str, timeout: int = 20) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["docker", *arguments],
            check=False,
            capture_output=True,
            env=docker_environment,
            text=True,
            timeout=timeout,
        )

    def require_success(
        completed: subprocess.CompletedProcess[str], *, action: str
    ) -> None:
        assert completed.returncode == 0, (
            f"{action} failed: {completed.stderr.strip() or completed.stdout.strip()}"
        )

    def peer_addresses(*, container_name: str, network_name: str) -> list[str]:
        inspected = docker(
            "inspect",
            "--format",
            "{{json .NetworkSettings.Networks}}",
            container_name,
        )
        require_success(inspected, action=f"inspect disposable peer {container_name}")
        attachments = _mapping(
            json.loads(inspected.stdout),
            label=f"{container_name} network attachments",
        )
        endpoint = _mapping(
            attachments.get(network_name),
            label=f"{container_name} attachment to {network_name}",
        )
        addresses = sorted(
            {
                str(endpoint[key])
                for key in ("IPAddress", "GlobalIPv6Address")
                if endpoint.get(key)
            }
        )
        assert addresses, f"{container_name} must receive an address on {network_name}"
        return addresses

    try:
        effective_config = docker(*compose, "config", "--format", "json")
        require_success(
            effective_config,
            action="render the volume-free disposable Committer deployment",
        )
        effective_deployment = _mapping(
            json.loads(effective_config.stdout), label="effective T365 deployment"
        )
        effective_services = _mapping(
            effective_deployment.get("services"),
            label="effective T365 services",
        )
        effective_committer = _mapping(
            effective_services.get("committer"),
            label="effective T365 committer",
        )
        raw_effective_mounts = effective_committer.get("volumes", [])
        assert isinstance(raw_effective_mounts, list), (
            "effective Committer mounts must be a list"
        )
        effective_mounts = [
            _mapping(item, label="effective Committer mount")
            for item in raw_effective_mounts
        ]
        assert {
            str(mount.get("target", "")) for mount in effective_mounts
        } == safe_mount_targets
        assert not any(
            str(mount.get("source", "")) in recovery_sources
            or str(mount.get("target", "")) in recovery_targets
            or "checkpoint" in str(mount.get("source", "")).lower()
            or "checkpoint" in str(mount.get("target", "")).lower()
            for mount in effective_mounts
        ), (
            "the disposable Committer must omit the recovery checkpoint mount and "
            "every same-disk substitute while retaining distinct read-only support "
            "mounts"
        )
        assert effective_committer.get("image") == image
        assert effective_committer.get("read_only") is True
        assert effective_committer.get("cap_drop", []) == cap_drop
        assert effective_committer.get("security_opt", []) == security_opt

        require_success(
            docker(
                *compose,
                "up",
                "--detach",
                "--no-deps",
                "--no-build",
                "--pull",
                "never",
                "t365-postgres-peer",
                "t365-model-proxy-peer",
                "t365-unlisted-peer",
            ),
            action="start disposable same-network DNS peers",
        )
        expected_peer_addresses = {
            "postgres": peer_addresses(
                container_name=postgres_target,
                network_name=postgres_disposable_network,
            ),
            "model-egress-proxy": peer_addresses(
                container_name=model_proxy_target,
                network_name=model_disposable_network,
            ),
        }
        disposable_committer["extra_hosts"] = [
            f"{peer_name}={address}"
            for peer_name, addresses in sorted(expected_peer_addresses.items())
            for address in addresses
        ]
        disposable_compose_path.write_text(
            json.dumps(minimal_deployment, indent=2, sort_keys=True),
            encoding="utf-8",
        )

        control_program = (
            "import socket; "
            f"socket.getaddrinfo({control_only_alias!r}, 0, type=socket.SOCK_STREAM)"
        )
        require_success(
            docker(
                *compose,
                "run",
                "--no-deps",
                "--name",
                control_probe,
                "--entrypoint",
                "python",
                "t365-control-probe",
                "-c",
                control_program,
            ),
            action="resolve the unlisted name from a control on the same network",
        )

        resolver_program = f"""
import json
import socket
import sys

failures = []
expected_peer_addresses = {json.dumps(expected_peer_addresses, sort_keys=True)}
for allowed_name, expected_addresses in expected_peer_addresses.items():
    try:
        answers = socket.getaddrinfo(allowed_name, 0, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        failures.append({{"name": allowed_name, "outcome": "did-not-resolve", "error": str(exc)}})
        continue
    resolved_addresses = sorted({{answer[4][0] for answer in answers}})
    if resolved_addresses != expected_addresses:
        failures.append({{
            "name": allowed_name,
            "outcome": "resolved-to-wrong-peer",
            "expected": expected_addresses,
            "actual": resolved_addresses,
        }})

try:
    socket.getaddrinfo({control_only_alias!r}, 0, type=socket.SOCK_STREAM)
except socket.gaierror:
    pass
else:
    failures.append({{"name": {control_only_alias!r}, "outcome": "unexpectedly-resolved"}})

print(json.dumps({{"failures": failures}}, sort_keys=True))
sys.exit(1 if failures else 0)
"""
        resolution = docker(
            *compose,
            "run",
            "--no-deps",
            "--name",
            committer_probe,
            "--entrypoint",
            "python",
            "committer",
            "-c",
            resolver_program,
        )

        probe_mounts = docker(
            "inspect", "--format", "{{json .Mounts}}", committer_probe
        )
        require_success(probe_mounts, action="inspect disposable Committer mounts")
        actual_mounts = json.loads(probe_mounts.stdout)
        assert isinstance(actual_mounts, list)
        assert {
            str(mount.get("Destination", "")) for mount in actual_mounts
        } == safe_mount_targets
        assert not any(
            str(mount.get("Name", mount.get("Source", ""))) in recovery_sources
            or str(mount.get("Destination", "")) in recovery_targets
            or "checkpoint"
            in str(mount.get("Name", mount.get("Source", ""))).lower()
            or "checkpoint" in str(mount.get("Destination", "")).lower()
            for mount in actual_mounts
        ), (
            "the DNS fitness container must not reproduce the recovery checkpoint "
            "mount or create a same-disk substitute"
        )
        assert all(mount.get("RW") is False for mount in actual_mounts), (
            "any retained support/configuration mount must remain read-only"
        )
        probe_networks = docker(
            "inspect",
            "--format",
            "{{json .NetworkSettings.Networks}}",
            committer_probe,
        )
        require_success(
            probe_networks, action="inspect disposable Committer networks"
        )
        actual_probe_networks = set(json.loads(probe_networks.stdout))
        expected_probe_networks = {
            postgres_disposable_network,
            model_disposable_network,
        }
        assert actual_probe_networks == expected_probe_networks, (
            "the resolver must reproduce exactly the rendered Committer network "
            "attachments"
        )

        assert resolution.returncode == 0, (
            "inside the Committer namespace, postgres and model-egress-proxy must "
            "resolve while a same-network control-only name must not: "
            f"{resolution.stdout.strip()} {resolution.stderr.strip()}"
        )
    finally:
        for container_name in reversed(created_containers):
            docker("rm", "--force", container_name)
        for network_name in reversed(created_networks):
            docker("network", "rm", network_name)
        for volume_name in reversed(created_volumes):
            docker("volume", "rm", volume_name)
