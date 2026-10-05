"""T027/T028: one explicit opt-in, tiny synthetic live GCS recovery drill.

`quickstart.md`'s validation sequence names this drill directly: "In an opt-in isolated drill,
publish a small synthetic checkpoint. Confirm content read-back and final-manifest closure
before completion." This is that drill — deliberately gated behind its own dedicated opt-in
flag (`NODETRUST_GCS_RECOVERY_LIVE_DRILL=1`), distinct from the ordinary
`NODETRUST_GCS_RECOVERY_PROJECT`/`NODETRUST_GCS_RECOVERY_BUCKET` configuration variables, so
simply having those configured for another reason (e.g. running the CLI for real) can never
accidentally trigger a live write. Every other test in this suite proves the GCS recovery path
entirely offline (`_VersionedObjectStore`/fake buckets); this is the one place a real Google
Cloud Storage call is ever permitted, and only on explicit request.

T028 is executing this drill once against the approved bucket and retaining only non-secret
aggregate evidence under `experiments/results/` — this file is what T028 runs.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

_LIVE_DRILL_FLAG = "NODETRUST_GCS_RECOVERY_LIVE_DRILL"


def test_default_test_run_never_enables_the_live_gcs_drill() -> None:
    """The opt-in flag must not be ambient in this process's own environment by default."""

    assert os.environ.get(_LIVE_DRILL_FLAG) != "1"


@pytest.mark.integration
def test_one_tiny_synthetic_checkpoint_publishes_reads_back_and_closes_on_the_real_bucket(
    tmp_path: Path,
) -> None:
    if os.environ.get(_LIVE_DRILL_FLAG) != "1":
        pytest.skip(
            f"set {_LIVE_DRILL_FLAG}=1 (and the real NODETRUST_GCS_RECOVERY_PROJECT/"
            "NODETRUST_GCS_RECOVERY_BUCKET/ADC) to run the one live GCS drill"
        )

    project = os.environ.get("NODETRUST_GCS_RECOVERY_PROJECT", "").strip()
    bucket = os.environ.get("NODETRUST_GCS_RECOVERY_BUCKET", "").strip()
    if not project or not bucket:
        pytest.fail(
            f"{_LIVE_DRILL_FLAG}=1 requires NODETRUST_GCS_RECOVERY_PROJECT and "
            "NODETRUST_GCS_RECOVERY_BUCKET to also be set"
        )

    import nodetrust_storage

    object_store = nodetrust_storage.GoogleCloudStorageObjectStore.from_application_default_credentials(
        bucket, project=project
    )
    publisher = nodetrust_storage.GcsRecoveryPublisher(object_store)

    checkpoint_id = f"drill-{uuid.uuid4().hex}"
    checkpoint_content = tmp_path / "checkpoint"
    checkpoint_content.mkdir()
    (checkpoint_content / "database.dump").write_bytes(b"tiny-synthetic-recovery-drill-content")

    published = publisher.publish(checkpoint_content, checkpoint_id=checkpoint_id)
    assert published.manifest_published_last is True
    assert published.content_object_names

    restored_root = tmp_path / "restored"
    restored = publisher.restore(checkpoint_id, restored_root)
    assert (restored / "database.dump").read_bytes() == b"tiny-synthetic-recovery-drill-content"

    print(  # noqa: T201 -- non-secret aggregate evidence for T028's experiments/results record
        "gcs_recovery_live_drill: "
        f"bucket={bucket} checkpoint_id={checkpoint_id} "
        f"content_objects={len(published.content_object_names)} "
        f"manifest_generation={published.manifest_generation} "
        "read_back_verified=true"
    )
