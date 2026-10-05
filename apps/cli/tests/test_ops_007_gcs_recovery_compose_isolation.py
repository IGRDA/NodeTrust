"""T018: no Compose service ever receives GCS recovery credentials or a checkpoint bind mount.

`quickstart.md`'s own prerequisite states this design intent directly: "The trusted recovery
runtime receives external short-lived ADC; no credential is committed or placed in a
source/worker container." In practice that means the recovery CLI's GCS capabilities
(`NODETRUST_GCS_RECOVERY_PROJECT`/`NODETRUST_GCS_RECOVERY_BUCKET`/`NODETRUST_RECOVERY_*`) are
host-only environment inputs (`.env.example`'s own comment: "not injected into Compose
services") — never a Compose-declared interpolation, never a service environment entry, never
`GOOGLE_APPLICATION_CREDENTIALS`, and no checkpoint-named bind mount exists at all, since the
local-medium checkpoint volume this feature replaces was never carried into the current
`compose.yaml`.

This was already true when this test was written — there is no failing behaviour to fix. Its
job is to make that fact a locked, regression-tested invariant instead of an implicit one a
future edit could silently break.
"""

from __future__ import annotations

import re
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_GCS_RECOVERY_PATTERN = re.compile(r"NODETRUST_(GCS_)?RECOVERY_[A-Z_]+|GOOGLE_APPLICATION_CREDENTIALS")
# `NODETRUST_OPERATIONAL_CHECKPOINT_ROOT` is each worker role's own mailbox/step-resumption
# bookkeeping (`ProductionConfig.operational_checkpoint_root`) — an unrelated, legitimate
# concept. This pattern targets only a bind-mount *path component* named after the distinct
# recovery-checkpoint medium GCS replaces, never a plain environment variable name.
_CHECKPOINT_MOUNT_PATH_PATTERN = re.compile(
    r"(?:source|target)\s*:\s*\S*recovery[-_]?checkpoint\S*", re.IGNORECASE
)


def _compose_document() -> str:
    compose_files = [
        REPOSITORY_ROOT / name
        for name in ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
        if (REPOSITORY_ROOT / name).is_file()
    ]
    assert len(compose_files) == 1, "repository must expose one canonical Compose entrypoint"
    return compose_files[0].read_text(encoding="utf-8")


def test_compose_yaml_never_declares_a_gcs_recovery_credential_or_project_bucket_variable() -> None:
    document = _compose_document()

    matches = _GCS_RECOVERY_PATTERN.findall(document)

    assert not matches, (
        "compose.yaml must never declare a GCS recovery credential/project/bucket variable or "
        f"GOOGLE_APPLICATION_CREDENTIALS; found: {matches}"
    )


def test_compose_yaml_declares_no_checkpoint_named_bind_mount() -> None:
    document = _compose_document()

    assert not _CHECKPOINT_MOUNT_PATH_PATTERN.search(document), (
        "compose.yaml must not declare any recovery-checkpoint-named volume or bind mount "
        "— GCS recovery replaces the distinct local recovery medium entirely"
    )


def test_compose_dev_yaml_is_equally_free_of_gcs_recovery_and_checkpoint_footprint() -> None:
    dev_compose = REPOSITORY_ROOT / "compose.dev.yaml"
    if not dev_compose.is_file():
        return
    document = dev_compose.read_text(encoding="utf-8")

    assert not _GCS_RECOVERY_PATTERN.findall(document)
    assert not _CHECKPOINT_MOUNT_PATH_PATTERN.search(document)
