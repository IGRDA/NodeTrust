"""OPS-007 database gate for GCS-primary recovery completion proofs.

The only external system exercised here is the fresh local PostgreSQL test database.
GCS is represented entirely by the JSON proof retained by the SECURITY DEFINER call.
"""

from __future__ import annotations

import copy
import importlib
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

import psycopg
import pytest
from psycopg.types.json import Jsonb

JsonObject = dict[str, Any]

_storage = importlib.import_module("nodetrust_storage")
_completed_fixture = importlib.import_module(
    "packages.storage.tests.integration.test_completed_run_citation_projection"
)
_read_fixture = importlib.import_module("packages.storage.tests.integration.test_m1_read_models")


def _surface() -> Any:
    required = ("commit_claimset", "get_run_status", "list_outbox_events")
    missing = [name for name in required if not callable(getattr(_storage, name, None))]
    assert not missing, "OPS-007 requires the existing public storage surface: " + ", ".join(missing)
    return _storage


@contextmanager
def _checkpointing_scenario() -> Iterator[tuple[str, JsonObject]]:
    """Reuse the established fresh-migration fixture, before completion is attempted."""

    surface = _surface()
    batch = _completed_fixture._commit_batch_with_distinct_claim_evidence()
    with _read_fixture._isolated_database(surface) as database_url:
        with _read_fixture._role_connection(database_url, "nodetrust_committer") as connection:
            receipt = surface.commit_claimset(connection, batch)
            connection.commit()
        assert receipt["status"] == "committed"
        run_envelope = cast(JsonObject, batch["run_state"])
        high_water = _completed_fixture._outbox_high_water(surface, database_url)
        yield database_url, _completed_fixture._recovery_checkpoint(run_envelope, high_water)


def _gcs_primary_checkpoint(local_checkpoint: JsonObject) -> JsonObject:
    """The approved OPS-007 GCS proof; it deliberately carries no local-medium fields."""

    checkpoint = copy.deepcopy(local_checkpoint)
    archive = cast(JsonObject, checkpoint["archive"])
    artifact_root = cast(JsonObject, checkpoint["artifact_root"])
    artifacts = cast(list[JsonObject], artifact_root["artifacts"])
    content_objects = [
        {
            "object_name": "checkpoints/ops-007/content/database.dump",
            "generation": 1,
            "sha256": archive["digest"],
            "size_bytes": archive["size_bytes"],
            "read_back_verified": True,
        }
    ]
    content_objects.extend(
        {
            "object_name": f"checkpoints/ops-007/content/artifacts/{artifact['artifact_id']}",
            "generation": sequence + 2,
            "sha256": artifact["digest"],
            "size_bytes": artifact["size_bytes"],
            "read_back_verified": True,
        }
        for sequence, artifact in enumerate(artifacts)
    )
    checkpoint["failure_domain"] = {
        "kind": "gcs_primary_recovery",
        "covered_failures": [
            "process_or_container_failure",
            "postgresql_or_colima_volume_loss",
            "primary_host_disk_loss",
        ],
        "gcs_target": {
            "project_id": "nodetrust-recovery-20260910",
            "bucket_name": "nodetrust-recovery-test-eu",
            "location": "EU",
            "public_access_prevention": True,
            "uniform_bucket_level_access": True,
            "versioning_enabled": True,
            "encryption_scheme": "google_managed",
        },
    }
    checkpoint["cloud_publication"] = {
        "content_objects": content_objects,
        "manifest_object_name": "checkpoints/ops-007/manifest.json",
        "manifest_generation": len(content_objects) + 1,
        "manifest_published_last": True,
    }
    publication = cast(JsonObject, checkpoint["publication"])
    publication["method"] = "conditional_create"
    return checkpoint


def _complete(database_url: str, checkpoint: JsonObject) -> None:
    with psycopg.connect(database_url) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        connection.execute(
            "SELECT public.complete_recovery_checkpoint(%s::jsonb)",
            (Jsonb(checkpoint),),
        )
        connection.commit()


def _run_state(database_url: str) -> str:
    with _read_fixture._role_connection(database_url, "nodetrust_api") as connection:
        status = _surface().get_run_status(connection, _read_fixture.RUN_ID)
    assert status is not None
    return cast(str, status.state)


def test_complete_recovery_checkpoint_accepts_approved_gcs_primary_proof() -> None:
    with _checkpointing_scenario() as (database_url, local_checkpoint):
        gcs_checkpoint = _gcs_primary_checkpoint(local_checkpoint)
        assert not {"primary_store", "recovery_store", "preflight"} & set(
            cast(JsonObject, gcs_checkpoint["failure_domain"])
        )
        try:
            _complete(database_url, gcs_checkpoint)
        except psycopg.Error as error:
            pytest.fail(f"valid OPS-007 GCS recovery proof was rejected by the completion gate: {error}")

        assert _run_state(database_url) == "completed"


def test_complete_recovery_checkpoint_rejects_legacy_local_only_proof_after_migration() -> None:
    with _checkpointing_scenario() as (database_url, local_checkpoint):
        rejected = False
        with psycopg.connect(database_url) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            try:
                connection.execute(
                    "SELECT public.complete_recovery_checkpoint(%s::jsonb)",
                    (Jsonb(local_checkpoint),),
                )
            except psycopg.errors.CheckViolation:
                rejected = True
            finally:
                connection.rollback()

        assert rejected, "OPS-007 must not allow legacy local-only evidence to complete a run"
        assert _run_state(database_url) == "checkpointing"
