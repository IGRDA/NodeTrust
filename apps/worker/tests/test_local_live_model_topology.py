"""Local live-model topology acceptance without starting Docker."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import pytest
import yaml  # type: ignore[import-untyped]
from nodetrust_worker.runtime import RuntimeConfig, RuntimeConfigurationError

_ROOT = Path(__file__).resolve().parents[3]
# The local-live topology lives in its own file. Docker Compose interpolates every service in
# a file regardless of the selected profiles, so holding these `:?` requirements in
# `compose.dev.yaml` made every credential-free dev command fail (ADR-0062).
_COMPOSE = _ROOT / "compose.local-live.yaml"
_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
_ROLE_COMMANDS = {
    "planner": "nodetrust-planner",
    "research-worker": "nodetrust-research-worker",
    "claimset-signer": "nodetrust-claimset-signer",
    "committer": "nodetrust-committer",
    "projector": "nodetrust-projector",
}


def _services() -> Mapping[str, Mapping[str, Any]]:
    loaded: object = yaml.safe_load(_COMPOSE.read_text(encoding="utf-8"))
    assert isinstance(loaded, Mapping)
    raw_services = loaded.get("services")
    assert isinstance(raw_services, Mapping)
    return cast(Mapping[str, Mapping[str, Any]], raw_services)


def _environment(service: Mapping[str, Any]) -> Mapping[str, object]:
    environment = service.get("environment", {})
    assert isinstance(environment, Mapping)
    return cast(Mapping[str, object], environment)


def _network_names(service: Mapping[str, Any]) -> set[str]:
    networks = service.get("networks", ())
    if isinstance(networks, Mapping):
        return {str(name) for name in networks}
    assert isinstance(networks, Sequence) and not isinstance(networks, (str, bytes))
    return {str(name) for name in networks}


def _has_read_only_mount(service: Mapping[str, Any], target: str) -> bool:
    volumes = service.get("volumes", ())
    assert isinstance(volumes, Sequence) and not isinstance(volumes, (str, bytes))
    for volume in volumes:
        if isinstance(volume, str) and volume.endswith(f":{target}:ro"):
            return True
        if (
            isinstance(volume, Mapping)
            and volume.get("target") == target
            and volume.get("read_only") is True
        ):
            return True
    return False


def test_local_live_profile_declares_five_distinct_role_processes() -> None:
    services = _services()
    missing = sorted(set(_ROLE_COMMANDS) - set(services))
    assert not missing, f"local live-agent profile is missing role services: {missing}"

    for role, command in _ROLE_COMMANDS.items():
        service = services[role]
        configured_command = service.get("command")
        assert isinstance(configured_command, Sequence) and not isinstance(
            configured_command, (str, bytes)
        )
        assert command in configured_command
        assert _environment(service).get("NODETRUST_WORKER_ROLE") == role

    assert services["claimset-signer"].get("network_mode") == "none"


def test_subscription_auth_and_mistral_judge_secret_are_role_local() -> None:
    services = _services()
    assert {"research-worker", "committer"} <= set(services)
    research = services["research-worker"]
    committer = services["committer"]
    research_environment = _environment(research)
    committer_environment = _environment(committer)
    research_rendered = json.dumps(
        {
            "environment": research_environment,
            "volumes": research.get("volumes", ()),
        },
        sort_keys=True,
    ).upper()
    committer_rendered = json.dumps(
        {
            "environment": committer_environment,
            "volumes": committer.get("volumes", ()),
        },
        sort_keys=True,
    ).upper()

    assert "CODEX" in research_rendered or "CLAUDE" in research_rendered
    assert "NODETRUST_JUDGE_API_KEY" not in research_environment
    assert "MISTRAL_API_KEY" not in research_rendered
    assert "NODETRUST_JUDGE_API_KEY" in committer_environment
    assert "MISTRAL" in str(committer_environment["NODETRUST_JUDGE_API_KEY"]).upper()
    assert "CODEX" not in committer_rendered
    assert "CLAUDE" not in committer_rendered

    research_binding = research_environment.get("NODETRUST_RUNTIME_BINDING_PATH")
    committer_binding = committer_environment.get("NODETRUST_RUNTIME_BINDING_PATH")
    assert isinstance(research_binding, str) and research_binding
    assert isinstance(committer_binding, str) and committer_binding
    assert _has_read_only_mount(research, research_binding)
    assert _has_read_only_mount(committer, committer_binding)

    assert not any("DATABASE" in key.upper() for key in research_environment)
    committer_networks = _network_names(committer)
    assert not any("source" in network.casefold() for network in committer_networks)
    assert any("model" in network.casefold() for network in committer_networks)
    assert not any("SOURCE" in key.upper() for key in committer_environment)


def _role_environment(tmp_path: Path, role: str) -> dict[str, str]:
    role_root = tmp_path / role
    role_root.mkdir()
    checkpoint = role_root / "checkpoint"
    checkpoint.mkdir()
    environment = {
        "NODETRUST_WORKER_ROLE": role,
        "NODETRUST_WORKER_MODE": "once",
        "NODETRUST_ENTITY_ID": "company-under-test",
        "NODETRUST_AS_OF": "2026-09-10",
        "NODETRUST_OPERATIONAL_CHECKPOINT_ROOT": str(checkpoint),
        "NODETRUST_RUN_CONFIG_PATH": str(_ROOT / "experiments/configs/m1-synthetic.json"),
        "NODETRUST_RUN_CONFIG_HASH": _CONFIG_HASH,
    }
    if role == "research-worker":
        for route, key in (
            ("research-task", "NODETRUST_RESEARCH_TASK_MAILBOX_ROOT"),
            ("evidence-pack", "NODETRUST_EVIDENCE_PACK_MAILBOX_ROOT"),
            ("unsigned-claimset", "NODETRUST_UNSIGNED_CLAIMSET_MAILBOX_ROOT"),
        ):
            root = role_root / route
            root.mkdir()
            environment[key] = str(root)
        retained = role_root / "retained"
        retained.mkdir()
        environment.update(
            {
                "NODETRUST_RETAINED_BLOB_ROOT": str(retained),
                "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST": "https://source.example.test",
                "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST": (
                    "https://subscription.example.test"
                ),
                "NODETRUST_EXTRACTOR_API_KEY": "role-local-subscription-auth",
            }
        )
    elif role == "committer":
        signed = role_root / "signed-claimset"
        signed.mkdir()
        environment.update(
            {
                "NODETRUST_SIGNED_CLAIMSET_MAILBOX_ROOT": str(signed),
                "NODETRUST_COMMITTER_DATABASE_URL": (
                    "postgresql://nodetrust_committer@postgres/nodetrust"
                ),
                "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": "https://api.mistral.ai/v1",
                "NODETRUST_JUDGE_API_KEY": "role-local-mistral-key",
            }
        )
    else:
        raise AssertionError(f"unsupported test role: {role}")
    return environment


@pytest.mark.parametrize(
    ("role", "foreign_key", "foreign_value"),
    [
        ("research-worker", "MISTRAL_API_KEY", "must-stay-in-committer"),
        ("committer", "CODEX_HOME", "/run/secrets/codex-auth"),
        ("committer", "CLAUDE_CONFIG_DIR", "/run/secrets/claude-auth"),
    ],
)
def test_runtime_rejects_foreign_live_model_credentials(
    tmp_path: Path,
    role: str,
    foreign_key: str,
    foreign_value: str,
) -> None:
    environment = _role_environment(tmp_path, role)
    environment[foreign_key] = foreign_value

    with pytest.raises(RuntimeConfigurationError, match="forbidden"):
        RuntimeConfig.from_env(environment)


def test_research_process_has_no_database_handle_and_committer_has_judge_only_egress(
    tmp_path: Path,
) -> None:
    research_environment = _role_environment(tmp_path, "research-worker")
    research = RuntimeConfig.from_env(research_environment)
    assert research.database_url is None
    with pytest.raises(RuntimeConfigurationError, match="forbidden database capability"):
        RuntimeConfig.from_env(
            research_environment
            | {
                "NODETRUST_COMMITTER_DATABASE_URL": (
                    "postgresql://nodetrust_committer@postgres/nodetrust"
                )
            }
        )

    committer_environment = _role_environment(tmp_path, "committer")
    committer = RuntimeConfig.from_env(committer_environment)
    assert committer.egress_allowlist == ("https://api.mistral.ai/v1",)
    with pytest.raises(RuntimeConfigurationError, match="forbidden source capability"):
        RuntimeConfig.from_env(
            committer_environment
            | {"NODETRUST_SOURCE_ENDPOINT_ALLOWLIST": "https://source.example.test"}
        )
