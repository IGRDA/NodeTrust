"""Offline OPS-007 recovery runtime configuration contract."""

from __future__ import annotations

import importlib
from dataclasses import dataclass

import pytest

RUNTIME = importlib.import_module("nodetrust_cli.runtime")

_FORBIDDEN_LOCAL_CAPABILITIES = {
    "NODETRUST_CHECKPOINT_MOUNT",
    "NODETRUST_RECOVERY_ROOT",
    "NODETRUST_RECOVERY_KEY_REFERENCE",
    "NODETRUST_RECOVERY_EXPECTED_MEDIUM_ID",
    "GOOGLE_APPLICATION_CREDENTIALS",
}


@dataclass
class _RecordingManager:
    database_url: str
    artifact_root: str
    recovery_root: object
    options: dict[str, object]


def _gcs_environment(operation: str) -> dict[str, str]:
    environment = {
        "NODETRUST_RECOVERY_DATABASE_URL": "postgresql://recovery.invalid/nodetrust",
        "NODETRUST_GCS_RECOVERY_PROJECT": "nodetrust-recovery-20260910",
        "NODETRUST_GCS_RECOVERY_BUCKET": "nodetrust-recovery-test-eu",
        "NODETRUST_RECOVERY_GRAPH_URI": "neo4j://graph.invalid:7687",
        "NODETRUST_RECOVERY_GRAPH_USERNAME": "recovery-graph-user",
        "NODETRUST_RECOVERY_GRAPH_PASSWORD": "graph-password",
        "NODETRUST_RECOVERY_GRAPH_DATABASE": "knowledge",
        "NODETRUST_RECOVERY_GRAPH_PROJECTION": "projection",
    }
    if operation == "checkpoint":
        environment["NODETRUST_RECOVERY_ARTIFACT_ROOT"] = "/authority/retained-artifacts"
    else:
        environment["NODETRUST_RESTORE_DATABASE_URL"] = "postgresql://restore.invalid/nodetrust"
        environment["NODETRUST_RESTORE_ARTIFACT_ROOT"] = "/replacement/retained-artifacts"
    return environment


@pytest.mark.parametrize("operation", ("checkpoint", "restore"))
def test_gcs_primary_recovery_uses_adc_project_and_bucket_without_local_medium_config(
    monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    environment = _gcs_environment(operation)
    assert not _FORBIDDEN_LOCAL_CAPABILITIES & set(environment)
    adc_calls: list[tuple[str, str | None]] = []
    manager_calls: list[_RecordingManager] = []

    def fake_from_adc(bucket_name: str, *, project: str | None = None) -> object:
        adc_calls.append((bucket_name, project))
        return object()

    def fake_manager(
        database_url: str,
        artifact_root: str,
        recovery_root: object,
        **options: object,
    ) -> _RecordingManager:
        manager = _RecordingManager(database_url, artifact_root, recovery_root, dict(options))
        manager_calls.append(manager)
        return manager

    storage = RUNTIME.nodetrust_storage
    monkeypatch.setattr(
        storage.GoogleCloudStorageObjectStore,
        "from_application_default_credentials",
        fake_from_adc,
    )
    monkeypatch.setattr(storage, "RecoveryManager", fake_manager)

    runtime = RUNTIME.create_recovery_runtime(operation=operation, environment=environment)
    manager = runtime._manager()

    expected_artifact_root = environment.get(
        "NODETRUST_RECOVERY_ARTIFACT_ROOT",
        environment.get("NODETRUST_RESTORE_ARTIFACT_ROOT"),
    )
    assert adc_calls == [
        (
            "nodetrust-recovery-test-eu",
            "nodetrust-recovery-20260910",
        )
    ]
    assert manager_calls == [manager]
    assert manager.database_url == environment["NODETRUST_RECOVERY_DATABASE_URL"]
    assert manager.artifact_root == expected_artifact_root
    assert manager.recovery_root is None
    assert "gcs_recovery_store" in manager.options
    assert not _FORBIDDEN_LOCAL_CAPABILITIES & set(runtime._configuration)
