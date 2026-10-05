"""Regression contract for the actual Google Cloud Storage Bucket IAM shape."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import nodetrust_storage as storage


@dataclass(frozen=True)
class _ActualGoogleIamConfiguration:
    """The two recovery policy flags both belong to Bucket.iam_configuration."""

    public_access_prevention: str
    uniform_bucket_level_access_enabled: bool


@dataclass
class _ActualGoogleBucket:
    """Offline subset of google.cloud.storage.bucket.Bucket metadata."""

    name: str = "nodetrust-recovery-test-eu"
    location: str = "EU"
    versioning_enabled: bool = True
    iam_configuration: _ActualGoogleIamConfiguration = field(
        default_factory=lambda: _ActualGoogleIamConfiguration(
            public_access_prevention="enforced",
            uniform_bucket_level_access_enabled=True,
        )
    )

    def blob(self, blob_name: str) -> Any:
        raise AssertionError("Metadata inspection must not access blobs")


def _adapter(bucket: _ActualGoogleBucket) -> Any:
    assert hasattr(storage, "GoogleCloudStorageObjectStore"), (
        "OPS-006 requires the public GoogleCloudStorageObjectStore adapter"
    )
    return storage.GoogleCloudStorageObjectStore(bucket=bucket)


def test_google_sdk_nested_iam_configuration_maps_both_recovery_access_controls() -> None:
    bucket = _ActualGoogleBucket()

    metadata = _adapter(bucket).bucket_metadata()

    assert metadata.name == "nodetrust-recovery-test-eu"
    assert metadata.location == "EU"
    assert metadata.versioning_enabled is True
    assert metadata.public_access_prevention is True
    assert metadata.uniform_bucket_level_access is True


def test_nested_google_sdk_ubla_policy_violation_is_never_reported_as_enabled() -> None:
    bucket = _ActualGoogleBucket(
        iam_configuration=_ActualGoogleIamConfiguration(
            public_access_prevention="enforced",
            uniform_bucket_level_access_enabled=False,
        )
    )

    metadata = _adapter(bucket).bucket_metadata()

    assert metadata.uniform_bucket_level_access is False, (
        "OPS-006 must fail closed when Google reports nested uniform bucket-level access disabled"
    )
