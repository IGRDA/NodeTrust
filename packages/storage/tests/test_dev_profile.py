"""ADR-0062 contract: the MVP development topology is credential-free and narrow."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[3]
DEV_COMPOSE = ROOT / "compose.dev.yaml"
PRODUCTION_COMPOSE = ROOT / "compose.yaml"
_REQUIRED_PATTERN = re.compile(r"\$\{([A-Z][A-Z0-9_]*):\?")
_FORBIDDEN_TOKENS = ("MODEL", "API_KEY", "SIGNING", "RECOVERY", "CHECKPOINT")


def _render_dev() -> dict[str, Any]:
    environment = os.environ | {
        "POSTGRES_PASSWORD": "dev-profile-test-password",
        "NODETRUST_DEV_API_PASSWORD": "dev-profile-test-api-password",
    }
    completed = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(DEV_COMPOSE),
            "--profile",
            "dev",
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    result = json.loads(completed.stdout)
    assert isinstance(result, dict)
    return cast(dict[str, Any], result)


def test_dev_profile_renders_only_the_three_mvp_services_without_sensitive_capabilities() -> None:
    rendered = _render_dev()
    services = rendered["services"]
    assert set(services) == {"postgres", "api", "web"}
    serialized = json.dumps(services, sort_keys=True).upper()
    assert not any(token in serialized for token in _FORBIDDEN_TOKENS)


def test_production_required_variable_set_is_unchanged_and_dev_needs_only_local_passwords() -> None:
    production = PRODUCTION_COMPOSE.read_text(encoding="utf-8")
    required = set(_REQUIRED_PATTERN.findall(production))
    assert {
        "POSTGRES_PASSWORD",
        "NODETRUST_RUN_CONFIG_FILE",
        "NODETRUST_RUN_CONFIG_HASH",
        "NODETRUST_JUDGE_API_KEY",
    } <= required

    development = DEV_COMPOSE.read_text(encoding="utf-8")
    assert set(_REQUIRED_PATTERN.findall(development)) == {
        "POSTGRES_PASSWORD",
        "NODETRUST_DEV_API_PASSWORD",
    }
