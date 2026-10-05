"""PostgreSQL-backed experiment-registry persistence contract for T162."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Protocol, cast
from uuid import uuid4

import nodetrust_storage
import pytest


class _ExperimentRegistry(Protocol):
    def register_config(self, config: Mapping[str, object]) -> None: ...

    def record_run(self, run: Mapping[str, object]) -> None: ...

    def record_artifact(self, artifact: Mapping[str, object]) -> None: ...

    def record_build_log(self, build_log: Mapping[str, object]) -> None: ...

    def read_run_lineage(self, *, run_id: str) -> Mapping[str, object]: ...


class _RegistryFactory(Protocol):
    def __call__(
        self, *, database_url: str, apply_migrations: bool
    ) -> _ExperimentRegistry: ...


def test_t162_registry_lineage_survives_a_fresh_postgres_registry_instance() -> None:
    factory = _registry_factory()
    database_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if database_url is None:
        pytest.skip("requires NODETRUST_TEST_DATABASE_URL")

    config_id = "c" * 64
    run_id = str(uuid4())
    registry = factory(database_url=database_url, apply_migrations=True)
    registry.register_config(_config(config_id))
    registry.record_run(_run(run_id, config_id))
    registry.record_artifact(
        {
            "run_id": run_id,
            "kind": "score_report",
            "path": "runs/test/score-report.json",
            "sha256": "d" * 64,
        }
    )
    registry.record_build_log(
        {
            "spec_id": "T162",
            "harness": "uv-pytest",
            "model": "GPT-5",
            "agent_id": "test-agent",
            "commit": "e" * 40,
            "red_proof_recorded": True,
            "review_findings": 0,
            "rework_rate": 0.0,
            "time_to_green_seconds": 12,
        }
    )

    reopened = factory(database_url=database_url, apply_migrations=True)
    lineage = reopened.read_run_lineage(run_id=run_id)

    assert lineage["config"] == _config(config_id)
    assert lineage["run"] == _run(run_id, config_id)
    assert lineage["artifacts"] == [
        {
            "kind": "score_report",
            "path": "runs/test/score-report.json",
            "sha256": "d" * 64,
        }
    ]
    assert lineage["build_logs"] == [
        {
            "spec_id": "T162",
            "harness": "uv-pytest",
            "model": "GPT-5",
            "agent_id": "test-agent",
            "commit": "e" * 40,
            "red_proof_recorded": True,
            "review_findings": 0,
            "rework_rate": 0.0,
            "time_to_green_seconds": 12,
        }
    ]


def test_t162_registry_rejects_reusing_a_config_id_for_changed_content() -> None:
    factory = _registry_factory()
    database_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if database_url is None:
        pytest.skip("requires NODETRUST_TEST_DATABASE_URL")

    config_id = "f" * 64
    registry = factory(database_url=database_url, apply_migrations=True)
    registry.register_config(_config(config_id))

    changed = {**_config(config_id), "policy_version": "policy-v2"}
    with pytest.raises(ValueError, match="config.*content|content.*config"):
        registry.register_config(changed)


def _registry_factory() -> _RegistryFactory:
    factory = getattr(nodetrust_storage, "create_postgres_experiment_registry", None)
    assert callable(factory), "T162 requires a public PostgreSQL experiment-registry factory"
    return cast(_RegistryFactory, factory)


def _config(config_id: str) -> dict[str, object]:
    return {
        "config_id": config_id,
        "orchestrator_adapter": "orchestrator-v1",
        "research_adapter": "research-v1",
        "model_assignment": {"extractor": "provider-a/model-1"},
        "source_set": ["registry-a"],
        "dataset_version": "dataset-sha256-a",
        "prompt_versions": {"extractor": "prompt-v1"},
        "policy_version": "policy-v1",
        "code_commit": "a" * 40,
        "seed": 1,
    }


def _run(run_id: str, config_id: str) -> dict[str, object]:
    return {
        "run_id": run_id,
        "config_id": config_id,
        "sim_date": "2026-09-09",
        "scenario_id": "00000000-0000-4000-8000-000000000162",
        "mode": "synthetic",
        "recorded_from": "2026-09-09T00:00:00Z",
        "recorded_to": "2026-09-09T00:01:00Z",
        "status": "completed",
        "trace_id": "trace-t162",
        "replay_of_run_id": None,
        "source_snapshot_digest": "b" * 64,
        "recording_set_digest": "c" * 64,
        "semantic_digest": "d" * 64,
    }
