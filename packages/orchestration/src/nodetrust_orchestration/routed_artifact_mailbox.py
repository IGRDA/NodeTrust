"""Capability-routed facades over the Producer artifact mailboxes."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from .artifact_mailbox import (
    ArtifactLease,
    ArtifactMailbox,
    ArtifactReference,
    MailboxError,
)

_RouteKey = tuple[str, str, str]


@dataclass(frozen=True, slots=True)
class ArtifactMailboxRoute:
    """The complete configuration for one typed Producer handoff."""

    message_type: str
    producer_id: str
    target_actor: str
    root: Path


@dataclass(frozen=True, slots=True, init=False, repr=False)
class RoutedArtifactLease:
    """An unforgeable lease with only its immutable, route-checked metadata."""

    _facade_token: object
    _lease_token: object
    _route_token: object
    artifact_id: str
    message_type: str
    content_digest: str
    producer_id: str
    target_actor: str
    entity_id: str
    ordering_key: str

    def __init__(self) -> None:
        raise TypeError("RoutedArtifactLease values are created by a routed mailbox")

    @classmethod
    def _create(
        cls,
        *,
        facade_token: object,
        lease_token: object,
        route_token: object,
        child: ArtifactLease,
    ) -> RoutedArtifactLease:
        lease = object.__new__(cls)
        object.__setattr__(lease, "_facade_token", facade_token)
        object.__setattr__(lease, "_lease_token", lease_token)
        object.__setattr__(lease, "_route_token", route_token)
        object.__setattr__(lease, "artifact_id", child.artifact_id)
        object.__setattr__(lease, "message_type", child.message_type)
        object.__setattr__(lease, "content_digest", child.content_digest)
        object.__setattr__(lease, "producer_id", child.producer_id)
        object.__setattr__(lease, "target_actor", child.target_actor)
        object.__setattr__(lease, "entity_id", child.entity_id)
        object.__setattr__(lease, "ordering_key", child.ordering_key)
        return lease


class RoutedArtifactMailbox(Protocol):
    """The capability-minimal Producer mailbox surface."""

    def publish(
        self,
        *,
        message_type: str,
        payload: bytes,
        producer_id: str,
        target_actor: str,
        entity_id: str,
        ordering_key: str,
    ) -> ArtifactReference: ...

    def claim_next(
        self, *, target_actor: str, owner_id: str
    ) -> RoutedArtifactLease | None: ...

    def read_payload(self, lease: object, *, owner_id: str) -> bytes: ...

    def complete(self, lease: object, *, owner_id: str) -> None: ...

    def release(self, lease: object, *, owner_id: str) -> None: ...


@dataclass(frozen=True, slots=True)
class _CanonicalRoute:
    message_type: str
    producer_id: str
    target_actor: str

    @property
    def key(self) -> _RouteKey:
        return (self.message_type, self.producer_id, self.target_actor)


@dataclass(frozen=True, slots=True)
class _RouteBinding:
    definition: _CanonicalRoute
    child: ArtifactMailbox
    token: object


@dataclass(frozen=True, slots=True)
class _ActiveLease:
    binding: _RouteBinding
    child: ArtifactLease
    owner_id: str


_ROUTES: Final = (
    _CanonicalRoute("ResearchTask", "planner", "researcher"),
    _CanonicalRoute("EvidencePack", "researcher", "extractor"),
    _CanonicalRoute("ClaimSetPayload", "extractor", "claimset-signer"),
    _CanonicalRoute(
        "SignedClaimSetReference",
        "claimset-signer",
        "committer",
    ),
)
_CAPABILITY_ROUTES: Final = {
    "planner": (0,),
    "research-worker": (0, 1, 2),
    "claimset-signer": (2, 3),
    "committer": (3,),
}
_PUBLISH_RIGHTS: Final = {
    "planner": frozenset({0}),
    "research-worker": frozenset({1, 2}),
    "claimset-signer": frozenset({3}),
    "committer": frozenset(),
}
_CONSUME_RIGHTS: Final = {
    "planner": frozenset(),
    "research-worker": frozenset({0, 1}),
    "claimset-signer": frozenset({2}),
    "committer": frozenset({3}),
}


class _RoutedArtifactMailboxFacade:
    __slots__ = (
        "__consume_by_actor",
        "__facade_token",
        "__leases_by_token",
        "__publish_by_key",
    )

    def __init__(
        self,
        *,
        bindings: Sequence[tuple[int, _RouteBinding]],
        capability: str,
    ) -> None:
        publish_rights = _PUBLISH_RIGHTS[capability]
        consume_rights = _CONSUME_RIGHTS[capability]
        self.__facade_token = object()
        self.__leases_by_token: dict[object, _ActiveLease] = {}
        self.__publish_by_key = {
            binding.definition.key: binding
            for index, binding in bindings
            if index in publish_rights
        }
        self.__consume_by_actor = {
            binding.definition.target_actor: binding
            for index, binding in bindings
            if index in consume_rights
        }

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
        if not all(
            isinstance(value, str)
            for value in (message_type, producer_id, target_actor)
        ):
            raise MailboxError("routed-publish-not-authorized")
        binding = self.__publish_by_key.get(
            (message_type, producer_id, target_actor)
        )
        if binding is None:
            raise MailboxError("routed-publish-not-authorized")
        return binding.child.publish(
            message_type=message_type,
            payload=payload,
            producer_id=producer_id,
            target_actor=target_actor,
            entity_id=entity_id,
            ordering_key=ordering_key,
        )

    def claim_next(
        self, *, target_actor: str, owner_id: str
    ) -> RoutedArtifactLease | None:
        if not isinstance(target_actor, str):
            raise MailboxError("routed-consume-not-authorized")
        binding = self.__consume_by_actor.get(target_actor)
        if binding is None:
            raise MailboxError("routed-consume-not-authorized")
        child_lease = binding.child.claim_next(
            target_actor=target_actor,
            owner_id=owner_id,
        )
        if child_lease is None:
            return None
        if (
            child_lease.message_type,
            child_lease.producer_id,
            child_lease.target_actor,
        ) != binding.definition.key:
            raise MailboxError("routed-child-lease-mismatch")
        lease_token = object()
        self.__leases_by_token[lease_token] = _ActiveLease(
            binding=binding,
            child=child_lease,
            owner_id=owner_id,
        )
        return RoutedArtifactLease._create(
            facade_token=self.__facade_token,
            lease_token=lease_token,
            route_token=binding.token,
            child=child_lease,
        )

    def read_payload(self, lease: object, *, owner_id: str) -> bytes:
        _, active = self.__owned_child_lease(lease, owner_id=owner_id)
        return active.binding.child.read_payload(active.child, owner_id=owner_id)

    def complete(self, lease: object, *, owner_id: str) -> None:
        lease_token, active = self.__owned_child_lease(lease, owner_id=owner_id)
        active.binding.child.complete(active.child, owner_id=owner_id)
        del self.__leases_by_token[lease_token]

    def release(self, lease: object, *, owner_id: str) -> None:
        lease_token, active = self.__owned_child_lease(lease, owner_id=owner_id)
        active.binding.child.release(active.child, owner_id=owner_id)
        del self.__leases_by_token[lease_token]

    def __owned_child_lease(
        self,
        lease: object,
        *,
        owner_id: str,
    ) -> tuple[object, _ActiveLease]:
        if type(lease) is not RoutedArtifactLease:
            raise MailboxError("routed-lease-invalid")
        try:
            facade_token = lease._facade_token
            route_token = lease._route_token
            lease_token = lease._lease_token
        except AttributeError as error:
            raise MailboxError("routed-lease-invalid") from error
        if facade_token is not self.__facade_token:
            raise MailboxError("routed-lease-origin-mismatch")
        active = self.__leases_by_token.get(lease_token)
        if active is None or route_token is not active.binding.token:
            raise MailboxError("routed-lease-route-mismatch")
        if active.owner_id != owner_id:
            raise MailboxError("routed-lease-owner-mismatch")
        if (
            active.child.message_type,
            active.child.producer_id,
            active.child.target_actor,
        ) != active.binding.definition.key:
            raise MailboxError("routed-lease-route-mismatch")
        return lease_token, active


def create_routed_artifact_mailbox(
    *,
    capability: str,
    routes: Sequence[ArtifactMailboxRoute],
    max_artifact_bytes: int,
) -> RoutedArtifactMailbox:
    """Create a closed, capability-specific facade over independent roots."""
    if not isinstance(capability, str) or capability not in _CAPABILITY_ROUTES:
        raise MailboxError("routed-capability-invalid")
    if isinstance(max_artifact_bytes, bool) or not isinstance(max_artifact_bytes, int):
        raise ValueError("max_artifact_bytes must be positive")
    if max_artifact_bytes <= 0:
        raise ValueError("max_artifact_bytes must be positive")

    try:
        records = tuple(routes)
    except TypeError as error:
        raise MailboxError("routed-route-profile-invalid") from error
    expected_indices = _CAPABILITY_ROUTES[capability]
    expected_keys = {_ROUTES[index].key for index in expected_indices}
    actual_by_key: dict[_RouteKey, ArtifactMailboxRoute] = {}
    for record in records:
        if not isinstance(record, ArtifactMailboxRoute):
            raise MailboxError("routed-route-profile-invalid")
        if not all(
            isinstance(value, str)
            for value in (
                record.message_type,
                record.producer_id,
                record.target_actor,
            )
        ):
            raise MailboxError("routed-route-profile-invalid")
        key = (record.message_type, record.producer_id, record.target_actor)
        if key in actual_by_key:
            raise MailboxError("routed-route-duplicate")
        actual_by_key[key] = record
    if len(records) != len(expected_indices) or set(actual_by_key) != expected_keys:
        raise MailboxError("routed-route-profile-invalid")

    resolved_roots: set[Path] = set()
    ordered_records: list[tuple[int, ArtifactMailboxRoute]] = []
    for index in expected_indices:
        record = actual_by_key[_ROUTES[index].key]
        resolved = _validated_root(record.root)
        if resolved in resolved_roots:
            raise MailboxError("routed-route-root-duplicate")
        resolved_roots.add(resolved)
        ordered_records.append((index, record))

    bindings = tuple(
        (
            index,
            _RouteBinding(
                definition=_ROUTES[index],
                child=ArtifactMailbox(
                    record.root,
                    max_artifact_bytes=max_artifact_bytes,
                ),
                token=object(),
            ),
        )
        for index, record in ordered_records
    )
    return _RoutedArtifactMailboxFacade(
        bindings=bindings,
        capability=capability,
    )


def _validated_root(root: object) -> Path:
    if not isinstance(root, Path):
        raise MailboxError("routed-route-root-invalid")
    if ".." in root.parts:
        raise MailboxError("routed-route-root-alias")
    try:
        candidate = root if root.is_absolute() else Path.cwd() / root
        for component in (candidate, *candidate.parents):
            if component.is_symlink():
                raise MailboxError("routed-route-root-symlink")
        return root.resolve(strict=False)
    except MailboxError:
        raise
    except OSError as error:
        raise MailboxError("routed-route-root-invalid") from error
