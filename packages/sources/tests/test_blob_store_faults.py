"""Fault-boundary tests for immutable content-addressed source blobs."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Barrier
from typing import NoReturn

import pytest
from nodetrust_sources import ContentAddressedBlobStore


class _InterruptedPublish(RuntimeError):
    """Deterministic stand-in for a process/filesystem interruption before publish."""


def _content_digest(content: bytes) -> str:
    return f"sha256:{sha256(content).hexdigest()}"


def _regular_files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted((path for path in root.rglob("*") if path.is_file()), key=str)


def _only_published_file(root: Path) -> Path:
    files = _regular_files(root)
    assert len(files) == 1
    return files[0]


def test_interrupted_publication_is_invisible_and_cleans_staging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "blobs"
    store = ContentAddressedBlobStore(root)
    content = b"source bytes that must never become partially visible"
    digest = _content_digest(content)

    def interrupt_before_publish(_source: object, _destination: object) -> NoReturn:
        raise _InterruptedPublish("injected interruption before atomic publication")

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", interrupt_before_publish)
        with pytest.raises(_InterruptedPublish, match="before atomic publication"):
            store.preserve(digest, content)

    assert _regular_files(root) == []

    blob_ref = store.preserve(digest, content)
    assert blob_ref == f"blob:{digest}"
    assert store.read(blob_ref) == content
    assert _only_published_file(root).read_bytes() == content


def test_concurrent_identical_writes_converge_on_one_exact_blob(tmp_path: Path) -> None:
    root = tmp_path / "blobs"
    store = ContentAddressedBlobStore(root)
    content = ("NødeTrust U0001f30d source\n".encode()) * 128
    digest = _content_digest(content)
    expected_ref = f"blob:{digest}"
    worker_count = 8
    start = Barrier(worker_count)

    def publish() -> str:
        start.wait(timeout=10)
        return store.preserve(digest, content)

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        results = list(pool.map(lambda _index: publish(), range(worker_count)))

    assert results == [expected_ref] * worker_count
    assert store.read(expected_ref) == content
    assert _only_published_file(root).read_bytes() == content


def test_existing_address_collision_and_tamper_fail_closed(tmp_path: Path) -> None:
    root = tmp_path / "blobs"
    store = ContentAddressedBlobStore(root)
    content = b"retained source version"
    digest = _content_digest(content)
    blob_ref = store.preserve(digest, content)
    published = _only_published_file(root)
    conflicting = b"hostile bytes at another content address"
    published.write_bytes(conflicting)

    with pytest.raises(ValueError):
        store.preserve(digest, content)

    assert published.read_bytes() == conflicting
    with pytest.raises(ValueError):
        store.read(blob_ref)


def test_publication_verifies_final_bytes_before_reporting_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "blobs"
    store = ContentAddressedBlobStore(root)
    content = b"bytes supplied by the Source port"
    tampered = b"bytes changed while the filesystem acknowledged publication"
    digest = _content_digest(content)
    blob_ref = f"blob:{digest}"
    real_replace = os.replace
    replacement_count = 0

    def corrupt_after_replace(
        source: str | os.PathLike[str],
        destination: str | os.PathLike[str],
    ) -> None:
        nonlocal replacement_count
        real_replace(source, destination)
        Path(destination).write_bytes(tampered)
        replacement_count += 1

    with monkeypatch.context() as fault:
        fault.setattr(os, "replace", corrupt_after_replace)
        with pytest.raises(ValueError):
            store.preserve(digest, content)

    assert replacement_count == 1
    with pytest.raises((FileNotFoundError, ValueError)):
        store.read(blob_ref)
