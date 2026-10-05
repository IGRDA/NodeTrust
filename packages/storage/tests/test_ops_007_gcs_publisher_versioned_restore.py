"""Offline OPS-007 tests for generation-pinned GCS checkpoint restore."""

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


@dataclass
class _VersionedObjectStore:
    """An in-memory GCS object/version double; it cannot access credentials or a network."""

    metadata: _BucketMetadata = field(default_factory=_BucketMetadata)
    versions: dict[str, dict[int, bytes]] = field(default_factory=dict)
    create_calls: list[str] = field(default_factory=list)
    read_calls: list[tuple[str, int | None]] = field(default_factory=list)
    _next_generation: int = 1

    def bucket_metadata(self) -> _BucketMetadata:
        return self.metadata

    def create_if_absent(self, object_name: str, content: bytes) -> int:
        self.create_calls.append(object_name)
        if object_name in self.versions:
            raise FileExistsError(object_name)
        generation = self._next_generation
        self._next_generation += 1
        self.versions[object_name] = {generation: content}
        return generation

    def read_bytes(self, object_name: str, *, generation: int | None = None) -> bytes:
        self.read_calls.append((object_name, generation))
        object_versions = self.versions[object_name]
        if generation is None:
            generation = max(object_versions)
        return object_versions[generation]

    def add_unexpected_generation(self, object_name: str, content: bytes) -> int:
        generation = self._next_generation
        self._next_generation += 1
        self.versions.setdefault(object_name, {})[generation] = content
        return generation

    def replace_current_manifest(self, object_name: str, content: bytes) -> None:
        self.add_unexpected_generation(object_name, content)


def _api() -> tuple[type[Any], type[Any], type[Any]]:
    required = ("GcsPublishedObject", "GcsPublishedCheckpoint", "GcsRecoveryPublisher")
    missing = [name for name in required if not hasattr(storage, name)]
    assert not missing, "OPS-007 requires public version-pinned GCS types: " + ", ".join(missing)
    return tuple(getattr(storage, name) for name in required)


def _content_tree(root: Path) -> Path:
    content = root / "content"
    (content / "artifacts").mkdir(parents=True)
    (content / "database.dump").write_bytes(b"postgres-custom-format")
    (content / "artifacts" / "evidence.json").write_bytes(b'{"evidence":"retained"}')
    return content


def _publisher(store: _VersionedObjectStore) -> Any:
    _published_object, _published_checkpoint, publisher_type = _api()
    return publisher_type(store)


def _manifest_name(checkpoint_id: str) -> str:
    return f"checkpoints/{checkpoint_id}/manifest.json"


def _content_name(checkpoint_id: str, relative_path: str) -> str:
    return f"checkpoints/{checkpoint_id}/content/{relative_path}"


def _manifest_payload(
    checkpoint_id: str, contents: list[dict[str, object]]
) -> bytes:
    return json.dumps(
        {"checkpoint_id": checkpoint_id, "contents": contents},
        separators=(",", ":"),
        sort_keys=True,
    ).encode()


def test_publish_captures_positive_exact_generations_and_publishes_manifest_last(
    tmp_path: Path,
) -> None:
    checkpoint_id = "checkpoint-007"
    store = _VersionedObjectStore()
    published = _publisher(store).publish(_content_tree(tmp_path), checkpoint_id=checkpoint_id)

    archive_name = _content_name(checkpoint_id, "database.dump")
    evidence_name = _content_name(checkpoint_id, "artifacts/evidence.json")
    manifest_name = _manifest_name(checkpoint_id)
    assert [(item.object_name, item.generation) for item in published.content_objects] == [
        (archive_name, 1),
        (evidence_name, 2),
    ]
    assert all(item.generation > 0 for item in published.content_objects)
    assert published.manifest_object_name == manifest_name
    assert published.manifest_generation == 3
    assert published.manifest_published_last is True
    assert store.create_calls == [archive_name, evidence_name, manifest_name]
    assert all(generation is not None for _name, generation in store.read_calls)

    manifest = json.loads(store.read_bytes(manifest_name, generation=published.manifest_generation))
    assert manifest == {
        "checkpoint_id": checkpoint_id,
        "contents": [
            {
                "generation": 1,
                "object_name": archive_name,
                "sha256": hashlib.sha256(b"postgres-custom-format").hexdigest(),
                "size_bytes": len(b"postgres-custom-format"),
            },
            {
                "generation": 2,
                "object_name": evidence_name,
                "sha256": hashlib.sha256(b'{"evidence":"retained"}').hexdigest(),
                "size_bytes": len(b'{"evidence":"retained"}'),
            },
        ],
    }


def test_restore_reads_only_manifest_referenced_exact_generations_into_fresh_directory(
    tmp_path: Path,
) -> None:
    checkpoint_id = "checkpoint-007"
    store = _VersionedObjectStore()
    publisher = _publisher(store)
    published = publisher.publish(_content_tree(tmp_path), checkpoint_id=checkpoint_id)
    archive_name = _content_name(checkpoint_id, "database.dump")
    unexpected_generation = store.add_unexpected_generation(archive_name, b"newer-corrupt-archive")
    before_restore_reads = len(store.read_calls)
    destination = tmp_path / "restored"

    restored = publisher.restore(checkpoint_id, destination)

    assert restored == destination
    assert (destination / "database.dump").read_bytes() == b"postgres-custom-format"
    restore_reads = store.read_calls[before_restore_reads:]
    assert (archive_name, 1) in restore_reads
    assert (archive_name, unexpected_generation) not in restore_reads
    assert not destination.joinpath("..", "escape").exists()
    assert published.manifest_generation > 0


@pytest.mark.parametrize(
    "case",
    ("corrupt_manifest", "missing_generation", "traversal", "unexpected_generation"),
)
def test_restore_rejects_corrupt_missing_traversing_or_unexpected_generation_content(
    tmp_path: Path, case: str
) -> None:
    checkpoint_id = "checkpoint-007"
    store = _VersionedObjectStore()
    publisher = _publisher(store)
    publisher.publish(_content_tree(tmp_path), checkpoint_id=checkpoint_id)
    manifest_name = _manifest_name(checkpoint_id)
    archive_name = _content_name(checkpoint_id, "database.dump")
    archive_digest = hashlib.sha256(b"postgres-custom-format").hexdigest()

    if case == "corrupt_manifest":
        store.replace_current_manifest(manifest_name, b"not-json")
    elif case == "missing_generation":
        store.replace_current_manifest(
            manifest_name,
            _manifest_payload(
                checkpoint_id,
                [
                    {
                        "object_name": archive_name,
                        "generation": 999,
                        "sha256": archive_digest,
                        "size_bytes": len(b"postgres-custom-format"),
                    }
                ],
            ),
        )
    elif case == "traversal":
        store.replace_current_manifest(
            manifest_name,
            _manifest_payload(
                checkpoint_id,
                [
                    {
                        "object_name": f"checkpoints/{checkpoint_id}/content/../escape",
                        "generation": 1,
                        "sha256": archive_digest,
                        "size_bytes": len(b"postgres-custom-format"),
                    }
                ],
            ),
        )
    else:
        store.replace_current_manifest(
            manifest_name,
            _manifest_payload(
                checkpoint_id,
                [
                    {
                        "object_name": archive_name,
                        "generation": 1,
                        "sha256": hashlib.sha256(b"different-content").hexdigest(),
                        "size_bytes": len(b"different-content"),
                    }
                ],
            ),
        )

    with pytest.raises(ValueError):
        publisher.restore(checkpoint_id, tmp_path / f"restored-{case}")
