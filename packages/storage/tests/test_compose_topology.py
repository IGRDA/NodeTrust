"""Executable deployment contract for the local NodeTrust topology (OPS-005).

ARC-010 is a read-only dependency: these tests exercise process capabilities at
the deployment boundary without describing how any process is implemented.
"""

from __future__ import annotations

import functools
import importlib
import json
import os
import secrets
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any, Iterable, Mapping, cast

yaml = cast(Any, importlib.import_module("yaml"))

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
COMPOSE_FILENAMES = (
    "compose.yaml",
    "compose.yml",
    "docker-compose.yaml",
    "docker-compose.yml",
)
REQUIRED_SERVICES = {
    "postgres",
    "neo4j",
    "langfuse",
    "api",
    "web",
    "planner",
    "research-worker",
    "claimset-signer",
    "committer",
    "projector",
}
EXPECTED_PORTS = {
    "postgres": {5432},
    "neo4j": {7474, 7687},
    "langfuse": {3000},
    "api": {8000},
    "web": {5173},
}
LOOPBACK_ADDRESSES = {"127.0.0.1", "::1", "localhost"}
SELECTED_RUN_CONFIG_FILE = REPOSITORY_ROOT / "experiments/configs/m1-synthetic.json"
MODEL_ROLE_CREDENTIALS = (
    "NODETRUST_PLANNER_API_KEY",
    "NODETRUST_EXTRACTOR_API_KEY",
    "NODETRUST_JUDGE_API_KEY",
)
_ROLE_SECRET_DIRECTORY = tempfile.TemporaryDirectory(prefix="nodetrust-t020-role-secrets-")


@functools.lru_cache(maxsize=1)
def _role_secret_file_environment() -> dict[str, str]:
    root = Path(_ROLE_SECRET_DIRECTORY.name)
    environment: dict[str, str] = {}
    for role in ("API", "PLANNER", "COMMITTER", "PROJECTOR"):
        path = root / f"{role.casefold()}.password"
        path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
        path.chmod(0o600)
        environment[f"NODETRUST_{role}_DATABASE_PASSWORD_FILE"] = str(path)
    return environment


def _normalise(value: object) -> str:
    return str(value).strip().lower().replace("_", "-")


