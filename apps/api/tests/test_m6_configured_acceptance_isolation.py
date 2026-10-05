"""T520 contract: the configured acceptance test must pass under its operator command."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_TARGET = "apps/api/tests/test_m6_configured_acceptance.py"


def test_configured_acceptance_succeeds_as_the_exact_isolated_operator_target() -> None:
    database_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for configured acceptance isolation")
    uv = shutil.which("uv")
    assert uv is not None, "the isolated operator command requires uv on PATH"

    environment = dict(os.environ)
    environment["NODETRUST_TEST_DATABASE_URL"] = database_url
    environment.pop("PYTEST_CURRENT_TEST", None)
    result = subprocess.run(
        [uv, "run", "--no-sync", "pytest", "-q", _TARGET],
        cwd=_REPOSITORY_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr
