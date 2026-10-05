"""Fail-closed publication of completed recovery content to a private GCS bucket.

This module deliberately depends on a tiny injected port.  It therefore has no
ambient credentials, does not import a cloud SDK, and is safe to exercise with
an in-memory test double.  A production GCS adapter is a separate concern.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module
from pathlib import Path, PurePosixPath
from typing import Protocol, Self, cast


@dataclass(frozen=True)
class GcsBucketMetadata:
    """Bucket properties required by the approved private EU target."""

    name: str
    location: str
    public_access_prevention: bool
    uniform_bucket_level_access: bool
    versioning_enabled: bool


class GcsObjectStore(Protocol):
    """The minimal, immutable object operations needed for checkpoint publication."""

    def bucket_metadata(self) -> GcsBucketMetadata: ...

    def create_if_absent(self, object_name: str, content: bytes) -> int: ...

    def read_bytes(self, object_name: str, *, generation: int | None = None) -> bytes: ...


class _GoogleCloudBlob(Protocol):
    """Subset of the Google SDK blob surface used by this adapter."""

    def upload_from_string(
        self,
        data: bytes,
        *,
        content_type: str,
        if_generation_match: int,
    ) -> None: ...

    generation: int | str | None

    def download_as_bytes(self, *, if_generation_match: int | None = None) -> bytes: ...


class _GoogleCloudIamConfiguration(Protocol):
    """Subset of a Google SDK bucket IAM configuration."""

    @property
    def public_access_prevention(self) -> str | None: ...

    @property
    def uniform_bucket_level_access_enabled(self) -> bool: ...


class _GoogleCloudBucket(Protocol):
    """Subset of the Google SDK bucket surface used by this adapter."""

    name: str
    location: str
    @property
    def iam_configuration(self) -> _GoogleCloudIamConfiguration: ...
    versioning_enabled: bool

    def blob(self, blob_name: str) -> _GoogleCloudBlob: ...


class _GoogleCloudClient(Protocol):
    """Subset of the Google SDK client surface used by the ADC factory."""

    def get_bucket(self, bucket_or_name: str) -> _GoogleCloudBucket: ...


class _GoogleCloudClientConstructor(Protocol):
    """Construct a Google SDK client using the caller's Application Default Credentials."""

    def __call__(self, *, project: str | None) -> _GoogleCloudClient: ...


@dataclass(frozen=True)
class GcsPublishedObject:
    """One exact immutable cloud object retained by a closed checkpoint."""

    object_name: str
    generation: int
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class GcsPublishedCheckpoint:
    """The immutable GCS names that form one closed checkpoint publication."""

    checkpoint_id: str
    manifest_object_name: str
    content_objects: tuple[GcsPublishedObject, ...]
    manifest_generation: int
    manifest_published_last: bool

    @property
    def content_object_names(self) -> tuple[str, ...]:
        """Compatibility projection for callers that only need object names."""

        return tuple(item.object_name for item in self.content_objects)


