"""OPS-007 database regression: GCS generations are opaque positive version IDs."""

from __future__ import annotations

import copy
import importlib
from typing import Any, cast

import psycopg
import pytest

JsonObject = dict[str, Any]

_gcs_transition = importlib.import_module(
    "packages.storage.tests.integration.test_ops_007_gcs_completion_transition"
)


def test_completion_accepts_large_nonsequential_immutable_gcs_generations() -> None:
    """GCS generations are opaque provider IDs, never a local sequence or count."""

    with _gcs_transition._checkpointing_scenario() as (database_url, local_checkpoint):
        checkpoint = _gcs_transition._gcs_primary_checkpoint(copy.deepcopy(local_checkpoint))
        publication = cast(JsonObject, checkpoint["cloud_publication"])
        objects = cast(list[JsonObject], publication["content_objects"])
        assert len(objects) >= 2
        for sequence, object_proof in enumerate(objects):
            object_proof["generation"] = 1_000_000_007 + (sequence * 1_000_003)
        publication["manifest_generation"] = 9_000_000_091

        try:
            _gcs_transition._complete(database_url, checkpoint)
        except psycopg.Error as error:
            pytest.fail(
                "valid opaque GCS generations must not be constrained to publication order "
                f"or object count: {error}"
            )

        assert _gcs_transition._run_state(database_url) == "completed"
