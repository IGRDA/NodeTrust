"""M1 RunConfig identity ratchet for the experiment-registry migration."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import nodetrust_orchestration
import pytest

_REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
_M1_CONFIGS = (
    _REPOSITORY_ROOT / "experiments/configs/m1-synthetic.json",
    _REPOSITORY_ROOT / "experiments/configs/m1-live.json",
)
_REQUIRED_MIGRATION = "0045-document-capture-identity"


@pytest.mark.parametrize("config_path", _M1_CONFIGS, ids=lambda path: path.stem)
def test_t472_m1_config_names_the_current_capture_identity_migration(config_path: Path) -> None:
    config = _load_config(config_path)
    storage = cast(Mapping[str, object], config["storage"])

    assert storage["migration_version"] == _REQUIRED_MIGRATION


@pytest.mark.parametrize("config_path", _M1_CONFIGS, ids=lambda path: path.stem)
def test_t472_m1_config_hash_matches_its_rfc8785_canonical_identity(
    config_path: Path,
) -> None:
    config = _load_config(config_path)
    declared_hash = config.pop("config_hash")
    assert isinstance(declared_hash, str)

    canonicalize = getattr(nodetrust_orchestration, "canonicalize_rfc8785", None)
    assert callable(canonicalize), "RunConfig identity requires RFC 8785 canonicalization"
    observed_hash = hashlib.sha256(canonicalize(config)).hexdigest()

    assert declared_hash == observed_hash


def _load_config(config_path: Path) -> dict[str, object]:
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    assert all(isinstance(key, str) for key in raw)
    return cast(dict[str, object], raw)
