"""CTR-022 contract tests for the narrow verified retained-blob read capability."""

from __future__ import annotations

import hashlib
import re
import tempfile
from pathlib import Path
from typing import Protocol, cast

import nodetrust_sources
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from nodetrust_sources import ContentAddressedBlobStore

_BLOB_REF_PATTERN = re.compile(r"blob:sha256:[0-9a-f]{64}\Z")
_DIGEST_PATTERN = re.compile(r"sha256:[0-9a-f]{64}\Z")


class _VerifiedBlobReader(Protocol):
    def read(self, blob_ref: str, *, expected_digest: str) -> bytes: ...


class _VerifiedBlobReaderFactory(Protocol):
    def __call__(self, root: Path, *, max_bytes: int) -> _VerifiedBlobReader: ...


def _verified_blob_reader_factory() -> _VerifiedBlobReaderFactory:
    factory = getattr(nodetrust_sources, "create_verified_blob_reader", None)
    assert callable(factory), (
        "CTR-022 requires a public create_verified_blob_reader read-only factory"
    )
    return cast(_VerifiedBlobReaderFactory, factory)


def _digest(payload: bytes) -> str:
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"


def _preserve(root: Path, payload: bytes) -> tuple[str, str]:
    content_digest = _digest(payload)
    blob_ref = ContentAddressedBlobStore(root).preserve(content_digest, payload)
    return content_digest, blob_ref


def _retained_file(root: Path) -> Path:
    files = [candidate for candidate in root.rglob("*") if candidate.is_file()]
    assert len(files) == 1, "the fixture must contain exactly one retained blob"
    return files[0]


def _assert_sanitized(error: pytest.ExceptionInfo[ValueError], *secrets: str) -> None:
    rendered = str(error.value)
    assert rendered, "a rejected read must carry a stable, non-empty reason"
    for secret in secrets:
        assert secret not in rendered


def test_factory_exposes_only_a_read_capability(
    tmp_path: Path,
) -> None:
    root = tmp_path / "private-retained-blobs"
    root.mkdir()
    reader = _verified_blob_reader_factory()(root, max_bytes=1_024)

    assert callable(reader.read)
    for forbidden_capability in ("preserve", "write", "root", "path"):
        assert not hasattr(reader, forbidden_capability)
    assert str(root) not in repr(reader)


def test_reader_returns_only_bytes_bound_to_both_content_addresses(
    tmp_path: Path,
) -> None:
    root = tmp_path / "retained"
    payload = b"immutable retained evidence\n"
    content_digest, blob_ref = _preserve(root, payload)

    reader = _verified_blob_reader_factory()(root, max_bytes=len(payload))

    assert reader.read(blob_ref, expected_digest=content_digest) == payload


@pytest.mark.parametrize(
    "malformed_ref",
    [
        f"blob:sha256:{'A' * 64}",
        f"blob:sha256:{'a' * 63}",
        f"blob:sha256:{'a' * 65}",
        f"blob:sha256:{'g' * 64}",
        f"blob:sha-256:{'a' * 64}",
        f"sha256:{'a' * 64}",
        f"blob:sha256:{'a' * 32}/{'b' * 32}",
        f"blob:sha256:../{'a' * 61}",
        f"blob:sha256:{'a' * 64}\n",
    ],
)
def test_blob_reference_grammar_is_exact_and_lowercase(
    tmp_path: Path,
    malformed_ref: str,
) -> None:
    root = tmp_path / "retained"
    root.mkdir()
    reader = _verified_blob_reader_factory()(root, max_bytes=1_024)
    expected_digest = f"sha256:{'a' * 64}"

    with pytest.raises(ValueError) as error:
        reader.read(malformed_ref, expected_digest=expected_digest)

    _assert_sanitized(error, str(tmp_path), malformed_ref, expected_digest)


@settings(max_examples=40, deadline=None)
@given(candidate=st.text(min_size=0, max_size=100))
def test_arbitrary_noncanonical_blob_references_never_reach_storage(
    candidate: str,
) -> None:
    if _BLOB_REF_PATTERN.fullmatch(candidate) is not None:
        return

    with tempfile.TemporaryDirectory(prefix="nodetrust-reader-contract-") as directory:
        reader = _verified_blob_reader_factory()(Path(directory), max_bytes=1_024)

        with pytest.raises(ValueError):
            reader.read(candidate, expected_digest=f"sha256:{'a' * 64}")


@pytest.mark.parametrize(
    "untrusted_digest",
    [
        f"sha256:{'A' * 64}",
        f"sha256:{'a' * 63}",
        f"sha256:{'a' * 65}",
        f"sha256:{'g' * 64}",
        f"sha-256:{'a' * 64}",
        f"blob:sha256:{'a' * 64}",
        f"sha256:{'a' * 64}\n",
    ],
)
def test_expected_digest_grammar_is_exact_and_lowercase(
    tmp_path: Path,
    untrusted_digest: str,
) -> None:
    root = tmp_path / "retained"
    payload = b"known bytes"
    _, blob_ref = _preserve(root, payload)
    reader = _verified_blob_reader_factory()(root, max_bytes=len(payload))

    with pytest.raises(ValueError) as error:
        reader.read(blob_ref, expected_digest=untrusted_digest)

    _assert_sanitized(error, str(root), blob_ref, untrusted_digest)