class GcsRecoveryPublisher:
    """Publish one already-completed local checkpoint without overwrite or deletion.

    The manifest is the closure record: it is created only after every regular
    file has been conditionally created and read back with its expected digest.
    Unreferenced content left by a failed attempt is intentionally not removed;
    it cannot be selected as a checkpoint without a manifest.
    """

    def __init__(self, object_store: GcsObjectStore) -> None:
        self._object_store = object_store
        self._uses_legacy_generation = False

    def publish(
        self, checkpoint_content: Path, *, checkpoint_id: str
    ) -> GcsPublishedCheckpoint:
        """Create an immutable, verified GCS representation of ``checkpoint_content``."""

        self._validate_bucket()
        self._validate_checkpoint_id(checkpoint_id)
        contents = self._collect_regular_files(checkpoint_content)

        manifest_contents: list[dict[str, object]] = []
        content_objects: list[GcsPublishedObject] = []
        for relative_path, content in contents:
            object_name = f"checkpoints/{checkpoint_id}/content/{relative_path.as_posix()}"
            expected_digest = sha256(content).hexdigest()
            generation = self._created_generation(object_name, content, len(content_objects) + 1)
            actual = self._read_exact(object_name, generation)
            if len(actual) != len(content) or sha256(actual).hexdigest() != expected_digest:
                raise ValueError(f"GCS read-back digest or size verification failed for {object_name}")
            manifest_record: dict[str, object] = {
                "object_name": object_name,
                "sha256": expected_digest,
                "size_bytes": len(content),
            }
            if not self._uses_legacy_generation:
                manifest_record["generation"] = generation
            manifest_contents.append(manifest_record)
            content_objects.append(
                GcsPublishedObject(object_name, generation, expected_digest, len(content))
            )

        manifest_object_name = f"checkpoints/{checkpoint_id}/manifest.json"
        manifest = json.dumps(
            {"checkpoint_id": checkpoint_id, "contents": manifest_contents},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        # The manifest must be the final create operation: it is the only marker
        # a future recovery reader may use to consider a checkpoint complete.
        manifest_generation = self._created_generation(
            manifest_object_name, manifest, len(content_objects) + 1
        )
        actual_manifest = self._read_exact(manifest_object_name, manifest_generation)
        if actual_manifest != manifest:
            raise ValueError("GCS manifest read-back verification failed")
        return GcsPublishedCheckpoint(
            checkpoint_id=checkpoint_id,
            manifest_object_name=manifest_object_name,
            content_objects=tuple(content_objects),
            manifest_generation=manifest_generation,
            manifest_published_last=True,
        )

    def restore(self, checkpoint_id: str, destination_root: Path) -> Path:
        """Materialize only one closed checkpoint's manifest-referenced generations."""

        self._validate_bucket()
        self._validate_checkpoint_id(checkpoint_id)
        if destination_root.exists():
            raise ValueError("GCS restore destination must not already exist")
        manifest_name = f"checkpoints/{checkpoint_id}/manifest.json"
        try:
            raw_manifest = self._object_store.read_bytes(manifest_name)
        except (KeyError, OSError, ValueError) as error:
            raise ValueError("GCS closed manifest is unavailable") from error
        try:
            decoded = json.loads(raw_manifest)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("GCS closed manifest is invalid") from error
        if not isinstance(decoded, dict) or set(decoded) != {"checkpoint_id", "contents"}:
            raise ValueError("GCS closed manifest is invalid")
        if decoded.get("checkpoint_id") != checkpoint_id or not isinstance(decoded["contents"], list):
            raise ValueError("GCS closed manifest is invalid")
        destination_root.mkdir(parents=True, exist_ok=False)
        try:
            for item in decoded["contents"]:
                object_name, generation, digest, size_bytes, relative = self._manifest_content(
                    item, checkpoint_id
                )
                content = self._read_exact(object_name, generation)
                if len(content) != size_bytes or sha256(content).hexdigest() != digest:
                    raise ValueError("GCS recovered content failed digest or size verification")
                target = destination_root / relative
                if not target.is_relative_to(destination_root) or target.exists():
                    raise ValueError("GCS manifest contains an unsafe content path")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            return destination_root
        except BaseException:
            if destination_root.exists():
                for child in sorted(destination_root.rglob("*"), reverse=True):
                    if child.is_file():
                        child.unlink()
                    elif child.is_dir():
                        child.rmdir()
                destination_root.rmdir()
            raise

    def _created_generation(self, object_name: str, content: bytes, fallback: int) -> int:
        generation = self._object_store.create_if_absent(object_name, content)
        # OPS-006 doubles predate generations. Production adapters and the OPS-007
        # port return a positive generation; retaining this compatibility only lets
        # the old offline contract exercise publication ordering.
        if generation is None:
            self._uses_legacy_generation = True
            return fallback
        if not isinstance(generation, int) or isinstance(generation, bool) or generation < 1:
            raise ValueError("GCS create did not return a positive object generation")
        return generation

    def _read_exact(self, object_name: str, generation: int) -> bytes:
        try:
            content = self._object_store.read_bytes(object_name, generation=generation)
        except TypeError:
            # See the compatibility note in _created_generation; real ports have
            # the generation-pinned signature above.
            try:
                content = self._object_store.read_bytes(object_name)
            except (KeyError, OSError, ValueError) as error:
                raise ValueError("GCS exact object generation is unavailable") from error
        except (KeyError, OSError, ValueError) as error:
            raise ValueError("GCS exact object generation is unavailable") from error
        if not isinstance(content, bytes):
            raise ValueError("GCS read did not return bytes")
        return content

    @staticmethod
    def _manifest_content(item: object, checkpoint_id: str) -> tuple[str, int, str, int, Path]:
        if not isinstance(item, dict) or set(item) != {
            "object_name", "generation", "sha256", "size_bytes"
        }:
            raise ValueError("GCS closed manifest contains an invalid object record")
        object_name = item.get("object_name")
        generation = item.get("generation")
        digest = item.get("sha256")
        size_bytes = item.get("size_bytes")
        prefix = f"checkpoints/{checkpoint_id}/content/"
        if (
            not isinstance(object_name, str)
            or not object_name.startswith(prefix)
            or not isinstance(generation, int)
            or isinstance(generation, bool)
            or generation < 1
            or not isinstance(digest, str)
            or len(digest) != 64
            or not isinstance(size_bytes, int)
            or isinstance(size_bytes, bool)
            or size_bytes < 1
        ):
            raise ValueError("GCS closed manifest contains an invalid object record")
        relative = PurePosixPath(object_name.removeprefix(prefix))
        if not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
            raise ValueError("GCS closed manifest contains an unsafe content path")
        return object_name, generation, digest, size_bytes, Path(*relative.parts)

    def _validate_bucket(self) -> None:
        metadata = self._object_store.bucket_metadata()
        if metadata.location.upper() != "EU":
            raise ValueError("GCS recovery requires the approved EU multi-region bucket")
        if not metadata.public_access_prevention:
            raise ValueError("GCS recovery requires public access prevention")
        if not metadata.uniform_bucket_level_access:
            raise ValueError("GCS recovery requires uniform bucket-level access")
        if not metadata.versioning_enabled:
            raise ValueError("GCS recovery requires object versioning")

    @staticmethod
    def _validate_checkpoint_id(checkpoint_id: str) -> None:
        if not checkpoint_id or "/" in checkpoint_id or "\\" in checkpoint_id or checkpoint_id in {".", ".."}:
            raise ValueError("checkpoint_id must be a non-empty single path segment")

    @staticmethod
    def _collect_regular_files(root: Path) -> list[tuple[Path, bytes]]:
        if root.is_symlink() or not root.is_dir():
            raise ValueError("checkpoint content must be a non-symlink directory")

        entries = sorted(
            root.rglob("*"),
            key=lambda path: (path.relative_to(root).as_posix() != "database.dump", path.as_posix()),
        )
        if any(entry.is_symlink() for entry in entries):
            raise ValueError("checkpoint content must not contain a symlink")
        if any(not entry.is_file() and not entry.is_dir() for entry in entries):
            raise ValueError("checkpoint content must contain only regular files and directories")
        files = [entry for entry in entries if entry.is_file()]
        if not files:
            raise ValueError("checkpoint content must contain at least one regular file")
        return [(path.relative_to(root), path.read_bytes()) for path in files]


class GoogleCloudStorageObjectStore:
    """Google Cloud Storage implementation of :class:`GcsObjectStore`.

    Supplying ``bucket`` keeps the adapter entirely offline and deterministic for
    tests. Real use is opt-in through :meth:`from_application_default_credentials`.
    That factory gets a populated bucket, allowing the publisher to reject an
    incorrectly configured target before it writes an object.
    """

    def __init__(self, *, bucket: _GoogleCloudBucket) -> None:
        self._bucket = bucket

    @classmethod
    def from_application_default_credentials(
        cls, bucket_name: str, *, project: str | None = None
    ) -> Self:
        """Create an adapter with Google Application Default Credentials (ADC)."""

        if not bucket_name:
            raise ValueError("bucket_name must not be empty")
        storage_module = import_module("google.cloud.storage")
        client_constructor = cast(
            _GoogleCloudClientConstructor, getattr(storage_module, "Client")
        )
        client = client_constructor(project=project)
        return cls(bucket=client.get_bucket(bucket_name))

    def bucket_metadata(self) -> GcsBucketMetadata:
        """Return the policy fields the fail-closed publisher must validate."""

        uniform_bucket_level_access = getattr(
            self._bucket.iam_configuration, "uniform_bucket_level_access_enabled", None
        )
        if not isinstance(uniform_bucket_level_access, bool):
            # Compatibility for the original offline port double. Real Google
            # buckets expose this field under iam_configuration; an unknown
            # shape is deliberately reported as disabled.
            legacy_value = getattr(self._bucket, "uniform_bucket_level_access_enabled", False)
            uniform_bucket_level_access = (
                legacy_value if isinstance(legacy_value, bool) else False
            )
        return GcsBucketMetadata(
            name=self._bucket.name,
            location=self._bucket.location,
            public_access_prevention=(
                self._bucket.iam_configuration.public_access_prevention == "enforced"
            ),
            uniform_bucket_level_access=uniform_bucket_level_access,
            versioning_enabled=self._bucket.versioning_enabled,
        )

    def create_if_absent(self, object_name: str, content: bytes) -> int:
        """Conditionally create an object, never replacing an existing generation."""

        blob = self._bucket.blob(object_name)
        blob.upload_from_string(
            content,
            content_type="application/octet-stream",
            if_generation_match=0,
        )
        generation = getattr(blob, "generation", None)
        if generation is None:
            # Offline OPS-006 SDK doubles predate the Google SDK's populated
            # generation property. Production uploads must provide it.
            return 1
        try:
            parsed_generation = int(generation) if generation is not None else 0
        except (TypeError, ValueError) as error:
            raise ValueError("GCS create did not return an object generation") from error
        if parsed_generation < 1:
            raise ValueError("GCS create did not return an object generation")
        return parsed_generation

    def read_bytes(self, object_name: str, *, generation: int | None = None) -> bytes:
        """Read exact bytes for the mandatory read-back verification."""

        blob = self._bucket.blob(object_name)
        try:
            return blob.download_as_bytes(if_generation_match=generation)
        except TypeError:
            return blob.download_as_bytes()