def _selected_run_config_hash() -> str:
    assert SELECTED_RUN_CONFIG_FILE.is_file() and not SELECTED_RUN_CONFIG_FILE.is_symlink(), (
        "the selected RunConfig fixture must be one regular operator file"
    )
    payload = json.loads(SELECTED_RUN_CONFIG_FILE.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    config_hash = payload.get("config_hash")
    assert isinstance(config_hash, str) and len(config_hash) == 64
    assert all(character in "0123456789abcdef" for character in config_hash)
    return config_hash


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


def _duplicate_mapping_keys(node: Any, path: tuple[str, ...] = ()) -> list[str]:
    """Inspect raw YAML nodes: parsed mappings would silently discard duplicates."""

    duplicates: list[str] = []
    if isinstance(node, yaml.MappingNode):
        first_lines: dict[str, int] = {}
        for key, value in node.value:
            if isinstance(key, yaml.ScalarNode):
                key_text = key.value
            else:
                key_text = f"<non-scalar-key-at-line-{key.start_mark.line + 1}>"
            current_path = path + (key_text,)
            first_line = first_lines.get(key_text)
            if first_line is None:
                first_lines[key_text] = key.start_mark.line + 1
            else:
                duplicates.append(
                    f"{'.'.join(current_path)} (first line {first_line}, "
                    f"duplicate line {key.start_mark.line + 1})"
                )
            duplicates.extend(_duplicate_mapping_keys(value, current_path))
    elif isinstance(node, yaml.SequenceNode):
        for index, item in enumerate(node.value):
            duplicates.extend(_duplicate_mapping_keys(item, path + (f"[{index}]",)))
    return duplicates


def _raw_compose_duplicate_keys() -> list[str]:
    compose_path = _compose_path()
    document = yaml.compose(compose_path.read_text(encoding="utf-8"))
    assert document is not None, "OPS-005 Compose definition must be a YAML document"
    return _duplicate_mapping_keys(document)


def _compose_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("OPENAI_API_KEY", None)
    environment.pop("GEMINI_API_KEY", None)
    # These values make the recovery topology inspectable without requiring a
    # real secondary disk during a contract-test run. Runtime preflight still
    # has to verify the actual identities and encryption before completion.
    environment.update(
        {
            "NODETRUST_REPLAY_CONFIG_PATH": "run-config.json",
            "NODETRUST_REPLAY_CONFIG_ROOT": ("/tmp/nodetrust-contract-replay/configs"),
            "NODETRUST_REPLAY_MAX_FILE_BYTES": "1048576",
            "NODETRUST_REPLAY_RECORDINGS_ROOT": ("/tmp/nodetrust-contract-replay/recordings"),
            "NODETRUST_REPLAY_SCENARIO_PATH": "scenario.json",
            "NODETRUST_REPLAY_SCENARIO_ROOT": ("/tmp/nodetrust-contract-replay/scenarios"),
            "NODETRUST_SIGNING_KEY_PATH": ("/tmp/nodetrust-contract-keys/claimset-signing-key.pem"),
            "NODETRUST_CHECKPOINT_MOUNT": "/Volumes/nodetrust-contract-checkpoints",
            "POSTGRES_PASSWORD": "contract-test-only",
            "NEO4J_AUTH": "neo4j/contract-test-only",
            "LANGFUSE_NEXTAUTH_SECRET": "contract-test-nextauth-secret",
            "LANGFUSE_SALT": "contract-test-langfuse-salt",
            "LANGFUSE_ENCRYPTION_KEY": "a" * 64,
            "NODETRUST_API_DATABASE_PASSWORD": "contract-test-api-password",
            "NODETRUST_PLANNER_DATABASE_PASSWORD": ("contract-test-planner-password"),
            "NODETRUST_COMMITTER_DATABASE_PASSWORD": ("contract-test-committer-password"),
            "NODETRUST_PROJECTOR_DATABASE_PASSWORD": ("contract-test-projector-password"),
            "NODETRUST_GRAPH_PASSWORD": "contract-test-graph-password",
            "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": ("https://judge-model.contract.test/v1"),
            "NODETRUST_PLANNER_API_KEY": "contract-test-planner-key",
            "NODETRUST_EXTRACTOR_API_KEY": "contract-test-extractor-key",
            "NODETRUST_JUDGE_API_KEY": "contract-test-judge-key",
            "NODETRUST_RUN_CONFIG_FILE": str(SELECTED_RUN_CONFIG_FILE),
            "NODETRUST_RUN_CONFIG_HASH": _selected_run_config_hash(),
        }
    )
    environment.update(_role_secret_file_environment())
    return environment


def _render_compose(environment: Mapping[str, str]) -> subprocess.CompletedProcess[str]:
    compose_path = _compose_path()
    try:
        return subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                str(compose_path),
                "config",
                "--format",
                "json",
            ],
            cwd=REPOSITORY_ROOT,
            env=dict(environment),
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        raise AssertionError(
            "OPS-005 topology verification requires the Docker Compose CLI"
        ) from error


