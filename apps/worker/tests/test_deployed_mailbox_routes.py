"""T386 acceptance for deployed, role-scoped artifact mailbox routing.

The filesystem roots are deployment capabilities.  These tests therefore enter
through the worker's environment parser and production composition root, rather
than constructing a convenient all-routes mailbox inside one process.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from importlib import import_module
from inspect import signature
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Protocol, cast

import pytest

_RUN_CONFIG_PATH = (
    Path(__file__).resolve().parents[3] / "experiments/configs/m1-synthetic.json"
)
_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
_MODEL_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"

_ROUTE_ENV: Mapping[str, str] = {
    "research-task": "NODETRUST_RESEARCH_TASK_MAILBOX_ROOT",
    "evidence-pack": "NODETRUST_EVIDENCE_PACK_MAILBOX_ROOT",
    "unsigned-claimset": "NODETRUST_UNSIGNED_CLAIMSET_MAILBOX_ROOT",
    "signed-claimset": "NODETRUST_SIGNED_CLAIMSET_MAILBOX_ROOT",
}
_ROUTE_CONTRACT: Mapping[str, tuple[str, str, str]] = {
    "research-task": ("ResearchTask", "planner", "researcher"),
    "evidence-pack": ("EvidencePack", "researcher", "extractor"),
    "unsigned-claimset": ("ClaimSetPayload", "extractor", "claimset-signer"),
    "signed-claimset": (
        "SignedClaimSetReference",
        "claimset-signer",
        "committer",
    ),
}
_ROLE_ROUTES: Mapping[str, tuple[str, ...]] = {
    "planner": ("research-task",),
    "research-worker": ("research-task", "evidence-pack", "unsigned-claimset"),
    "claimset-signer": ("unsigned-claimset", "signed-claimset"),
    "committer": ("signed-claimset",),
    "projector": (),
}
_ROLE_OUTPUTS: Mapping[str, tuple[str, ...]] = {
    "planner": ("research-task",),
    "research-worker": ("evidence-pack", "unsigned-claimset"),
    "claimset-signer": ("signed-claimset",),
    "committer": (),
    "projector": (),
}


class _RuntimeConfig(Protocol):
    role: str


class _RuntimeConfigFactory(Protocol):
    def from_env(self, environ: Mapping[str, str]) -> _RuntimeConfig: ...


class _CheckpointStore(Protocol):
    def probe(self) -> None: ...

    def load(
        self,
        *,
        role: str,
        entity_id: str,
        as_of: date,
    ) -> Mapping[str, object] | None: ...

    def save(
        self,
        *,
        role: str,
        entity_id: str,
        as_of: date,
        checkpoint: Mapping[str, object],
    ) -> None: ...


class _ArtifactReference(Protocol):
    message_type: str
    content_digest: str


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
    ) -> _ArtifactReference: ...

    def claim_next(self, *, target_actor: str, owner_id: str) -> object | None: ...

    def read_payload(self, lease: object, *, owner_id: str) -> bytes: ...

    def release(self, lease: object, *, owner_id: str) -> None: ...

    def complete(self, lease: object, *, owner_id: str) -> None: ...


class _RuntimeSurface(Protocol):
    RuntimeConfig: _RuntimeConfigFactory
    RuntimeConfigurationError: type[Exception]
    RuntimeStartupError: type[Exception]

    def build_production_ports(self, config: _RuntimeConfig) -> Mapping[str, object]: ...


@dataclass(frozen=True, slots=True)
class _RouteObservation:
    message_type: str
    producer_id: str
    target_actor: str
    root: Path


@pytest.mark.parametrize("role", tuple(_ROLE_ROUTES))
def test_t386_each_deployed_role_composes_only_its_owned_roots_and_checkpoint(
    role: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    environ, roots, checkpoint_root = _accepted_environment(
        tmp_path / role,
        role=role,
        signing_key=ed25519_signing_key,
    )
    orchestration = import_module("nodetrust_orchestration")
    real_factory = cast(
        Callable[..., object],
        getattr(orchestration, "create_routed_artifact_mailbox"),
    )
    calls: list[dict[str, object]] = []
    created_mailboxes: list[object] = []

    def observed_factory(**kwargs: object) -> object:
        calls.append(dict(kwargs))
        mailbox = real_factory(**kwargs)
        created_mailboxes.append(mailbox)
        return mailbox

    monkeypatch.setattr(
        orchestration,
        "create_routed_artifact_mailbox",
        observed_factory,
    )

    config = _parse_or_fail(surface, environ, role=role)
    ports = surface.build_production_ports(config)

    if role == "projector":
        assert calls == []
        assert created_mailboxes == []
        assert "mailbox" not in ports
    else:
        assert len(calls) == 1
        assert len(created_mailboxes) == 1
        assert calls[0]["capability"] == role
        observed_routes = {
            _route_observation(route) for route in cast(Sequence[object], calls[0]["routes"])
        }
        expected_routes = {
            _RouteObservation(*_ROUTE_CONTRACT[route_id], roots[route_id])
            for route_id in _ROLE_ROUTES[role]
        }
        assert observed_routes == expected_routes
        mailbox = ports.get("mailbox")
        assert mailbox is created_mailboxes[0], (
            "the deployed role must retain the exact public routed facade it constructed"
        )
        assert all(
            callable(getattr(mailbox, operation, None))
            for operation in ("publish", "claim_next", "read_payload", "release", "complete")
        )

    checkpoint = cast(_CheckpointStore, ports["checkpoint_store"])
    checkpoint.probe()
    durable_value: Mapping[str, object] = {
        "run_id": f"{role}-run",
        "state": "partial",
        "next_options": ["resume_next_run"],
    }
    checkpoint.save(
        role=role,
        entity_id="entity-acme",
        as_of=date(2026, 9, 8),
        checkpoint=durable_value,
    )
    assert checkpoint.load(
        role=role,
        entity_id="entity-acme",
        as_of=date(2026, 9, 8),
    ) == durable_value
    assert any(path.is_file() for path in checkpoint_root.rglob("*"))
    assert checkpoint_root not in roots.values()


@pytest.mark.parametrize(
    ("role", "unowned_route"),
    (
        ("planner", "signed-claimset"),
        ("research-worker", "signed-claimset"),
        ("claimset-signer", "research-task"),
        ("committer", "unsigned-claimset"),
        ("projector", "evidence-pack"),
    ),
)
def test_t386_unowned_route_is_rejected_instead_of_widening_a_process(
    role: str,
    unowned_route: str,
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    environ, _, _ = _accepted_environment(
        tmp_path / role,
        role=role,
        signing_key=ed25519_signing_key,
    )
    extra_root = tmp_path / role / f"unowned-{unowned_route}"
    extra_root.mkdir(parents=True)
    environ[_ROUTE_ENV[unowned_route]] = str(extra_root)

    with pytest.raises(surface.RuntimeConfigurationError) as raised:
        surface.RuntimeConfig.from_env(environ)

    diagnostic = str(raised.value).casefold()
    assert role in diagnostic
    assert unowned_route in diagnostic


@pytest.mark.parametrize(
    ("role", "missing_route"),
    tuple(
        (role, route_id)
        for role, route_ids in _ROLE_ROUTES.items()
        for route_id in route_ids
    ),
)
def test_t386_every_owned_route_is_required_for_its_fixed_role(
    role: str,
    missing_route: str,
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    environ, _, _ = _accepted_environment(
        tmp_path / role,
        role=role,
        signing_key=ed25519_signing_key,
    )
    del environ[_ROUTE_ENV[missing_route]]

    with pytest.raises(surface.RuntimeConfigurationError) as raised:
        surface.RuntimeConfig.from_env(environ)

    diagnostic = str(raised.value).casefold()
    assert role in diagnostic
    assert missing_route in diagnostic


def test_t386_generic_shared_mailbox_root_is_not_a_compatibility_fallback(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    environ, _, _ = _accepted_environment(
        tmp_path / "research-worker",
        role="research-worker",
        signing_key=ed25519_signing_key,
    )
    generic_root = tmp_path / "shared-producer-mailbox"
    generic_root.mkdir()
    environ["NODETRUST_MAILBOX_ROOT"] = str(generic_root)

    with pytest.raises(surface.RuntimeConfigurationError) as raised:
        surface.RuntimeConfig.from_env(environ)

    assert "NODETRUST_MAILBOX_ROOT" in str(raised.value)


@pytest.mark.parametrize(
    ("role", "route_id"),
    tuple(
        (role, route_id)
        for role, route_ids in _ROLE_OUTPUTS.items()
        for route_id in route_ids
    ),
)
@pytest.mark.parametrize("failure", ("unmounted", "read-only"))
def test_t386_unmounted_or_read_only_output_root_fails_startup(
    role: str,
    route_id: str,
    failure: str,
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    environ, roots, _ = _accepted_environment(
        tmp_path / role,
        role=role,
        signing_key=ed25519_signing_key,
    )
    root = roots[route_id]
    if failure == "unmounted":
        root.rmdir()
    else:
        root.chmod(0o555)

    try:
        error = _expect_startup_rejection(surface, environ)
    finally:
        if root.exists():
            root.chmod(0o755)

    diagnostic = str(error).casefold()
    assert route_id in diagnostic
    assert "writ" in diagnostic or "mount" in diagnostic
    if failure == "unmounted":
        assert not root.exists(), "startup must not manufacture a missing mount point"


@pytest.mark.parametrize("role", tuple(_ROLE_ROUTES))
def test_t386_read_only_operational_checkpoint_root_fails_every_role_startup(
    role: str,
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    environ, _, checkpoint_root = _accepted_environment(
        tmp_path / role,
        role=role,
        signing_key=ed25519_signing_key,
    )
    checkpoint_root.chmod(0o555)

    try:
        error = _expect_startup_rejection(surface, environ)
    finally:
        checkpoint_root.chmod(0o755)

    diagnostic = str(error).casefold()
    assert "checkpoint" in diagnostic
    assert "writ" in diagnostic


def test_t386_unmounted_operational_checkpoint_root_is_not_created_at_startup(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    environ, _, checkpoint_root = _accepted_environment(
        tmp_path / "committer",
        role="committer",
        signing_key=ed25519_signing_key,
    )
    checkpoint_root.rmdir()

    error = _expect_startup_rejection(surface, environ)

    assert "checkpoint" in str(error).casefold()
    assert not checkpoint_root.exists(), "startup must not manufacture a missing mount point"


@pytest.mark.parametrize(
    "role",
    tuple(role for role, route_ids in _ROLE_ROUTES.items() if route_ids),
)
def test_t386_operational_checkpoint_cannot_alias_a_typed_mailbox_root(
    role: str,
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    environ, roots, _ = _accepted_environment(
        tmp_path / role,
        role=role,
        signing_key=ed25519_signing_key,
    )
    environ["NODETRUST_OPERATIONAL_CHECKPOINT_ROOT"] = str(
        roots[_ROLE_ROUTES[role][0]]
    )

    error = _expect_startup_rejection(surface, environ)

    diagnostic = str(error).casefold()
    assert "checkpoint" in diagnostic
    assert "alias" in diagnostic or "distinct" in diagnostic


def test_t386_planner_has_publish_only_mailbox_and_projector_has_no_mailbox_input(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    planner_environ, _, _ = _accepted_environment(
        tmp_path / "planner",
        role="planner",
        signing_key=ed25519_signing_key,
    )
    planner_ports = surface.build_production_ports(
        _parse_or_fail(surface, planner_environ, role="planner")
    )
    planner_mailbox = cast(_RoutedMailbox, planner_ports["mailbox"])
    orchestration = import_module("nodetrust_orchestration")

    with pytest.raises(getattr(orchestration, "MailboxError")):
        planner_mailbox.claim_next(
            target_actor="researcher",
            owner_id="planner-must-not-consume",
        )

    projector_environ, _, _ = _accepted_environment(
        tmp_path / "projector",
        role="projector",
        signing_key=ed25519_signing_key,
    )
    projector_ports = surface.build_production_ports(
        _parse_or_fail(surface, projector_environ, role="projector")
    )
    assert "mailbox" not in projector_ports
    assert "input_mailbox" not in planner_ports
    assert "input_mailbox" not in projector_ports


def test_t386_adjacent_runtime_reconstruction_preserves_durable_queue_transitions(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    shared_routes = _all_route_roots(tmp_path / "typed-routes")
    planner_environ, _, _ = _accepted_environment(
        tmp_path / "planner",
        role="planner",
        signing_key=ed25519_signing_key,
        route_roots=shared_routes,
    )
    planner_ports = surface.build_production_ports(
        _parse_or_fail(surface, planner_environ, role="planner")
    )
    planner_mailbox = cast(_RoutedMailbox, planner_ports["mailbox"])
    payload = _research_task_payload()
    reference = planner_mailbox.publish(
        message_type="ResearchTask",
        payload=payload,
        producer_id="planner",
        target_actor="researcher",
        entity_id="00000000-0000-0000-0000-000000000103",
        ordering_key="2026-09-08-entity-acme-task-1",
    )
    del planner_mailbox, planner_ports

    researcher_environ, _, _ = _accepted_environment(
        tmp_path / "research-worker",
        role="research-worker",
        signing_key=ed25519_signing_key,
        route_roots=shared_routes,
    )
    researcher_ports = surface.build_production_ports(
        _parse_or_fail(surface, researcher_environ, role="research-worker")
    )
    researcher_mailbox = cast(_RoutedMailbox, researcher_ports["mailbox"])
    owner = "research-worker-runtime-after-restart"
    first_lease = researcher_mailbox.claim_next(target_actor="researcher", owner_id=owner)
    assert first_lease is not None
    assert researcher_mailbox.read_payload(first_lease, owner_id=owner) == payload
    researcher_mailbox.release(first_lease, owner_id=owner)

    retried_lease = researcher_mailbox.claim_next(target_actor="researcher", owner_id=owner)
    assert retried_lease is not None
    assert researcher_mailbox.read_payload(retried_lease, owner_id=owner) == payload
    researcher_mailbox.complete(retried_lease, owner_id=owner)
    assert researcher_mailbox.claim_next(target_actor="researcher", owner_id=owner) is None
    assert reference.message_type == "ResearchTask"
    assert reference.content_digest.startswith("sha256:")


def test_t386_service_mode_survives_idle_polls_until_injected_stop_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_module = _runtime_module()
    run_service = getattr(runtime_module, "run_service")
    parameters = signature(run_service).parameters
    assert "stop_requested" in parameters, (
        "service mode needs an injectable process-stop boundary for deterministic tests"
    )
    assert "stop_after_idle" not in parameters, (
        "an idle poll is normal service state and must not be an exit condition"
    )

    processed: Mapping[str, object] = {
        "run_id": "run-after-idle",
        "state": "processed",
    }
    queued: list[Mapping[str, object] | None] = [None, processed, None]
    poll_count = 0

    def run_once(_runtime: object) -> Mapping[str, object] | None:
        nonlocal poll_count
        poll_count += 1
        if poll_count > len(queued):
            raise AssertionError("service ignored the injected stop boundary")
        return queued[poll_count - 1]

    def stop_requested() -> bool:
        return poll_count >= len(queued)

    monkeypatch.setattr(runtime_module, "run_once", run_once)
    runtime = SimpleNamespace(config=SimpleNamespace(poll_seconds=0.0))

    outcomes = run_service(runtime, stop_requested=stop_requested)

    assert poll_count == 3
    assert tuple(outcomes) == (processed,)


def _surface() -> _RuntimeSurface:
    return cast(_RuntimeSurface, _runtime_module())


def _runtime_module() -> ModuleType:
    return import_module("nodetrust_worker.runtime")


def _parse_or_fail(
    surface: _RuntimeSurface,
    environ: Mapping[str, str],
    *,
    role: str,
) -> _RuntimeConfig:
    try:
        return surface.RuntimeConfig.from_env(environ)
    except surface.RuntimeConfigurationError as error:
        pytest.fail(
            f"{role} must accept exactly its mounted typed roots: {error}",
            pytrace=False,
        )


def _expect_startup_rejection(
    surface: _RuntimeSurface,
    environ: Mapping[str, str],
) -> Exception:
    with pytest.raises(
        (surface.RuntimeConfigurationError, surface.RuntimeStartupError)
    ) as raised:
        config = surface.RuntimeConfig.from_env(environ)
        surface.build_production_ports(config)
    return raised.value


def _route_observation(route: object) -> _RouteObservation:
    return _RouteObservation(
        message_type=cast(str, getattr(route, "message_type")),
        producer_id=cast(str, getattr(route, "producer_id")),
        target_actor=cast(str, getattr(route, "target_actor")),
        root=cast(Path, getattr(route, "root")),
    )


def _accepted_environment(
    base: Path,
    *,
    role: str,
    signing_key: Path,
    route_roots: Mapping[str, Path] | None = None,
) -> tuple[dict[str, str], Mapping[str, Path], Path]:
    roots = dict(route_roots or _all_route_roots(base / "typed-routes"))
    checkpoint_root = base / "operational-checkpoint"
    checkpoint_root.mkdir(parents=True, exist_ok=True)
    environ = {
        "NODETRUST_WORKER_ROLE": role,
        "NODETRUST_WORKER_MODE": "once",
        "NODETRUST_ENTITY_ID": "entity-acme",
        "NODETRUST_AS_OF": "2026-09-08",
        "NODETRUST_WORKER_POLL_SECONDS": "0",
        "NODETRUST_OPERATIONAL_CHECKPOINT_ROOT": str(checkpoint_root),
    }
    environ.update(
        {
            _ROUTE_ENV[route_id]: str(roots[route_id])
            for route_id in _ROLE_ROUTES[role]
        }
    )
    role_environment: Mapping[str, Mapping[str, str]] = {
        "planner": {
            "NODETRUST_PLANNER_DATABASE_URL": "postgresql://nodetrust_planner@db/nodetrust",
            "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST": (
                "https://planner-model.internal/v1"
            ),
            "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
            "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
            "NODETRUST_PLANNER_API_KEY": "planner-api-key-for-t452",
        },
        "research-worker": {
            "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST": "https://source.internal/v1",
            "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST": (
                "https://extractor-model.internal/v1"
            ),
            "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
            "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
            "NODETRUST_EXTRACTOR_API_KEY": "extractor-api-key-for-t452",
        },
        "claimset-signer": {
            "NODETRUST_SIGNING_KEY_ID": "claimset-2026-09",
            "NODETRUST_SIGNING_KEY_PATH": str(signing_key),
        },
        "committer": {
            "NODETRUST_COMMITTER_DATABASE_URL": (
                "postgresql://nodetrust_committer@db/nodetrust"
            ),
            "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": (
                "https://judge-model.internal/v1"
            ),
            "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
            "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
            "NODETRUST_JUDGE_API_KEY": "judge-api-key-for-t452",
        },
        "projector": {
            "NODETRUST_PROJECTOR_DATABASE_URL": (
                "postgresql://nodetrust_projector@db/nodetrust"
            ),
            "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST": "bolt://neo4j.internal:7687",
            "NODETRUST_GRAPH_USERNAME": "nodetrust_projector",
            "NODETRUST_GRAPH_PASSWORD": "projection-secret",
        },
    }
    environ.update(role_environment[role])
    if role == "research-worker":
        retained_blob_root = base / "retained-blobs"
        retained_blob_root.mkdir(parents=True, exist_ok=True)
        environ["NODETRUST_RETAINED_BLOB_ROOT"] = str(retained_blob_root)
    return environ, roots, checkpoint_root


def _all_route_roots(base: Path) -> Mapping[str, Path]:
    roots = {route_id: base / route_id for route_id in _ROUTE_ENV}
    for root in roots.values():
        root.mkdir(parents=True, exist_ok=True)
    return roots


def _research_task_payload() -> bytes:
    value = {
        "allowed_sources": ["government-primary"],
        "as_of": "2026-09-08",
        "budget": {
            "max_cost_usd": 1.0,
            "max_tokens_in": 500,
            "max_tokens_out": 250,
            "max_tool_calls": 2,
            "max_wall_seconds": 30,
        },
        "entity_id": "00000000-0000-0000-0000-000000000103",
        "predicate_scope": ["LEGAL_NAME"],
        "question": "Confirm the current legal name from a primary government source.",
        "reason": "overdue",
        "run_id": "00000000-0000-0000-0000-000000000101",
        "seed": 7,
        "task_id": "00000000-0000-0000-0000-000000000102",
    }
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode()
