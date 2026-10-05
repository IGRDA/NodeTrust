"""Offline OPS-006 contract tests for the Google Cloud Storage adapter."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import nodetrust_storage as storage
import pytest


@dataclass
class _FakeIamConfiguration:
    public_access_prevention: str = "enforced"


@dataclass
class _FakeBlob:
    name: str
    content: bytes = b""
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = field(default_factory=list)

    def upload_from_string(
        self,
        data: bytes,
        *,
        content_type: str,
        if_generation_match: int,
    ) -> None:
        self.calls.append(
            (
                "upload_from_string",
                (data,),
                {
                    "content_type": content_type,
                    "if_generation_match": if_generation_match,
                },
            )
        )
        self.content = data

    def download_as_bytes(self) -> bytes:
        self.calls.append(("download_as_bytes", (), {}))
        return self.content


@dataclass
class _FakeGoogleCloudBucket:
    """Enough of the SDK bucket surface for the adapter port, with no network path."""

    name: str = "nodetrust-recovery-test-eu"
    location: str = "EU"
    iam_configuration: _FakeIamConfiguration = field(default_factory=_FakeIamConfiguration)
    uniform_bucket_level_access_enabled: bool = True
    versioning_enabled: bool = True
    blobs: dict[str, _FakeBlob] = field(default_factory=dict)
    calls: list[tuple[str, str]] = field(default_factory=list)

    def blob(self, object_name: str) -> _FakeBlob:
        self.calls.append(("blob", object_name))
        return self.blobs.setdefault(object_name, _FakeBlob(object_name))


def _adapter_type() -> type[Any]:
    """Make a missing public export a useful red assertion, not an import error."""

    assert hasattr(storage, "GoogleCloudStorageObjectStore"), (
        "OPS-006 requires nodetrust_storage to publicly export "
        "GoogleCloudStorageObjectStore"
    )
    return storage.GoogleCloudStorageObjectStore


def _adapter(bucket: _FakeGoogleCloudBucket) -> Any:
    """An injected bucket is the complete dependency: no ADC/client lookup is allowed."""

    return _adapter_type()(bucket=bucket)


def test_injected_google_bucket_maps_verified_recovery_metadata_without_adc() -> None:
    bucket = _FakeGoogleCloudBucket()

    metadata = _adapter(bucket).bucket_metadata()

    assert metadata.name == "nodetrust-recovery-test-eu"
    assert metadata.location == "EU"
    assert metadata.public_access_prevention is True
    assert metadata.uniform_bucket_level_access is True
    assert metadata.versioning_enabled is True
    assert bucket.calls == []


def test_public_access_prevention_is_false_when_google_reports_inherited() -> None:
    bucket = _FakeGoogleCloudBucket(
        iam_configuration=_FakeIamConfiguration(public_access_prevention="inherited")
    )

    metadata = _adapter(bucket).bucket_metadata()

    assert metadata.public_access_prevention is False


@pytest.mark.parametrize(
    ("attribute", "value"),
    [
        ("location", "US"),
        ("uniform_bucket_level_access_enabled", False),
        ("versioning_enabled", False),
    ],
)
def test_metadata_mapping_preserves_recovery_policy_violations(
    attribute: str, value: object
) -> None:
    bucket = _FakeGoogleCloudBucket()
    setattr(bucket, attribute, value)

    metadata = _adapter(bucket).bucket_metadata()

    if attribute == "location":
        assert metadata.location == "US"
    elif attribute == "uniform_bucket_level_access_enabled":
        assert metadata.uniform_bucket_level_access is False
    else:
        assert metadata.versioning_enabled is False


def test_create_if_absent_uses_gcs_conditional_create_and_binary_content_type() -> None:
    bucket = _FakeGoogleCloudBucket()
    object_name = "checkpoints/checkpoint-001/content/archive.dump"
    content = b"postgres-custom-format"

    _adapter(bucket).create_if_absent(object_name, content)

    blob = bucket.blobs[object_name]
    assert bucket.calls == [("blob", object_name)]
    assert blob.calls == [
        (
            "upload_from_string",
            (content,),
            {"content_type": "application/octet-stream", "if_generation_match": 0},
        )
    ]
    assert not any(call[0] in {"delete", "rewrite", "compose"} for call in blob.calls)


def test_read_bytes_returns_exact_downloaded_gcs_content() -> None:
    bucket = _FakeGoogleCloudBucket()
    object_name = "checkpoints/checkpoint-001/content/artifacts/evidence.json"
    expected = b'{"evidence":"retained"}'
    bucket.blobs[object_name] = _FakeBlob(object_name, content=expected)

    actual = _adapter(bucket).read_bytes(object_name)

    assert actual == expected
    assert bucket.calls == [("blob", object_name)]
    assert bucket.blobs[object_name].calls == [("download_as_bytes", (), {})]