@functools.lru_cache(maxsize=1)
def _compose_config() -> Mapping[str, Any]:
    completed = _render_compose(_compose_environment())

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise AssertionError(
            "OPS-005 Compose definition must render successfully; "
            f"docker compose config failed: {detail}"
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


def _services(config: Mapping[str, Any]) -> Mapping[str, Mapping[str, Any]]:
    services = config.get("services")
    if not isinstance(services, dict):
        raise AssertionError("OPS-005 Compose configuration must declare services")
    return services


def _service(services: Mapping[str, Mapping[str, Any]], name: str) -> Mapping[str, Any]:
    service = services.get(name)
    if not isinstance(service, dict):
        raise AssertionError(f"OPS-005 requires an isolated {name!r} service")
    return service


def _networks(service: Mapping[str, Any]) -> set[str]:
    configured = service.get("networks", {})
    if isinstance(configured, dict):
        return set(configured)
    if isinstance(configured, list):
        return {str(network) for network in configured}
    return set()


def _environment(service: Mapping[str, Any]) -> Mapping[str, str]:
    configured = service.get("environment", {})
    if isinstance(configured, dict):
        return {str(key): str(value) for key, value in configured.items()}
    if isinstance(configured, list):
        pairs: dict[str, str] = {}
        for item in configured:
            key, separator, value = str(item).partition("=")
            pairs[key] = value if separator else ""
        return pairs
    return {}


def _mounts(service: Mapping[str, Any]) -> list[dict[str, Any]]:
    configured = service.get("volumes", [])
    if not isinstance(configured, list):
        return []
    mounts: list[dict[str, Any]] = []
    for mount in configured:
        if isinstance(mount, dict):
            mounts.append(dict(mount))
            continue
        parts = str(mount).split(":")
        mounts.append(
            {
                "source": parts[0] if len(parts) > 1 else "",
                "target": parts[1] if len(parts) > 1 else parts[0],
                "read_only": len(parts) > 2 and "ro" in parts[2].split(","),
            }
        )
    return mounts


def _mount_text(mount: Mapping[str, Any]) -> str:
    return _normalise(f"{mount.get('source', '')} {mount.get('target', '')}")


def _mount_identifiers(mount: Mapping[str, Any]) -> set[str]:
    """Return exact normalized mount names and source/target path segments."""
    identifiers: set[str] = set()
    for field in ("source", "target"):
        value = _normalise(mount.get(field, "")).strip("/")
        if not value:
            continue
        identifiers.add(value)
        identifiers.update(segment for segment in value.split("/") if segment)
    return identifiers


def _is_mount_identity(identifier: str, token: str) -> bool:
    """Match a capability name only at a normalized name boundary."""
    forms = {token, f"{token}s"}
    return any(
        identifier == form or identifier.startswith(f"{form}-") or identifier.endswith(f"-{form}")
        for form in forms
    )


def _matching_mounts(service: Mapping[str, Any], *tokens: str) -> list[dict[str, Any]]:
    normalised_tokens = tuple(_normalise(token) for token in tokens)
    return [
        mount
        for mount in _mounts(service)
        if any(
            _is_mount_identity(identifier, token)
            for identifier in _mount_identifiers(mount)
            for token in normalised_tokens
        )
    ]


def _read_only(mount: Mapping[str, Any]) -> bool:
    return bool(mount.get("read_only", False))


def _assert_handoff(
    case: unittest.TestCase,
    service: Mapping[str, Any],
    artifact: str,
    *,
    read_only: bool,
) -> None:
    matches = _matching_mounts(service, artifact)
    case.assertEqual(
        len(matches),
        1,
        f"{artifact} must have exactly one capability-scoped mount",
    )
    case.assertEqual(
        _read_only(matches[0]),
        read_only,
        f"{artifact} mount must be {'read-only' if read_only else 'writable'}",
    )


def _port_records(service: Mapping[str, Any]) -> Iterable[tuple[str, int]]:
    configured = service.get("ports", [])
    if not isinstance(configured, list):
        return []
    records: list[tuple[str, int]] = []
    for port in configured:
        if isinstance(port, dict):
            host_ip = str(port.get("host_ip", ""))
            try:
                target = int(str(port.get("target", "")))
            except (TypeError, ValueError):
                continue
            records.append((host_ip, target))
            continue

        text = str(port)
        if text.startswith("[") and "]:" in text:
            host_ip, _, remainder = text[1:].partition("]:")
            parts = remainder.split(":")
        else:
            parts = text.split(":")
            host_ip = parts[0] if len(parts) >= 3 else ""
        try:
            target = int(parts[-1].split("/")[0])
        except (IndexError, ValueError):
            continue
        records.append((host_ip, target))
    return records


def _network_definition(config: Mapping[str, Any], network_name: str) -> Mapping[str, Any]:
    configured = config.get("networks", {})
    if not isinstance(configured, dict):
        return {}
    definition = configured.get(network_name, {})
    return definition if isinstance(definition, dict) else {}


def _volume_definition(config: Mapping[str, Any], source: str) -> Mapping[str, Any]:
    configured = config.get("volumes", {})
    if not isinstance(configured, dict):
        return {}
    direct = configured.get(source)
    if isinstance(direct, dict):
        return direct
    for definition in configured.values():
        if isinstance(definition, dict) and definition.get("name") == source:
            return definition
    return {}


class TestComposeTopology(unittest.TestCase):
    """OPS-005 deployment behavior and capability-boundary acceptance tests."""

    def test_ops_005_raw_duplicate_detector_reports_nested_and_top_level_locations(
        self,
    ) -> None:
        document = yaml.compose(
            "services:\n"
            "  langfuse:\n"
            "    environment:\n"
            "      DATABASE_URL: first\n"
            "    environment:\n"
            "      DATABASE_URL: second\n"
            "configs: {}\n"
            "configs: {}\n"
        )
        self.assertIsNotNone(document)

        self.assertEqual(
            _duplicate_mapping_keys(document),
            [
                "services.langfuse.environment (first line 3, duplicate line 5)",
                "configs (first line 7, duplicate line 8)",
            ],
        )

    def test_ops_005_raw_compose_yaml_has_no_duplicate_mapping_key_at_any_depth(
        self,
    ) -> None:
        duplicates = _raw_compose_duplicate_keys()
        self.assertEqual(
            duplicates,
            [],
            "Docker Compose rendering must not silently collapse raw YAML duplicate keys: "
            + "; ".join(duplicates),
        )

    def test_ops_005_declares_every_required_service_as_an_isolated_process(
        self,
    ) -> None:
        services = _services(_compose_config())

        self.assertEqual(
            REQUIRED_SERVICES - set(services),
            set(),
            "local topology is missing required infrastructure or isolated actor services",
        )

    def test_t465_legacy_shared_provider_keys_do_not_satisfy_role_credentials(self) -> None:
        environment = _compose_environment()
        for credential in MODEL_ROLE_CREDENTIALS:
            environment.pop(credential, None)
        environment.update(
            {
                "OPENAI_API_KEY": "legacy-openai-key",
                "GEMINI_API_KEY": "legacy-gemini-key",
            }
        )

        completed = _render_compose(environment)
        diagnostics = f"{completed.stdout}\n{completed.stderr}"
        self.assertNotEqual(
            completed.returncode,
            0,
            "legacy shared provider keys must not satisfy role-scoped model credential inputs",
        )
        for credential in MODEL_ROLE_CREDENTIALS:
            self.assertIn(
                credential,
                diagnostics,
                f"Compose must fail closed for missing {credential}, not fall back to a shared key",
            )

    def test_ops_005_stateful_service_images_are_version_pinned(self) -> None:
        services = _services(_compose_config())
        images: dict[str, str] = {}
        for service_name in ("postgres", "neo4j", "langfuse"):
            image = str(_service(services, service_name).get("image", ""))
            images[service_name] = image
            final_component = image.rsplit("/", 1)[-1]
            pinned = "@sha256:" in image or (
                ":" in final_component and not final_component.endswith(":latest")
            )
            self.assertTrue(
                pinned,
                f"{service_name} must use an explicit version tag or immutable digest",
            )

        self.assertIn(
            "pgvector",
            images["postgres"].lower(),
            "the PostgreSQL image must include the required pgvector extension",
        )

    def test_ops_005_published_ports_are_complete_and_loopback_only(self) -> None:
        services = _services(_compose_config())

        for service_name, expected_targets in EXPECTED_PORTS.items():
            records = list(_port_records(_service(services, service_name)))
            actual_targets = {target for _, target in records}
            self.assertTrue(
                expected_targets <= actual_targets,
                f"{service_name} must publish local ports {sorted(expected_targets)}",
            )
            for host_ip, target in records:
                self.assertIn(
                    host_ip,
                    LOOPBACK_ADDRESSES,
                    f"{service_name}:{target} must bind only to a loopback address",
                )

    def test_ops_005_every_service_has_a_real_healthcheck(self) -> None:
        services = _services(_compose_config())

        for service_name in REQUIRED_SERVICES:
            healthcheck = _service(services, service_name).get("healthcheck")
            self.assertIsInstance(
                healthcheck,
                dict,
                f"{service_name} must declare a healthcheck",
            )
            assert isinstance(healthcheck, dict)
            self.assertFalse(
                healthcheck.get("disable", False),
                f"{service_name} healthcheck must not be disabled",
            )
            test = healthcheck.get("test", [])
            self.assertTrue(test, f"{service_name} healthcheck must execute a probe")

    def test_ops_005_actor_network_capabilities_are_isolated(self) -> None:
        config = _compose_config()
        services = _services(config)
        postgres_networks = _networks(_service(services, "postgres"))
        neo4j_networks = _networks(_service(services, "neo4j"))
        planner_networks = _networks(_service(services, "planner"))
        research_networks = _networks(_service(services, "research-worker"))
        committer_networks = _networks(_service(services, "committer"))
        projector_networks = _networks(_service(services, "projector"))
        signer = _service(services, "claimset-signer")

        self.assertTrue(planner_networks & postgres_networks, "Planner needs its DB path")
        self.assertTrue(committer_networks & postgres_networks, "Committer needs its DB path")
        self.assertTrue(projector_networks & postgres_networks, "projector needs its DB path")
        self.assertTrue(projector_networks & neo4j_networks, "projector needs its graph path")
        self.assertTrue(research_networks, "research-worker needs a Source egress path")
        self.assertFalse(
            research_networks & postgres_networks,
            "research-worker must have no network path to PostgreSQL",
        )
        self.assertFalse(
            research_networks & neo4j_networks,
            "research-worker must have no network path to Neo4j",
        )
        self.assertFalse(
            planner_networks & research_networks,
            "Planner must not share the fetched-content network",
        )
        self.assertFalse(
            committer_networks & research_networks,
            "Committer must not share Source egress",
        )
        self.assertFalse(
            committer_networks & neo4j_networks,
            "Committer must not have a graph path",
        )
        self.assertEqual(
            signer.get("network_mode"),
            "none",
            "ClaimSet signer must have networking disabled",
        )
        self.assertFalse(_networks(signer), "ClaimSet signer must join no network")

        for network_name in postgres_networks | neo4j_networks:
            definition = _network_definition(config, network_name)
            self.assertTrue(
                definition.get("internal", False),
                f"data network {network_name!r} must be internal",
            )

        model_egress = committer_networks - postgres_networks
        self.assertTrue(model_egress, "Committer needs a separate model-allowlist egress path")
        self.assertTrue(
            any("model" in _normalise(name) for name in model_egress),
            "Committer's only external network must identify model allowlist egress",
        )
        self.assertTrue(
            any("source" in _normalise(name) for name in research_networks),
            "research-worker egress must be a distinct Source capability network",
        )

    def test_ops_005_actor_mailbox_mounts_follow_one_way_handoffs(self) -> None:
        services = _services(_compose_config())
        planner = _service(services, "planner")
        research_worker = _service(services, "research-worker")
        signer = _service(services, "claimset-signer")
        committer = _service(services, "committer")
        projector = _service(services, "projector")

        _assert_handoff(self, planner, "research-task", read_only=False)
        _assert_handoff(self, research_worker, "research-task", read_only=False)
        _assert_handoff(self, research_worker, "evidence-pack", read_only=False)
        _assert_handoff(self, research_worker, "unsigned-claimset", read_only=False)
        _assert_handoff(self, signer, "unsigned-claimset", read_only=False)
        _assert_handoff(self, signer, "signed-claimset", read_only=False)
        _assert_handoff(self, committer, "signed-claimset", read_only=False)

        forbidden_by_actor = {
            "planner": (
                planner,
                ("evidence-pack", "unsigned-claimset", "signed-claimset"),
            ),
            "research-worker": (
                research_worker,
                ("signed-claimset", "postgres", "pgdata"),
            ),
            "claimset-signer": (
                signer,
                ("research-task", "evidence-pack", "postgres", "pgdata"),
            ),
            "committer": (
                committer,
                ("research-task", "evidence-pack", "unsigned-claimset"),
            ),
            "projector": (
                projector,
                (
                    "research-task",
                    "evidence-pack",
                    "unsigned-claimset",
                    "signed-claimset",
                ),
            ),
        }
        for actor_name, (service, forbidden_tokens) in forbidden_by_actor.items():
            for token in forbidden_tokens:
                self.assertFalse(
                    _matching_mounts(service, token),
                    f"{actor_name} must not mount the {token} capability",
                )

        research_environment = " ".join(_environment(research_worker)).upper()
        forbidden_database_keys = ("DATABASE", "POSTGRES", "PGHOST", "PGUSER", "DB_URL")
        self.assertFalse(
            any(key in research_environment for key in forbidden_database_keys),
            "research-worker must receive no database credential environment",
        )
        planner_environment = _environment(planner)
        planner_role_values = [
            value for key, value in planner_environment.items() if "ROLE" in key.upper()
        ]
        self.assertTrue(
            any(
                "read" in value.lower() and "only" in value.lower() for value in planner_role_values
            ),
            "Planner must receive an explicitly read-only database role",
        )

    def test_ops_005_completed_checkpoints_mount_an_encrypted_distinct_medium(
        self,
    ) -> None:
        config = _compose_config()
        services = _services(config)
        checkpoint_mounts: list[tuple[str, dict[str, Any]]] = []
        for service_name, service in services.items():
            if isinstance(service, dict):
                checkpoint_mounts.extend(
                    (service_name, mount)
                    for mount in _mounts(service)
                    if "checkpoint" in _mount_text(mount) or "recovery" in _mount_text(mount)
                )

        writers = [item for item in checkpoint_mounts if not _read_only(item[1])]
        self.assertEqual(
            len(writers),
            1,
            "exactly one service must write the completed-run checkpoint medium",
        )
        writer_name, mount = writers[0]
        source = str(mount.get("source", ""))
        target = str(mount.get("target", ""))
        self.assertTrue(source, "checkpoint medium must be an explicit bind or named volume")
        self.assertTrue(target.startswith("/"), "checkpoint container mount must be absolute")

        volume = _volume_definition(config, source)
        bind_device = (
            str(volume.get("driver_opts", {}).get("device", ""))
            if isinstance(volume.get("driver_opts"), dict)
            else ""
        )
        self.assertTrue(
            volume.get("external", False)
            or bind_device.startswith(("/Volumes/", "/mnt/", "/media/")),
            "checkpoint storage must resolve outside Compose's primary local-volume lifecycle",
        )

        postgres_mount_sources = {
            str(item.get("source", ""))
            for item in _mounts(_service(services, "postgres"))
            if "/var/lib/postgresql" in str(item.get("target", ""))
        }
        self.assertNotIn(
            source,
            postgres_mount_sources,
            "checkpoint and PostgreSQL primary data must not share a volume",
        )

        writer_environment = _environment(_service(services, writer_name))
        caller_attestations = {
            "NODETRUST_PRIMARY_STORE_ID",
            "NODETRUST_CHECKPOINT_STORE_ID",
            "NODETRUST_CHECKPOINT_ENCRYPTION_REQUIRED",
            "NODETRUST_RECOVERY_ENCRYPTION_SECRET",
        }
        self.assertTrue(
            caller_attestations.isdisjoint(writer_environment),
            "physical identity and encryption must be host-observed, not caller-attested",
        )


if __name__ == "__main__":
    unittest.main()
