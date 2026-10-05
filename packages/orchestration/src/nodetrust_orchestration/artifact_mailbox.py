"""Durable, content-addressed Producer artifact mailbox."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final, cast

_SAFE_COMPONENT: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,255}$")
_SHA256_DIGEST: Final = re.compile(r"^sha256:([0-9a-f]{64})$")


class MailboxError(Exception):
    """A typed, content-safe mailbox rejection."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class ArtifactReference:
    """Immutable queue metadata; artifact bytes remain in the content store."""

    artifact_id: str
    message_type: str
    content_digest: str
    producer_id: str
    target_actor: str
    entity_id: str
    ordering_key: str


@dataclass(frozen=True, slots=True)
class ArtifactLease:
    """One actor's durable ownership of a queued artifact."""

    artifact_id: str
    message_type: str
    content_digest: str
    producer_id: str
    target_actor: str
    entity_id: str
    ordering_key: str
    owner_id: str


@dataclass(frozen=True, slots=True)
class _ContentIdentity:
    """Filesystem identity captured when an actor takes ownership."""

    device: int
    inode: int
    size: int
    modified_ns: int
    changed_ns: int

    @classmethod
    def from_stat(cls, value: os.stat_result) -> _ContentIdentity:
        return cls(
            device=value.st_dev,
            inode=value.st_ino,
            size=value.st_size,
            modified_ns=value.st_mtime_ns,
            changed_ns=value.st_ctime_ns,
        )


