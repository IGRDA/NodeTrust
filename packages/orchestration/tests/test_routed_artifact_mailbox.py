"""Contract tests for least-privilege Producer artifact routes (ARC-010)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

import nodetrust_orchestration as orchestration
import pytest
from nodetrust_orchestration import ArtifactMailbox, MailboxError

_Route = tuple[str, str, str, str]

_ROUTES: tuple[_Route, ...] = (
    ("ResearchTask", "planner", "researcher", "research-task"),
    ("EvidencePack", "researcher", "extractor", "evidence-pack"),
    ("ClaimSetPayload", "extractor", "claimset-signer", "unsigned-claimset"),
    (
        "SignedClaimSetReference",
        "claimset-signer",
        "committer",
        "signed-claimset",
    ),
)
_CAPABILITY_ROUTES = {
    "planner": (0,),
    "research-worker": (0, 1, 2),
    "claimset-signer": (2, 3),
    "committer": (3,),
}
_PUBLISH_RIGHTS = {
    "planner": frozenset({0}),
    "research-worker": frozenset({1, 2}),
    "claimset-signer": frozenset({3}),
    "committer": frozenset(),
}
_CONSUME_RIGHTS = {
    "planner": frozenset(),
    "research-worker": frozenset({0, 1}),
    "claimset-signer": frozenset({2}),
    "committer": frozenset({3}),
}
_HANDOFFS = (
    (0, "planner", "research-worker"),
    (1, "research-worker", "research-worker"),
    (2, "research-worker", "claimset-signer"),
    (3, "claimset-signer", "committer"),
)
_PUBLIC_METHODS = {"claim_next", "complete", "publish", "read_payload", "release"}
_FORBIDDEN_STORAGE_MEMBERS = {
    "artifact_lease",
    "artifact_mailbox",
    "list_ready",
    "mailbox",
    "mailboxes",
    "root",
    "roots",
    "route",
    "routes",
}


class _Reference(Protocol):
    message_type: str
    producer_id: str
    target_actor: str


class _RoutedMailbox(Protocol):
    def publish(
        self,
        *,
        message_type: str,
        payload: bytes,
        producer_id: str,
        target_actor: str,
        entity_id: str,
        ordering_key: str,
    ) -> _Reference: ...

    def claim_next(self, *, target_actor: str, owner_id: str) -> object | None: ...

    def read_payload(self, lease: object, *, owner_id: str) -> bytes: ...

    def complete(self, lease: object, *, owner_id: str) -> None: ...

    def release(self, lease: object, *, owner_id: str) -> None: ...


class _RouteFactory(Protocol):
    def __call__(
        self,
        *,
        message_type: str,
        producer_id: str,
        target_actor: str,
        root: Path,
    ) -> object: ...


class _MailboxFactory(Protocol):
    def __call__(
        self,
        *,
        capability: str,
        routes: Sequence[object],
        max_artifact_bytes: int,
    ) -> _RoutedMailbox: ...


@dataclass(frozen=True)
class _PublicApi:
    route: _RouteFactory
    lease_type: type[object]
    mailbox_protocol: type[object]
    create: _MailboxFactory


def _public_api() -> _PublicApi:
    names = (
        "ArtifactMailboxRoute",
        "RoutedArtifactLease",
        "RoutedArtifactMailbox",
        "create_routed_artifact_mailbox",
    )
    missing = tuple(name for name in names if not hasattr(orchestration, name))
    assert not missing, (
        "ARC-010 capability-routed mailbox contract is absent: " + ", ".join(missing)
    )
    return _PublicApi(
        route=cast(_RouteFactory, getattr(orchestration, "ArtifactMailboxRoute")),
        lease_type=cast(type[object], getattr(orchestration, "RoutedArtifactLease")),
        mailbox_protocol=cast(
            type[object], getattr(orchestration, "RoutedArtifactMailbox")
        ),
        create=cast(
            _MailboxFactory, getattr(orchestration, "create_routed_artifact_mailbox")
        ),
    )


def _route_record(
    api: _PublicApi,
    base: Path,
    index: int,
    *,
    message_type: str | None = None,
    producer_id: str | None = None,
    target_actor: str | None = None,
    root: Path | None = None,
) -> object:
    expected_type, expected_producer, expected_actor, directory = _ROUTES[index]
    return api.route(
        message_type=message_type or expected_type,
        producer_id=producer_id or expected_producer,
        target_actor=target_actor or expected_actor,
        root=root or base / directory,
    )


def _route_records(
    api: _PublicApi, base: Path, capability: str
) -> tuple[object, ...]:
    return tuple(
        _route_record(api, base, index) for index in _CAPABILITY_ROUTES[capability]
    )


def _mailbox(api: _PublicApi, base: Path, capability: str) -> _RoutedMailbox:
    return api.create(
        capability=capability,
        routes=_route_records(api, base, capability),
        max_artifact_bytes=4_096,
    )


def _publish(
    mailbox: _RoutedMailbox,
    route: _Route,
    payload: bytes,
    *,
    suffix: str = "1",
) -> _Reference:
    message_type, producer_id, target_actor, _ = route
    return mailbox.publish(
        message_type=message_type,
        payload=payload,
        producer_id=producer_id,
        target_actor=target_actor,
        entity_id=f"entity-{suffix}",
        ordering_key=f"0001:{suffix}",
    )


def _files_beneath(root: Path) -> tuple[tuple[str, bytes], ...]:
    if not root.exists():
        return ()
    return tuple(
        (path.relative_to(root).as_posix(), path.read_bytes())
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.is_symlink()
    )


def _all_roots(base: Path) -> tuple[Path, ...]:
    return tuple(base / route[3] for route in _ROUTES)


def test_public_factory_returns_narrow_protocol_facades_without_storage_handles(
    tmp_path: Path,
) -> None:
    api = _public_api()
    route = _route_records(api, tmp_path, "research-worker")[0]

    assert getattr(api.mailbox_protocol, "_is_protocol", False) is True
    assert {
        name
        for name in api.mailbox_protocol.__dict__
        if not name.startswith("_")
    } == _PUBLIC_METHODS
    assert {
        name for name in dir(route) if not name.startswith("_")
    } == {"message_type", "producer_id", "root", "target_actor"}
    with pytest.raises((AttributeError, TypeError)):
        setattr(route, "message_type", "Other")
    assert not any(hasattr(route, member) for member in {"mailbox", "artifact_mailbox"})
    assert all(len(indices) < len(_ROUTES) for indices in _CAPABILITY_ROUTES.values())

    for capability in _CAPABILITY_ROUTES:
        mailbox = _mailbox(api, tmp_path, capability)
        assert not isinstance(mailbox, ArtifactMailbox)
        assert not any(hasattr(mailbox, member) for member in _FORBIDDEN_STORAGE_MEMBERS)


@pytest.mark.parametrize("capability", tuple(_CAPABILITY_ROUTES))
@pytest.mark.parametrize(
    "mutation",
    ("missing", "extra-unowned", "extra-unknown", "duplicate", "wrong-tuple"),
)
def test_each_capability_requires_its_exact_closed_route_profile(
    tmp_path: Path,
    capability: str,
    mutation: str,
) -> None:
    api = _public_api()
    records = list(_route_records(api, tmp_path, capability))

    with pytest.raises(MailboxError):
        if mutation == "missing":
            records.pop()
        elif mutation == "extra-unowned":
            unowned = next(
                index
                for index in range(len(_ROUTES))
                if index not in _CAPABILITY_ROUTES[capability]
            )
            records.append(_route_record(api, tmp_path, unowned))
        elif mutation == "extra-unknown":
            records.append(
                api.route(
                    message_type="OtherArtifact",
                    producer_id="other-producer",
                    target_actor="other-consumer",
                    root=tmp_path / "other-artifact",
                )
            )
        elif mutation == "duplicate":
            records.append(records[0])
        else:
            first_index = _CAPABILITY_ROUTES[capability][0]
            records[0] = _route_record(
                api, tmp_path, first_index, producer_id="wrong-producer"
            )
        api.create(
            capability=capability,
            routes=records,
            max_artifact_bytes=4_096,
        )


def test_unknown_capability_is_rejected(tmp_path: Path) -> None:
    api = _public_api()
    with pytest.raises(MailboxError):
        api.create(
            capability="all-mailboxes",
            routes=_route_records(api, tmp_path, "planner"),
            max_artifact_bytes=4_096,
        )


@pytest.mark.parametrize("capability", tuple(_CAPABILITY_ROUTES))
def test_no_process_capability_accepts_all_four_roots(
    tmp_path: Path,
    capability: str,
) -> None:
    api = _public_api()
    all_routes = tuple(
        _route_record(api, tmp_path, index) for index in range(len(_ROUTES))
    )

    with pytest.raises(MailboxError):
        api.create(
            capability=capability,
            routes=all_routes,
            max_artifact_bytes=4_096,
        )


@pytest.mark.parametrize("alias_kind", ("same", "dotdot", "symlink"))
def test_capability_rejects_duplicate_or_resolved_equivalent_roots(
    tmp_path: Path,
    alias_kind: str,
) -> None:
    api = _public_api()
    capability = "research-worker"
    records = list(_route_records(api, tmp_path, capability))
    first_root = tmp_path / _ROUTES[0][3]
    first_root.mkdir()
    for index in _CAPABILITY_ROUTES[capability][1:]:
        (tmp_path / _ROUTES[index][3]).mkdir()

    if alias_kind == "same":
        alias = first_root
    elif alias_kind == "dotdot":
        (tmp_path / "path-segment").mkdir()
        alias = tmp_path / "path-segment" / ".." / first_root.name
    else:
        alias = tmp_path / "research-task-alias"
        alias.symlink_to(first_root, target_is_directory=True)

    records[1] = _route_record(api, tmp_path, 1, root=alias)
    with pytest.raises(MailboxError):
        api.create(
            capability=capability,
            routes=records,
            max_artifact_bytes=4_096,
        )


@pytest.mark.parametrize(
    ("route_index", "publisher_capability", "consumer_capability"),
    _HANDOFFS,
    ids=("research-task", "evidence-pack", "unsigned-claimset", "signed-claimset"),
)
def test_exact_handoff_crosses_only_its_adjacent_process_facades(
    tmp_path: Path,
    route_index: int,
    publisher_capability: str,
    consumer_capability: str,
) -> None:
    api = _public_api()
    publisher = _mailbox(api, tmp_path, publisher_capability)
    consumer = _mailbox(api, tmp_path, consumer_capability)
    route = _ROUTES[route_index]
    payload = f"{route[0]}:payload".encode()

    reference = _publish(publisher, route, payload)
    lease = consumer.claim_next(target_actor=route[2], owner_id="consumer-1")

    assert reference.message_type == route[0]
    assert reference.producer_id == route[1]
    assert reference.target_actor == route[2]
    assert lease is not None
    assert isinstance(lease, api.lease_type)
    assert consumer.read_payload(lease, owner_id="consumer-1") == payload
    consumer.complete(lease, owner_id="consumer-1")
    assert consumer.claim_next(target_actor=route[2], owner_id="consumer-2") is None


@pytest.mark.parametrize("capability", tuple(_CAPABILITY_ROUTES))
def test_capability_rejects_every_unowned_operation_before_child_touch(
    tmp_path: Path,
    capability: str,
) -> None:
    api = _public_api()
    mailbox = _mailbox(api, tmp_path, capability)
    roots = _all_roots(tmp_path)
    before = tuple(_files_beneath(root) for root in roots)

    for index, route in enumerate(_ROUTES):
        if index not in _PUBLISH_RIGHTS[capability]:
            with pytest.raises(MailboxError):
                _publish(mailbox, route, b"must-not-be-written", suffix=str(index))
        if index not in _CONSUME_RIGHTS[capability]:
            with pytest.raises(MailboxError):
                mailbox.claim_next(target_actor=route[2], owner_id="wrong-capability")

    with pytest.raises(MailboxError):
        mailbox.claim_next(target_actor="unknown-actor", owner_id="wrong-capability")
    assert tuple(_files_beneath(root) for root in roots) == before


@pytest.mark.parametrize(
    ("route_index", "capability"),
    tuple((route_index, publisher) for route_index, publisher, _ in _HANDOFFS),
    ids=("research-task", "evidence-pack", "unsigned-claimset", "signed-claimset"),
)
def test_owned_publication_still_requires_the_exact_publisher_and_consumer(
    tmp_path: Path,
    route_index: int,
    capability: str,
) -> None:
    api = _public_api()
    mailbox = _mailbox(api, tmp_path, capability)
    message_type, producer_id, target_actor, _ = _ROUTES[route_index]
    before = tuple(_files_beneath(root) for root in _all_roots(tmp_path))

    for wrong_producer, wrong_actor in (
        (f"not-{producer_id}", target_actor),
        (producer_id, f"not-{target_actor}"),
    ):
        with pytest.raises(MailboxError):
            mailbox.publish(
                message_type=message_type,
                payload=b"must-not-be-written",
                producer_id=wrong_producer,
                target_actor=wrong_actor,
                entity_id="entity-invalid",
                ordering_key="0000:invalid",
            )

    assert tuple(_files_beneath(root) for root in _all_roots(tmp_path)) == before


def test_lease_is_opaque_owner_and_originating_router_bound(tmp_path: Path) -> None:
    api = _public_api()
    planner = _mailbox(api, tmp_path, "planner")
    first_consumer = _mailbox(api, tmp_path, "research-worker")
    second_consumer = _mailbox(api, tmp_path, "research-worker")
    _publish(planner, _ROUTES[0], b"research task")
    lease = first_consumer.claim_next(
        target_actor="researcher", owner_id="researcher-1"
    )
    assert lease is not None
    assert not any(hasattr(lease, member) for member in _FORBIDDEN_STORAGE_MEMBERS)

    for operation in (
        second_consumer.read_payload,
        second_consumer.complete,
        second_consumer.release,
    ):
        with pytest.raises(MailboxError):
            operation(lease, owner_id="researcher-1")
    for operation in (
        first_consumer.read_payload,
        first_consumer.complete,
        first_consumer.release,
    ):
        with pytest.raises(MailboxError):
            operation(lease, owner_id="researcher-2")

    assert first_consumer.read_payload(lease, owner_id="researcher-1") == b"research task"
    first_consumer.release(lease, owner_id="researcher-1")
    reclaimed = second_consumer.claim_next(
        target_actor="researcher", owner_id="researcher-2"
    )
    assert reclaimed is not None
    assert second_consumer.read_payload(reclaimed, owner_id="researcher-2") == b"research task"
    second_consumer.complete(reclaimed, owner_id="researcher-2")


def test_signer_and_committer_cannot_inspect_earlier_mailbox_classes(
    tmp_path: Path,
) -> None:
    api = _public_api()
    planner = _mailbox(api, tmp_path, "planner")
    signer = _mailbox(api, tmp_path, "claimset-signer")
    committer = _mailbox(api, tmp_path, "committer")
    _publish(planner, _ROUTES[0], b"attacker-controlled research task")

    for restricted in (signer, committer):
        for actor in ("researcher", "extractor"):
            with pytest.raises(MailboxError):
                restricted.claim_next(target_actor=actor, owner_id="restricted-role")

    research = _mailbox(api, tmp_path, "research-worker")
    lease = research.claim_next(target_actor="researcher", owner_id="researcher-1")
    assert lease is not None
    assert research.read_payload(lease, owner_id="researcher-1") == (
        b"attacker-controlled research task"
    )


def test_four_handoffs_round_trip_through_adjacent_least_privilege_facades(
    tmp_path: Path,
) -> None:
    api = _public_api()
    facades = {
        capability: _mailbox(api, tmp_path, capability)
        for capability in _CAPABILITY_ROUTES
    }
    roots = _all_roots(tmp_path)
    assert len({root.resolve() for root in roots}) == len(_ROUTES)
    payload = b'{"research_task":"task-1"}'

    for index, publisher_capability, consumer_capability in _HANDOFFS:
        route = _ROUTES[index]
        before = tuple(_files_beneath(root) for root in roots)
        _publish(facades[publisher_capability], route, payload, suffix=str(index))
        after_publish = tuple(_files_beneath(root) for root in roots)
        changed_roots = {
            changed_index
            for changed_index, (old, new) in enumerate(zip(before, after_publish))
            if old != new
        }
        assert changed_roots == {index}

        consumer = facades[consumer_capability]
        owner = f"{route[2]}-worker"
        lease = consumer.claim_next(target_actor=route[2], owner_id=owner)
        assert lease is not None
        assert consumer.read_payload(lease, owner_id=owner) == payload
        consumer.complete(lease, owner_id=owner)
        payload += f"|{route[0]}-handled".encode()
