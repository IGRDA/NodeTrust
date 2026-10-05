"""CTR-015 ratchet for nominal worker fixtures using the synthetic M1 RunConfig."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SYNTHETIC_RUN_CONFIG = REPOSITORY_ROOT / "experiments/configs/m1-synthetic.json"
NOMINAL_FIXTURE_CONSTANTS = {
    "test_m1_runtime_composition.py": ("_RUN_CONFIG_HASH", "_MODEL_RUN_CONFIG_HASH"),
    "test_inv_061_proxy_runtime_config.py": ("RUN_CONFIG_HASH", "MODEL_RUN_CONFIG_HASH"),
    "test_runtime_credentials.py": ("_RUN_CONFIG_HASH", "_MODEL_RUN_CONFIG_HASH"),
}


def _canonical_synthetic_config_hash() -> str:
    payload = json.loads(SYNTHETIC_RUN_CONFIG.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    normalized = copy.deepcopy(payload)
    source_policy = normalized["source_policy"]
    assert isinstance(source_policy, dict)
    adapters = source_policy["adapters"]
    denied_adapters = source_policy["denied_adapters"]
    assert isinstance(adapters, list) and isinstance(denied_adapters, list)
    adapters.sort(key=lambda item: item["adapter"])
    denied_adapters.sort()
    model_assignments = normalized["model_assignments"]
    assert isinstance(model_assignments, list)
    model_assignments.sort(key=lambda item: item["role"])
    semaphores = normalized["semaphores"]
    assert isinstance(semaphores, dict)
    per_source = semaphores["per_source"]
    assert isinstance(per_source, list)
    per_source.sort(key=lambda item: item["adapter"])
    scope = normalized["scope"]
    assert isinstance(scope, dict)
    for key in ("feature_ids", "query_classes"):
        values = scope[key]
        assert isinstance(values, list)
        values.sort()
    projection = {
        key: normalized[key]
        for key in (
            "schema_version",
            "canonicalization_version",
            "software",
            "world_clock",
            "source_policy",
            "model_assignments",
            "extraction_policy",
            "resolution_policy",
            "adjudication_policy",
            "budgets",
            "semaphores",
            "orchestration",
            "storage",
            "recording",
            "scope",
        )
    }
    canonical = json.dumps(projection, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _module_string_constants(path: Path) -> dict[str, str]:
    document = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    constants: dict[str, str] = {}
    for statement in document.body:
        if (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and isinstance(statement.value, ast.Constant)
            and isinstance(statement.value.value, str)
        ):
            constants[statement.targets[0].id] = statement.value.value
    return constants


@pytest.mark.parametrize("file_name,names", NOMINAL_FIXTURE_CONSTANTS.items())
def test_nominal_m1_synthetic_fixture_hashes_match_the_derived_canonical_identity(
    file_name: str,
    names: tuple[str, str],
) -> None:
    canonical_hash = _canonical_synthetic_config_hash()
    payload = json.loads(SYNTHETIC_RUN_CONFIG.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    assert payload.get("config_hash") == canonical_hash

    constants = _module_string_constants(REPOSITORY_ROOT / "apps/worker/tests" / file_name)
    for name in names:
        assert constants.get(name) == canonical_hash, (
            f"nominal fixture {file_name}:{name} must pin the canonical m1-synthetic RunConfig"
        )
