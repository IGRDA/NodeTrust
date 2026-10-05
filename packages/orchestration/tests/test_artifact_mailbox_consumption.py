from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from nodetrust_orchestration import (
    ArtifactLease,
    ArtifactMailbox,
    ArtifactReference,
    MailboxError,
)


class _ReadPayload(Protocol):
    def __call__(self, lease: object, *, owner_id: str) -> bytes: ...


def _read_payload(
    mailbox: ArtifactMailbox,
    lease: object,
    *,
    owner_id: str,
) -> bytes:
    operation = getattr(mailbox, "read_payload", None)
    assert callable(operation), (
        "ARC-010 requires the public operation ArtifactMailbox.read_payload(lease, owner_id=...)"
    )
    return cast(_ReadPayload, operation)(lease, owner_id=owner_id)


def _publish_and_claim(
    mailbox: ArtifactMailbox,
    *,
    payload: bytes,
    owner_id: str = "extractor-worker-1",
) -> tuple[ArtifactReference, ArtifactLease]:
    reference = mailbox.publish(
        message_type="EvidencePack",
        payload=payload,
        producer_id="researcher",
        target_actor="extractor",
        entity_id="entity-001",
        ordering_key="000001",
    )
    lease = mailbox.claim_next(target_actor="extractor", owner_id=owner_id)
    assert lease is not None
    return reference, lease


def _assert_typed_rejection(
    mailbox: ArtifactMailbox,
    lease: object,
    *,
    owner_id: str,
) -> None:
    with pytest.raises(MailboxError) as caught:
        _read_payload(mailbox, lease, owner_id=owner_id)
    assert caught.value.code


def _content_path(root: Path, content_digest: str) -> Path:
    algorithm, separator, address = content_digest.partition(":")
    assert (algorithm, separator) == ("sha256", ":")
    candidates = [path for path in root.rglob(address) if path.is_file()]
    assert len(candidates) == 1
    return candidates[0]


@settings(max_examples=25, deadline=None)
@given(payload=st.binary(min_size=0, max_size=512))
def test_payload_is_returned_exactly_through_its_live_owned_lease(payload: bytes) -> None:
    with TemporaryDirectory() as directory:
        mailbox = ArtifactMailbox(Path(directory), max_artifact_bytes=512)
        _, lease = _publish_and_claim(mailbox, payload=payload)

        assert _read_payload(mailbox, lease, owner_id="extractor-worker-1") == payload


def test_ready_reference_cannot_be_used_to_read_payload(tmp_path: Path) -> None:
    mailbox = ArtifactMailbox(tmp_path, max_artifact_bytes=1_024)
    reference = mailbox.publish(
        message_type="EvidencePack",
        payload=b"published atomically but not yet leased",
        producer_id="researcher",
        target_actor="extractor",
        entity_id="entity-001",
        ordering_key="000001",
    )

    _assert_typed_rejection(
        mailbox,
        reference,
        owner_id="extractor-worker-1",
    )


def test_wrong_owner_cannot_read_another_owners_live_lease(tmp_path: Path) -> None:
    mailbox = ArtifactMailbox(tmp_path, max_artifact_bytes=1_024)
    _, lease = _publish_and_claim(mailbox, payload=b"actor-owned payload")

    _assert_typed_rejection(
        mailbox,
        lease,
        owner_id="extractor-worker-2",
    )


@pytest.mark.parametrize(
    ("mutation", "replacement"),
    [
        ("artifact_id", "f" * 64),
        ("target_actor", "committer"),
        ("content_digest", f"sha256:{'e' * 64}"),
    ],
)
def test_fabricated_lease_cannot_read_content(
    tmp_path: Path,
    mutation: str,
    replacement: str,
) -> None:
    mailbox = ArtifactMailbox(tmp_path, max_artifact_bytes=1_024)
    _, live_lease = _publish_and_claim(mailbox, payload=b"not public by address")
    fabricated = replace(live_lease, **{mutation: replacement})

    _assert_typed_rejection(
        mailbox,
        fabricated,
        owner_id="extractor-worker-1",
    )


