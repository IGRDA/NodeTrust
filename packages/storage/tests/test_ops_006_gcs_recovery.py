"""OPS-006 contract tests for a private GCS recovery publisher.

These tests use an injected in-memory object store.  They must never authenticate to,
create, or upload to Google Cloud.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import nodetrust_storage as storage
import pytest


@dataclass(frozen=True)
class _BucketMetadata:
    name: str = "nodetrust-recovery-test-eu"
    location: str = "EU"
    public_access_prevention: bool = True
    uniform_bucket_level_access: bool = True
    versioning_enabled: bool = True


class _ConditionalCreateFailed(Exception):
    """The requested immutable object name is already occupied."""


@dataclass
class _FakeGcsObjectStore:
    """A deliberately tiny offline GCS double for the public object-store port."""

    metadata: _BucketMetadata = field(default_factory=_BucketMetadata)
    corrupt_reads_for: set[str] = field(default_factory=set)
    existing_names: set[str] = field(default_factory=set)
    objects: dict[str, bytes] = field(default_factory=dict)
    calls: list[tuple[str, str]] = field(default_factory=list)

    def bucket_metadata(self) -> _BucketMetadata:
        self.calls.append(("bucket_metadata", ""))
        return self.metadata

    def create_if_absent(self, object_name: str, content: bytes) -> None:
        self.calls.append(("create_if_absent", object_name))
        if object_name in self.existing_names or object_name in self.objects:
            raise _ConditionalCreateFailed(object_name)
        self.objects[object_name] = content

    def read_bytes(self, object_name: str) -> bytes:
        self.calls.append(("read_bytes", object_name))
        content = self.objects[object_name]
        if object_name in self.corrupt_reads_for:
            return content + b"corrupt"
        return content


def _public_api() -> tuple[type[Any], type[Any], type[Any]]:
    """Require public exports without making a missing symbol an import error."""

    required = ("GcsBucketMetadata", "GcsObjectStore", "GcsRecoveryPublisher")
    missing = [name for name in required if not hasattr(storage, name)]
    assert not missing, (
        "OPS-006 requires nodetrust_storage to publicly export "
        + ", ".join(required)
        + "; missing: "
        + ", ".join(missing)
    )
    return tuple(getattr(storage, name) for name in required)


def _checkpoint_tree(root: Path) -> Path:
    content = root / "checkpoint-content"
    (content / "artifacts").mkdir(parents=True)
    (content / "archive.dump").write_bytes(b"postgres-custom-format")
    (content / "artifacts" / "evidence.json").write_bytes(b'{"evidence":"retained"}')
    return content


def _publisher(client: _FakeGcsObjectStore) -> Any:
    _bucket_metadata, _object_store, publisher_type = _public_api()
    return publisher_type(client)


def _manifest_name(checkpoint_id: str) -> str:
    return f"checkpoints/{checkpoint_id}/manifest.json"


def _content_name(checkpoint_id: str, relative_path: str) -> str:
    return f"checkpoints/{checkpoint_id}/content/{relative_path}"


def test_gcs_recovery_publisher_exports_typed_injected_object_store_contract() -> None:
    """The GCS dependency is an injected port, never an ambient cloud client."""

    bucket_metadata_type, object_store_type, publisher_type = _public_api()

    metadata = bucket_metadata_type(
        name="nodetrust-recovery-test-eu",
        location="EU",
        public_access_prevention=True,
        uniform_bucket_level_access=True,
        versioning_enabled=True,
    )
    assert metadata.location == "EU"
    assert publisher_type is not None
    # The fake documents the only object-store operations the publisher needs.
    assert object_store_type is not None


@pytest.mark.parametrize(
    ("metadata", "expected_reason"),
    [
        (_BucketMetadata(location="us"), "EU multi-region"),
        (_BucketMetadata(public_access_prevention=False), "public access prevention"),
        (_BucketMetadata(uniform_bucket_level_access=False), "uniform bucket-level access"),
        (_BucketMetadata(versioning_enabled=False), "object versioning"),
    ],
)
def test_rejects_bucket_that_cannot_be_the_approved_private_eu_recovery_target(
    tmp_path: Path, metadata: _BucketMetadata, expected_reason: str
) -> None:
    client = _FakeGcsObjectStore(metadata=metadata)

    with pytest.raises(ValueError, match=expected_reason):
        _publisher(client).publish(_checkpoint_tree(tmp_path), checkpoint_id="checkpoint-001")

    assert client.calls == [("bucket_metadata", "")]
    assert client.objects == {}


def test_publishes_verified_regular_files_then_manifest_strictly_last(tmp_path: Path) -> None:
    checkpoint_id = "checkpoint-001"
    client = _FakeGcsObjectStore()
    content = _checkpoint_tree(tmp_path)

    result = _publisher(client).publish(content, checkpoint_id=checkpoint_id)

    archive_name = _content_name(checkpoint_id, "archive.dump")
    evidence_name = _content_name(checkpoint_id, "artifacts/evidence.json")
    manifest_name = _manifest_name(checkpoint_id)
    assert set(client.objects) == {archive_name, evidence_name, manifest_name}

    create_names = [name for operation, name in client.calls if operation == "create_if_absent"]
    assert create_names[-1] == manifest_name
    assert set(create_names[:-1]) == {archive_name, evidence_name}
    assert all(
        ("read_bytes", object_name) in client.calls
        for object_name in (archive_name, evidence_name)
    )
    assert not any(operation in {"delete", "overwrite", "replace"} for operation, _ in client.calls)

    manifest = json.loads(client.objects[manifest_name])
    assert manifest["checkpoint_id"] == checkpoint_id
    assert manifest["contents"] == [
        {
            "object_name": archive_name,
            "sha256": hashlib.sha256(b"postgres-custom-format").hexdigest(),
            "size_bytes": len(b"postgres-custom-format"),
        },
        {
            "object_name": evidence_name,
            "sha256": hashlib.sha256(b'{"evidence":"retained"}').hexdigest(),
            "size_bytes": len(b'{"evidence":"retained"}'),
        },
    ]
    assert result is not None


def test_readback_digest_or_size_failure_never_publishes_manifest(tmp_path: Path) -> None:
    checkpoint_id = "checkpoint-001"
    archive_name = _content_name(checkpoint_id, "archive.dump")
    client = _FakeGcsObjectStore(corrupt_reads_for={archive_name})

    with pytest.raises(ValueError, match="read-back.*(digest|size)|(?:digest|size).*read-back"):
        _publisher(client).publish(_checkpoint_tree(tmp_path), checkpoint_id=checkpoint_id)

    assert _manifest_name(checkpoint_id) not in client.objects
    assert ("read_bytes", archive_name) in client.calls
    assert not any(operation in {"delete", "overwrite", "replace"} for operation, _ in client.calls)


def test_existing_immutable_object_is_never_overwritten_or_replaced_with_manifest(
    tmp_path: Path,
) -> None:
    checkpoint_id = "checkpoint-001"
    archive_name = _content_name(checkpoint_id, "archive.dump")
    client = _FakeGcsObjectStore(existing_names={archive_name})

    with pytest.raises(_ConditionalCreateFailed):
        _publisher(client).publish(_checkpoint_tree(tmp_path), checkpoint_id=checkpoint_id)

    assert _manifest_name(checkpoint_id) not in client.objects
    assert client.calls == [
        ("bucket_metadata", ""),
        ("create_if_absent", archive_name),
    ]
    assert not any(operation in {"delete", "overwrite", "replace"} for operation, _ in client.calls)


def test_rejects_non_regular_entries_before_any_cloud_write(tmp_path: Path) -> None:
    content = _checkpoint_tree(tmp_path)
    (content / "linked-archive").symlink_to(content / "archive.dump")
    client = _FakeGcsObjectStore()

    with pytest.raises(ValueError, match="regular file|symlink"):
        _publisher(client).publish(content, checkpoint_id="checkpoint-001")

    assert client.calls == [("bucket_metadata", "")]
    assert client.objects == {}
