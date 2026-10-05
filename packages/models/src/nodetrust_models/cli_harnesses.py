"""Explicit, non-fallback configuration for the ADR-0044 CLI roster."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

_ROSTER = frozenset({"codex", "claude-code", "opencode"})


def compile_cli_harness_configs(
    *, assignments: Sequence[Mapping[str, object]], accounting: Sequence[Mapping[str, object]]
) -> dict[str, object]:
    """Compile explicit harness identities and retain matching accounting verbatim."""
    configs: dict[str, dict[str, str]] = {}
    for assignment in assignments:
        if not isinstance(assignment, Mapping):
            raise ValueError("harness assignment must provide provider and model")
        if "fallback_provider" in assignment or "fallback_model" in assignment:
            raise ValueError("CLI harness fallback is forbidden")
        harness, provider, model = (
            assignment.get("harness"),
            assignment.get("provider"),
            assignment.get("model"),
        )
        if (
            harness not in _ROSTER
            or not isinstance(provider, str)
            or not provider
            or not isinstance(model, str)
            or not model
        ):
            raise ValueError("harness assignment requires explicit provider and model")
        harness_name = cast(str, harness)
        if harness_name in configs:
            raise ValueError("duplicate CLI harness assignment")
        configs[harness_name] = {
            "harness": harness_name,
            "provider": provider,
            "model": model,
        }
    records: list[dict[str, object]] = []
    for item in accounting:
        if not isinstance(item, Mapping):
            raise ValueError("harness accounting must be an object")
        harness = item.get("harness")
        config = configs.get(harness) if isinstance(harness, str) else None
        if (
            config is None
            or item.get("provider") != config["provider"]
            or item.get("model") != config["model"]
        ):
            raise ValueError("harness accounting must retain explicit provider and model")
        records.append(dict(item))
    return {"configurations": [configs[name] for name in sorted(configs)], "accounting": records}