@pytest.mark.parametrize("terminal_transition", ["release", "complete"])
def test_old_lease_cannot_read_after_its_live_state_ends(
    tmp_path: Path,
    terminal_transition: str,
) -> None:
    mailbox = ArtifactMailbox(tmp_path, max_artifact_bytes=1_024)
    _, lease = _publish_and_claim(mailbox, payload=b"state-bound content")

    transition = getattr(mailbox, terminal_transition)
    transition(lease, owner_id="extractor-worker-1")

    _assert_typed_rejection(
        mailbox,
        lease,
        owner_id="extractor-worker-1",
    )


def test_content_symlink_is_rejected_even_when_target_bytes_match(
    tmp_path: Path,
) -> None:
    root = tmp_path / "mailbox"
    mailbox = ArtifactMailbox(root, max_artifact_bytes=1_024)
    payload = b"matching bytes outside the mailbox root"
    reference, lease = _publish_and_claim(mailbox, payload=payload)
    content_path = _content_path(root, reference.content_digest)
    outside = tmp_path / "attacker-controlled-content"
    outside.write_bytes(payload)
    content_path.unlink()
    content_path.symlink_to(outside)

    _assert_typed_rejection(
        mailbox,
        lease,
        owner_id="extractor-worker-1",
    )


def test_same_byte_content_replacement_is_rejected(tmp_path: Path) -> None:
    mailbox = ArtifactMailbox(tmp_path, max_artifact_bytes=1_024)
    payload = b"immutable after publication"
    reference, lease = _publish_and_claim(mailbox, payload=payload)
    content_path = _content_path(tmp_path, reference.content_digest)
    replacement = tmp_path / "replacement"
    replacement.write_bytes(payload)
    os.replace(replacement, content_path)

    _assert_typed_rejection(
        mailbox,
        lease,
        owner_id="extractor-worker-1",
    )


def test_same_size_content_tamper_is_rejected_by_sha256(tmp_path: Path) -> None:
    mailbox = ArtifactMailbox(tmp_path, max_artifact_bytes=1_024)
    payload = b"original immutable bytes"
    reference, lease = _publish_and_claim(mailbox, payload=payload)
    content_path = _content_path(tmp_path, reference.content_digest)
    tampered = b"x" * len(payload)
    assert tampered != payload
    content_path.write_bytes(tampered)

    _assert_typed_rejection(
        mailbox,
        lease,
        owner_id="extractor-worker-1",
    )


def test_payload_above_consumers_configured_limit_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "mailbox"
    publisher = ArtifactMailbox(root, max_artifact_bytes=1_024)
    payload = b"x" * 64
    _, lease = _publish_and_claim(
        publisher,
        payload=payload,
    )

    consumer = ArtifactMailbox(root, max_artifact_bytes=len(payload) - 1)

    _assert_typed_rejection(
        consumer,
        lease,
        owner_id="extractor-worker-1",
    )


def test_a_restarted_owner_recovers_only_its_own_orphaned_leases(tmp_path: Path) -> None:
    from nodetrust_orchestration.artifact_mailbox import ArtifactMailbox as Mailbox

    mailbox = Mailbox(tmp_path / "signed", max_artifact_bytes=1024)
    for entity in ("run-a", "run-b"):
        mailbox.publish(
            message_type="SignedClaimSetReference",
            producer_id="claimset-signer",
            target_actor="committer",
            entity_id=entity,
            ordering_key=entity,
            payload=entity.encode(),
        )
    mine = mailbox.claim_next(target_actor="committer", owner_id="workbench-committer")
    theirs = mailbox.claim_next(target_actor="committer", owner_id="other-owner")
    assert mine is not None and theirs is not None
    assert mailbox.claim_next(target_actor="committer", owner_id="workbench-committer") is None

    # The process stops without releasing; its successor recovers exactly its own lease.
    restarted = Mailbox(tmp_path / "signed", max_artifact_bytes=1024)
    assert restarted.recover_owned_leases(target_actor="committer", owner_id="workbench-committer") == 1
    again = restarted.claim_next(target_actor="committer", owner_id="workbench-committer")
    assert again is not None and again.entity_id == mine.entity_id
