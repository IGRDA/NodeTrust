"""T156 red integration contract for EVAL-006 experiment lineage and comparison."""

from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module
from typing import Any

import pytest

_CONFIG_A = "a" * 64
_CONFIG_B = "b" * 64
_RUN_A = "11111111-1111-4111-8111-111111111111"
_RUN_B = "22222222-2222-4222-8222-222222222222"


def _registry() -> Any:
    api = import_module("nodetrust_storage")
    registry_type = getattr(api, "ExperimentRegistry", None)
    assert callable(registry_type), "EVAL-006 requires a public storage ExperimentRegistry"
    return registry_type()


def _config(config_id: str, *, research_adapter: str = "langgraph") -> dict[str, object]:
    return {
        "config_id": config_id,
        "orchestrator_adapter": "deterministic",
        "research_adapter": research_adapter,
        "model_assignment": {"researcher": "fixture-v1"},
        "source_set": ["synthetic"],
        "dataset_version": "sha256:" + "c" * 64,
        "prompt_versions": {"researcher": "v1"},
        "policy_version": "v1",
        "code_commit": "d" * 40,
        "seed": 17,
    }


def _run(run_id: str, config_id: str) -> dict[str, object]:
    return {
        "run_id": run_id,
        "config_id": config_id,
        "sim_date": "2026-09-09",
        "scenario_id": "synthetic-owner-v1",
        "mode": "synthetic",
        "source_snapshot_digest": "e" * 64,
        "recording_set_digest": "f" * 64,
        "semantic_digest": "1" * 64,
    }


def _artifacts() -> tuple[dict[str, object], ...]:
    return (
        {"kind": "claimset", "path": "artifacts/claimset.json", "sha256": "2" * 64},
        {"kind": "coverage", "path": "artifacts/coverage.json", "sha256": "3" * 64},
    )


def _build_log() -> dict[str, object]:
    return {
        "spec_id": "T156",
        "harness": "pytest",
        "model": "fixture",
        "agent_id": "test-agent",
        "commit": "4" * 40,
        "red_proof_recorded": True,
    }


def test_registry_records_immutable_run_config_artifact_and_build_log_lineage() -> None:
    registry = _registry()
    registry.record(config=_config(_CONFIG_A), run=_run(_RUN_A, _CONFIG_A), artifacts=_artifacts(), build_log=_build_log())

    lineage = registry.lineage(_RUN_A)
    assert isinstance(lineage, Mapping)
    assert lineage["config"]["config_id"] == _CONFIG_A
    assert lineage["run"]["run_id"] == _RUN_A
    assert lineage["artifacts"] == _artifacts()
    assert lineage["build_log"]["spec_id"] == "T156"
    with pytest.raises((ValueError, PermissionError), match="immutable|already"):
        registry.record(config=_config(_CONFIG_A), run=_run(_RUN_A, _CONFIG_A), artifacts=_artifacts(), build_log=_build_log())


def test_comparison_refuses_to_attribute_a_difference_when_more_than_one_axis_changed() -> None:
    registry = _registry()
    registry.record(config=_config(_CONFIG_A), run=_run(_RUN_A, _CONFIG_A), artifacts=_artifacts(), build_log=_build_log())
    changed = _config(_CONFIG_B, research_adapter="gpt-researcher")
    changed["seed"] = 18
    registry.record(config=changed, run=_run(_RUN_B, _CONFIG_B), artifacts=_artifacts(), build_log=_build_log())

    with pytest.raises(ValueError, match="more than one axis"):
        registry.compare(_RUN_A, _RUN_B)


def test_config_identity_cannot_be_reused_for_different_output_affecting_content() -> None:
    registry = _registry()
    registry.record(
        config=_config(_CONFIG_A),
        run=_run(_RUN_A, _CONFIG_A),
        artifacts=_artifacts(),
        build_log=_build_log(),
    )

    changed_config = _config(_CONFIG_A, research_adapter="gpt-researcher")
    changed_config["prompt_versions"] = {"researcher": "v2"}

    with pytest.raises(ValueError, match="config.*immutable|config.*content|config_id"):
        registry.record(
            config=changed_config,
            run=_run(_RUN_B, _CONFIG_A),
            artifacts=_artifacts(),
            build_log=_build_log(),
        )


def test_single_axis_comparison_reports_axes_metric_delta_and_fact_symmetric_difference() -> None:
    registry = _registry()
    registry.record(config=_config(_CONFIG_A), run=_run(_RUN_A, _CONFIG_A), artifacts=_artifacts(), build_log=_build_log())
    registry.record(config=_config(_CONFIG_B, research_adapter="gpt-researcher"), run=_run(_RUN_B, _CONFIG_B), artifacts=_artifacts(), build_log=_build_log())

    comparison = registry.compare(_RUN_A, _RUN_B)
    assert isinstance(comparison, Mapping)
    assert comparison["changed_axes"] == ("research_adapter",)
    assert "metric_deltas" in comparison
    assert "accepted_fact_symmetric_difference" in comparison