def test_blob_reference_must_name_the_expected_digest(
    tmp_path: Path,
) -> None:
    root = tmp_path / "retained"
    payload = b"retained evidence"
    _, blob_ref = _preserve(root, payload)
    other_digest = _digest(b"different evidence")
    assert _DIGEST_PATTERN.fullmatch(other_digest) is not None

    reader = _verified_blob_reader_factory()(root, max_bytes=len(payload))

    with pytest.raises(ValueError) as error:
        reader.read(blob_ref, expected_digest=other_digest)

    _assert_sanitized(error, str(root), blob_ref, other_digest)


@pytest.mark.parametrize("invalid_limit", [0, -1, True])
def test_reader_requires_a_positive_integer_byte_bound(
    tmp_path: Path,
    invalid_limit: int,
) -> None:
    root = tmp_path / "retained"
    root.mkdir()
    with pytest.raises(ValueError) as error:
        _verified_blob_reader_factory()(root, max_bytes=invalid_limit)

    _assert_sanitized(error, str(tmp_path))


def test_configured_byte_bound_is_enforced_before_returning_content(
    tmp_path: Path,
) -> None:
    root = tmp_path / "sensitive-root"
    payload = b"one byte beyond the configured limit"
    content_digest, blob_ref = _preserve(root, payload)
    reader = _verified_blob_reader_factory()(root, max_bytes=len(payload) - 1)

    with pytest.raises(ValueError) as error:
        reader.read(blob_ref, expected_digest=content_digest)

    _assert_sanitized(error, str(root), blob_ref, content_digest, payload.decode())


def test_intermediate_symlink_is_never_followed(
    tmp_path: Path,
) -> None:
    root = tmp_path / "retained"
    payload = b"evidence behind an intermediate symlink"
    content_digest, blob_ref = _preserve(root, payload)
    retained_file = _retained_file(root)
    intermediate = retained_file.parent
    assert intermediate != root
    relocated = tmp_path / "attacker-controlled-directory"
    intermediate.rename(relocated)
    intermediate.symlink_to(relocated, target_is_directory=True)
    reader = _verified_blob_reader_factory()(root, max_bytes=len(payload))

    with pytest.raises(ValueError) as error:
        reader.read(blob_ref, expected_digest=content_digest)

    _assert_sanitized(error, str(root), str(relocated), blob_ref, content_digest)


def test_final_symlink_is_never_followed(
    tmp_path: Path,
) -> None:
    root = tmp_path / "retained"
    payload = b"evidence behind a final symlink"
    content_digest, blob_ref = _preserve(root, payload)
    retained_file = _retained_file(root)
    relocated = tmp_path / "attacker-controlled-blob"
    retained_file.rename(relocated)
    retained_file.symlink_to(relocated)
    reader = _verified_blob_reader_factory()(root, max_bytes=len(payload))

    with pytest.raises(ValueError) as error:
        reader.read(blob_ref, expected_digest=content_digest)

    _assert_sanitized(error, str(root), str(relocated), blob_ref, content_digest)


def test_non_regular_blob_is_rejected_without_reading_it(
    tmp_path: Path,
) -> None:
    root = tmp_path / "retained"
    payload = b"retained evidence"
    content_digest, blob_ref = _preserve(root, payload)
    retained_file = _retained_file(root)
    retained_file.unlink()
    retained_file.mkdir()
    reader = _verified_blob_reader_factory()(root, max_bytes=len(payload))

    with pytest.raises(ValueError) as error:
        reader.read(blob_ref, expected_digest=content_digest)

    _assert_sanitized(error, str(root), blob_ref, content_digest)


def test_reader_remains_bound_to_the_opened_root_descriptor(
    tmp_path: Path,
) -> None:
    root = tmp_path / "retained"
    payload = b"the originally retained evidence"
    content_digest, blob_ref = _preserve(root, payload)
    retained_file = _retained_file(root)
    relative_blob_path = retained_file.relative_to(root)
    reader = _verified_blob_reader_factory()(root, max_bytes=len(payload))

    original_root = tmp_path / "original-root-after-rename"
    root.rename(original_root)
    replacement_file = root / relative_blob_path
    replacement_file.parent.mkdir(parents=True)
    replacement_file.write_bytes(b"attacker replacement bytes")

    assert reader.read(blob_ref, expected_digest=content_digest) == payload


def test_replaced_blob_bytes_never_escape_digest_verification(
    tmp_path: Path,
) -> None:
    root = tmp_path / "retained"
    payload = b"the retained evidence"
    content_digest, blob_ref = _preserve(root, payload)
    retained_file = _retained_file(root)
    reader = _verified_blob_reader_factory()(root, max_bytes=1_024)

    retained_file.write_bytes(b"same address, different untrusted bytes")

    with pytest.raises(ValueError) as error:
        reader.read(blob_ref, expected_digest=content_digest)

    _assert_sanitized(error, str(root), blob_ref, content_digest)