class ArtifactMailbox:
    """Coordinate actors through immutable bytes and atomic queue transitions."""

    def __init__(
        self,
        root: Path,
        *,
        max_artifact_bytes: int,
        atomic_replace: Callable[[str | Path, str | Path], None] | None = None,
    ) -> None:
        if isinstance(max_artifact_bytes, bool) or max_artifact_bytes <= 0:
            raise ValueError("max_artifact_bytes must be positive")
        if atomic_replace is not None and not callable(atomic_replace):
            raise TypeError("atomic_replace must be callable")
        self._root = Path(root)
        if self._root.is_symlink():
            raise MailboxError("mailbox-path-symlink")
        self._root.mkdir(parents=True, exist_ok=True)
        self._max_artifact_bytes = max_artifact_bytes
        self._atomic_replace = os.replace if atomic_replace is None else atomic_replace
        self._content = self._root / "content"
        self._entries = self._root / "entries"
        self._ready = self._root / "ready"
        self._leased = self._root / "leased"
        self._consumed = self._root / "consumed"
        self._entity_leases = self._root / "entity-leases"
        for directory in (
            self._content,
            self._entries,
            self._ready,
            self._leased,
            self._consumed,
            self._entity_leases,
        ):
            directory.mkdir(exist_ok=True)

    def publish(
        self,
        *,
        message_type: str,
        payload: bytes,
        producer_id: str,
        target_actor: str,
        entity_id: str,
        ordering_key: str,
    ) -> ArtifactReference:
        """Publish once; a repeated `(message_type, digest)` is a no-op."""
        message_type = _component(message_type, code="message-type-path")
        producer_id = _component(producer_id, code="producer-id-path")
        target_actor = _component(target_actor, code="target-actor-path")
        entity_id = _component(entity_id, code="entity-id-path")
        ordering_key = _component(ordering_key, code="ordering-key-path")
        if not isinstance(payload, bytes):
            raise TypeError("payload must be bytes")
        if len(payload) > self._max_artifact_bytes:
            raise MailboxError("artifact-size-too-large")

        digest_hex = hashlib.sha256(payload).hexdigest()
        content_digest = f"sha256:{digest_hex}"
        artifact_id = hashlib.sha256(
            f"{message_type}\0{content_digest}".encode("utf-8")
        ).hexdigest()
        reference = ArtifactReference(
            artifact_id=artifact_id,
            message_type=message_type,
            content_digest=content_digest,
            producer_id=producer_id,
            target_actor=target_actor,
            entity_id=entity_id,
            ordering_key=ordering_key,
        )

        self._publish_bytes(self._content / digest_hex, payload, collision="content-address")
        record_bytes = _record_bytes(asdict(reference))
        entry_path = self._entries / f"{artifact_id}.json"
        self._publish_bytes(entry_path, record_bytes, collision="artifact-metadata")
        stored = self._read_reference(entry_path)
        if stored != reference:
            raise MailboxError("artifact-metadata-conflict")

        if not self._has_state(reference):
            ready_directory = self._ready / target_actor
            ready_directory.mkdir(exist_ok=True)
            self._publish_bytes(
                ready_directory / f"{artifact_id}.json",
                record_bytes,
                collision="ready-entry",
            )
        return reference

    def list_ready(self, *, target_actor: str) -> tuple[ArtifactReference, ...]:
        """List ready work in stable logical order, never directory order."""
        target_actor = _component(target_actor, code="target-actor-path")
        directory = self._ready / target_actor
        if not directory.exists():
            return ()
        records = tuple(
            self._read_reference(path)
            for path in directory.glob("*.json")
            if path.is_file() and not path.is_symlink()
        )
        return tuple(
            sorted(
                records,
                key=lambda item: (item.ordering_key, item.content_digest, item.entity_id),
            )
        )

    def claim_next(self, *, target_actor: str, owner_id: str) -> ArtifactLease | None:
        """Atomically claim the first ready artifact whose entity is not leased."""
        target_actor = _component(target_actor, code="target-actor-path")
        owner_id = _component(owner_id, code="owner-id-path")
        for reference in self.list_ready(target_actor=target_actor):
            entity_marker = self._entity_marker(reference.entity_id)
            try:
                descriptor = os.open(
                    entity_marker,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o600,
                )
            except FileExistsError:
                continue
            try:
                content_identity = self._content_identity(reference.content_digest)
                marker_bytes = _record_bytes(
                    {
                        "artifact_id": reference.artifact_id,
                        "content_changed_ns": content_identity.changed_ns,
                        "content_device": content_identity.device,
                        "content_inode": content_identity.inode,
                        "content_modified_ns": content_identity.modified_ns,
                        "content_size": content_identity.size,
                        "owner_id": owner_id,
                    }
                )
                marker = os.fdopen(descriptor, "wb")
                descriptor = -1
                with marker:
                    marker.write(marker_bytes)
                    marker.flush()
                    os.fsync(marker.fileno())
                _fsync_directory(self._entity_leases)

                source = self._ready / target_actor / f"{reference.artifact_id}.json"
                leased_directory = self._leased / target_actor
                leased_directory.mkdir(exist_ok=True)
                destination = leased_directory / f"{reference.artifact_id}.json"
                lease = ArtifactLease(**asdict(reference), owner_id=owner_id)
                try:
                    os.replace(source, destination)
                except FileNotFoundError:
                    entity_marker.unlink(missing_ok=True)
                    continue
                _fsync_directory(source.parent)
                _fsync_directory(leased_directory)
                return lease
            except OSError as error:
                if descriptor >= 0:
                    os.close(descriptor)
                entity_marker.unlink(missing_ok=True)
                raise MailboxError("lease-claim-storage") from error
            except Exception:
                if descriptor >= 0:
                    os.close(descriptor)
                entity_marker.unlink(missing_ok=True)
                raise
        return None

    def read_payload(self, lease: object, *, owner_id: str) -> bytes:
        """Read immutable content through a live lease owned by ``owner_id``."""
        parsed = self._owned_lease(lease, owner_id=owner_id)
        marker = _read_json_mapping(
            self._entity_marker(parsed.entity_id),
            code="lease-record-invalid",
        )
        claimed_identity = _identity_from_marker(marker)
        descriptor, opened_identity = self._open_content(parsed.content_digest)
        try:
            if opened_identity != claimed_identity:
                raise MailboxError("artifact-content-replaced")
            if opened_identity.size > self._max_artifact_bytes:
                raise MailboxError("artifact-size-too-large")

            with os.fdopen(descriptor, "rb") as content:
                descriptor = -1
                payload = content.read(self._max_artifact_bytes + 1)
                final_identity = _ContentIdentity.from_stat(os.fstat(content.fileno()))
        except MailboxError:
            raise
        except OSError as error:
            raise MailboxError("artifact-content-storage") from error
        finally:
            if descriptor >= 0:
                os.close(descriptor)

        if len(payload) > self._max_artifact_bytes:
            raise MailboxError("artifact-size-too-large")
        if final_identity != opened_identity or len(payload) != opened_identity.size:
            raise MailboxError("artifact-content-changed")
        expected_digest = parsed.content_digest.removeprefix("sha256:")
        if hashlib.sha256(payload).hexdigest() != expected_digest:
            raise MailboxError("artifact-content-digest-mismatch")
        return payload

    def recover_owned_leases(self, *, target_actor: str, owner_id: str) -> int:
        """Return leases a previous run of this single-instance owner left behind to ready.

        A role process that stops while holding a lease (a restart, a crash) would otherwise
        leave that artifact leased forever: claim_next only reads ready entries. Only leases
        whose entity marker names ``owner_id`` are returned, so another owner's work is untouched.
        """
        target_actor = _component(target_actor, code="target-actor-path")
        owner_id = _component(owner_id, code="owner-id-path")
        leased_directory = self._leased / target_actor
        if not leased_directory.is_dir():
            return 0
        recovered = 0
        for leased_path in sorted(leased_directory.glob("*.json")):
            reference = _read_json_mapping(leased_path, code="lease-record-invalid")
            marker_path = self._entity_marker(str(reference.get("entity_id", "")))
            try:
                marker = _read_json_mapping(marker_path, code="lease-record-invalid")
            except MailboxError:
                marker = {}
            if marker and marker.get("owner_id") != owner_id:
                continue
            ready_directory = self._ready / target_actor
            ready_directory.mkdir(exist_ok=True)
            os.replace(leased_path, ready_directory / leased_path.name)
            marker_path.unlink(missing_ok=True)
            _fsync_directory(ready_directory)
            recovered += 1
        return recovered

    def release(self, lease: object, *, owner_id: str) -> None:
        """Return a correctly owned lease to ready state."""
        parsed = self._owned_lease(lease, owner_id=owner_id)
        leased_path = self._leased / parsed.target_actor / f"{parsed.artifact_id}.json"
        ready_directory = self._ready / parsed.target_actor
        ready_directory.mkdir(exist_ok=True)
        ready_path = ready_directory / f"{parsed.artifact_id}.json"
        try:
            os.replace(leased_path, ready_path)
        except OSError as error:
            raise MailboxError("lease-release-storage") from error
        self._entity_marker(parsed.entity_id).unlink(missing_ok=True)
        _fsync_directory(ready_directory)

    def complete(self, lease: object, *, owner_id: str) -> None:
        """Retain a consumed audit entry and release entity ownership."""
        parsed = self._owned_lease(lease, owner_id=owner_id)
        leased_path = self._leased / parsed.target_actor / f"{parsed.artifact_id}.json"
        consumed_directory = self._consumed / parsed.target_actor
        consumed_directory.mkdir(exist_ok=True)
        consumed_path = consumed_directory / f"{parsed.artifact_id}.json"
        try:
            os.replace(leased_path, consumed_path)
        except OSError as error:
            raise MailboxError("lease-complete-storage") from error
        self._entity_marker(parsed.entity_id).unlink(missing_ok=True)
        _fsync_directory(consumed_directory)

    def _owned_lease(self, lease: object, *, owner_id: str) -> ArtifactLease:
        owner_id = _component(owner_id, code="owner-id-path")
        parsed = _lease_record(lease)
        leased_path = self._leased / parsed.target_actor / f"{parsed.artifact_id}.json"
        if not leased_path.is_file() or leased_path.is_symlink():
            raise MailboxError("lease-not-active")
        stored = self._read_reference(leased_path)
        marker = _read_json_mapping(
            self._entity_marker(parsed.entity_id),
            code="lease-record-invalid",
        )
        expected_reference = ArtifactReference(
            artifact_id=parsed.artifact_id,
            message_type=parsed.message_type,
            content_digest=parsed.content_digest,
            producer_id=parsed.producer_id,
            target_actor=parsed.target_actor,
            entity_id=parsed.entity_id,
            ordering_key=parsed.ordering_key,
        )
        if stored != expected_reference or marker.get("artifact_id") != parsed.artifact_id:
            raise MailboxError("lease-record-mismatch")
        if parsed.owner_id != owner_id or marker.get("owner_id") != owner_id:
            raise MailboxError("lease-owner-mismatch")
        return parsed

    def _entity_marker(self, entity_id: str) -> Path:
        digest = hashlib.sha256(entity_id.encode("utf-8")).hexdigest()
        return self._entity_leases / f"{digest}.json"

    def _content_identity(self, content_digest: str) -> _ContentIdentity:
        descriptor, identity = self._open_content(content_digest)
        os.close(descriptor)
        return identity

    def _open_content(self, content_digest: str) -> tuple[int, _ContentIdentity]:
        match = _SHA256_DIGEST.fullmatch(content_digest)
        if match is None:
            raise MailboxError("artifact-content-digest-invalid")
        path = self._content / match.group(1)
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = -1
        try:
            path_stat = os.lstat(path)
            path_identity = _ContentIdentity.from_stat(path_stat)
            if not stat.S_ISREG(path_stat.st_mode):
                raise MailboxError("artifact-content-invalid")
            descriptor = os.open(path, flags)
            opened_stat = os.fstat(descriptor)
            opened_identity = _ContentIdentity.from_stat(opened_stat)
            if not stat.S_ISREG(opened_stat.st_mode) or opened_identity != path_identity:
                raise MailboxError("artifact-content-invalid")
            return descriptor, opened_identity
        except MailboxError:
            if descriptor >= 0:
                os.close(descriptor)
            raise
        except OSError as error:
            if descriptor >= 0:
                os.close(descriptor)
            raise MailboxError("artifact-content-invalid") from error

    def _has_state(self, reference: ArtifactReference) -> bool:
        filename = f"{reference.artifact_id}.json"
        return any(
            (state_root / reference.target_actor / filename).exists()
            for state_root in (self._ready, self._leased, self._consumed)
        )

    def _publish_bytes(self, path: Path, content: bytes, *, collision: str) -> None:
        path.parent.mkdir(exist_ok=True)
        if path.exists():
            if path.is_symlink() or not path.is_file():
                raise MailboxError(f"{collision}-collision")
            if path.read_bytes() != content:
                raise MailboxError(f"{collision}-collision")
            return

        descriptor, temporary_name = tempfile.mkstemp(prefix=".staging-", dir=path.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            self._atomic_replace(temporary, path)
            _fsync_directory(path.parent)
            if path.is_symlink() or path.read_bytes() != content:
                raise MailboxError(f"{collision}-collision")
        except MailboxError:
            raise
        except OSError as error:
            raise MailboxError("publish-atomic-storage") from error
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _read_reference(path: Path) -> ArtifactReference:
        record = _read_json_mapping(path, code="artifact-metadata-invalid")
        try:
            return ArtifactReference(
                artifact_id=cast(str, record["artifact_id"]),
                message_type=cast(str, record["message_type"]),
                content_digest=cast(str, record["content_digest"]),
                producer_id=cast(str, record["producer_id"]),
                target_actor=cast(str, record["target_actor"]),
                entity_id=cast(str, record["entity_id"]),
                ordering_key=cast(str, record["ordering_key"]),
            )
        except (KeyError, TypeError) as error:
            raise MailboxError("artifact-metadata-invalid") from error


def _component(value: object, *, code: str) -> str:
    if not isinstance(value, str) or _SAFE_COMPONENT.fullmatch(value) is None:
        raise MailboxError(code)
    return value


def _record_bytes(record: Mapping[str, object]) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _identity_from_marker(marker: Mapping[str, object]) -> _ContentIdentity:
    names = (
        "content_device",
        "content_inode",
        "content_size",
        "content_modified_ns",
        "content_changed_ns",
    )
    values = tuple(marker.get(name) for name in names)
    if not all(type(value) is int and value >= 0 for value in values):
        raise MailboxError("lease-record-invalid")
    device, inode, size, modified_ns, changed_ns = cast(tuple[int, ...], values)
    return _ContentIdentity(
        device=device,
        inode=inode,
        size=size,
        modified_ns=modified_ns,
        changed_ns=changed_ns,
    )


def _read_json_mapping(path: Path, *, code: str) -> dict[str, object]:
    try:
        parsed: object = json.loads(path.read_bytes())
    except (OSError, json.JSONDecodeError, UnicodeError) as error:
        raise MailboxError(code) from error
    if not isinstance(parsed, dict) or not all(isinstance(key, str) for key in parsed):
        raise MailboxError(code)
    return cast(dict[str, object], parsed)


def _lease_record(value: object) -> ArtifactLease:
    if isinstance(value, ArtifactLease):
        return value
    if not isinstance(value, Mapping):
        raise MailboxError("lease-record-invalid")
    record = cast(Mapping[str, object], value)
    try:
        return ArtifactLease(
            artifact_id=cast(str, record["artifact_id"]),
            message_type=cast(str, record["message_type"]),
            content_digest=cast(str, record["content_digest"]),
            producer_id=cast(str, record["producer_id"]),
            target_actor=cast(str, record["target_actor"]),
            entity_id=cast(str, record["entity_id"]),
            ordering_key=cast(str, record["ordering_key"]),
            owner_id=cast(str, record["owner_id"]),
        )
    except (KeyError, TypeError) as error:
        raise MailboxError("lease-record-invalid") from error


def _fsync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
