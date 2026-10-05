"""Acceptance tests for the MIL-1 capability-specific worker composition."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from importlib import import_module
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast

import pytest

JsonRecord = Mapping[str, object]
_RUN_CONFIG_PATH = (
    Path(__file__).resolve().parents[3] / "experiments/configs/m1-synthetic.json"
)
_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
_MODEL_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"


class _ArtifactReference(Protocol):
    artifact_id: str
    content_digest: str
    producer_id: str
    target_actor: str


class _ArtifactMailbox(Protocol):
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

    def list_ready(self, *, target_actor: str) -> tuple[_ArtifactReference, ...]: ...

    def claim_next(
        self,
        *,
        target_actor: str,
        owner_id: str,
    ) -> _ArtifactReference | None: ...

    def complete(self, lease: object, *, owner_id: str) -> None: ...


class _ArtifactMailboxFactory(Protocol):
    def __call__(
        self,
        root: Path,
        *,
        max_artifact_bytes: int,
    ) -> _ArtifactMailbox: ...


class _RuntimeConfig(Protocol):
    role: str
    mode: str
    entity_id: str
    as_of: date
    database_url: str | None
    signing_key_path: Path | None
    egress_allowlist: Sequence[str]


class _RuntimeConfigFactory(Protocol):
    def from_env(self, environ: Mapping[str, str]) -> _RuntimeConfig: ...


class _ComposedRuntime(Protocol):
    role: str
    capability_names: Sequence[str]


class _RuntimeSurface(Protocol):
    RuntimeConfig: _RuntimeConfigFactory
    RuntimeConfigurationError: type[Exception]
    RuntimeStartupError: type[Exception]

    def compose_runtime(
        self,
        config: _RuntimeConfig,
        ports: Mapping[str, object],
    ) -> _ComposedRuntime: ...

    def run_once(self, runtime: _ComposedRuntime) -> JsonRecord | None: ...

    def run_service(
        self,
        runtime: _ComposedRuntime,
        *,
        stop_requested: Callable[[], bool],
    ) -> Sequence[JsonRecord]: ...

    def dispatch_role(self, role: str) -> int: ...


class _HealthyPort:
    def __init__(self) -> None:
        self.probes = 0

    def probe(self) -> None:
        self.probes += 1


class _UnavailablePort:
    def probe(self) -> None:
        raise ConnectionError("configured dependency is unavailable")


class _FileCheckpointStore:
    """Injected test adapter; the worker only sequences this public port."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self.probes = 0

    def probe(self) -> None:
        self.probes += 1
        self._root.mkdir(parents=True, exist_ok=True)

    def load(self, *, role: str, entity_id: str, as_of: date) -> JsonRecord | None:
        path = self._path(role=role, entity_id=entity_id, as_of=as_of)
        if not path.is_file():
            return None
        value: object = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("checkpoint must be a JSON object")
        return cast(JsonRecord, value)

    def save(
        self,
        *,
        role: str,
        entity_id: str,
        as_of: date,
        checkpoint: JsonRecord,
    ) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        self._path(role=role, entity_id=entity_id, as_of=as_of).write_text(
            json.dumps(dict(checkpoint), sort_keys=True),
            encoding="utf-8",
        )

    def _path(self, *, role: str, entity_id: str, as_of: date) -> Path:
        return self._root / f"{role}-{entity_id}-{as_of.isoformat()}.json"


class _QueueRunner:
    def __init__(self, outcomes: Sequence[JsonRecord | None]) -> None:
        self._outcomes = list(outcomes)
        self.resume_inputs: list[JsonRecord | None] = []

    def run_once(self, resume_from: JsonRecord | None) -> JsonRecord | None:
        self.resume_inputs.append(resume_from)
        if not self._outcomes:
            return None
        return self._outcomes.pop(0)


class _ResumeAwareRunner:
    def __init__(self) -> None:
        self.resume_inputs: list[JsonRecord | None] = []

    def run_once(self, resume_from: JsonRecord | None) -> JsonRecord:
        self.resume_inputs.append(resume_from)
        if resume_from is None:
            return {
                "run_id": "run-partial-1",
                "predecessor_run_id": None,
                "state": "partial",
                "remaining_work": ["source-overdue"],
                "open_questions": ["Check the overdue approved source."],
                "next_options": ["resume_next_run"],
            }
        return {
            "run_id": "run-partial-2",
            "predecessor_run_id": resume_from["run_id"],
            "state": "partial",
            "remaining_work": ["source-overdue"],
            "open_questions": ["Check the overdue approved source."],
            "next_options": ["resume_next_run"],
        }


def test_declared_role_console_entry_points_dispatch_through_runtime_with_fixed_roles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    try:
        package = distribution("nodetrust-worker")
    except PackageNotFoundError:
        pytest.fail("T261 requires the installed nodetrust-worker distribution", pytrace=False)

    entry_points = {
        entry_point.name: entry_point
        for entry_point in package.entry_points
        if entry_point.group == "console_scripts"
    }
    expected_roles = {
        "nodetrust-claimset-signer": "claimset-signer",
        "nodetrust-committer": "committer",
        "nodetrust-planner": "planner",
        "nodetrust-projector": "projector",
        "nodetrust-research-worker": "research-worker",
    }
    assert set(entry_points) == set(expected_roles) | {"nodetrust-workbench-worker"}

    runtime = _surface()
    dispatched_roles: list[str] = []
    sentinel = 73

    def fake_dispatch_role(role: str) -> int:
        dispatched_roles.append(role)
        return sentinel

    monkeypatch.setattr(runtime, "dispatch_role", fake_dispatch_role)
    monkeypatch.setenv("NODETRUST_WORKER_ROLE", "attacker-selected-role")
    for command, expected_role in expected_roles.items():
        entry_point = entry_points[command].load()
        assert callable(entry_point)
        dispatch_count = len(dispatched_roles)
        assert entry_point() == sentinel, (
            f"{command} must return nodetrust_worker.runtime.dispatch_role's result"
        )
        assert dispatched_roles[dispatch_count:] == [expected_role], (
            f"{command} must dispatch exactly its fixed {expected_role!r} role"
        )

    assert dispatched_roles == list(expected_roles.values())


def test_worker_distribution_declares_orchestration_mailbox_dependency() -> None:
    requirements = distribution("nodetrust-worker").requires or ()
    names = {
        requirement.partition(";")[0]
        .partition("[")[0]
        .partition("==")[0]
        .strip()
        .lower()
        .replace("_", "-")
        for requirement in requirements
    }

    assert "nodetrust-orchestration" in names


def test_explicit_environment_composes_each_role_with_only_allowed_credentials_and_egress(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    signing_key = ed25519_signing_key
    cases: tuple[tuple[str, dict[str, str], str | None, tuple[str, ...], Path | None], ...] = (
        (
            "planner",
            {
                "NODETRUST_PLANNER_DATABASE_URL": "postgresql://planner@db/nodetrust",
                "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST": "https://planner-model.test",
            },
            "postgresql://planner@db/nodetrust",
            ("https://planner-model.test",),
            None,
        ),
        (
            "research-worker",
            {
                "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST": "https://source.test",
                "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST": "https://extract.test",
            },
            None,
            ("https://extract.test", "https://source.test"),
            None,
        ),
        (
            "claimset-signer",
            {
                "NODETRUST_SIGNING_KEY_ID": "claimset-2026-09",
                "NODETRUST_SIGNING_KEY_PATH": str(signing_key),
            },
            None,
            (),
            signing_key,
        ),
        (
            "committer",
            {
                "NODETRUST_COMMITTER_DATABASE_URL": "postgresql://committer@db/nodetrust",
                "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": "https://judge-model.test",
            },
            "postgresql://committer@db/nodetrust",
            ("https://judge-model.test",),
            None,
        ),
        (
            "projector",
            {
                "NODETRUST_PROJECTOR_DATABASE_URL": "postgresql://projector@db/nodetrust",
                "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST": "bolt://neo4j.test:7687",
                "NODETRUST_GRAPH_USERNAME": "nodetrust_projector",
                "NODETRUST_GRAPH_PASSWORD": "projection-secret",
            },
            "postgresql://projector@db/nodetrust",
            ("bolt://neo4j.test:7687",),
            None,
        ),
    )

    for role, additions, database_url, egress, signing_key_path in cases:
        environ = _base_environ(tmp_path / role, role=role, mode="once")
        environ.update(additions)
        config = surface.RuntimeConfig.from_env(environ)

        assert config.role == role
        assert config.mode == "once"
        assert config.entity_id == "entity-acme"
        assert config.as_of == date(2026, 7, 8)
        assert config.database_url == database_url
        assert tuple(sorted(config.egress_allowlist)) == tuple(sorted(egress))
        assert config.signing_key_path == signing_key_path


def test_forbidden_or_ambiguous_capabilities_fail_closed_during_configuration(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    signing_key = ed25519_signing_key
    cases: tuple[tuple[dict[str, str], str], ...] = (
        ({}, "role"),
        (
            _environment_with(
                _base_environ(tmp_path / "research-db", role="research-worker"),
                DATABASE_URL="postgresql://generic@db/nodetrust",
                NODETRUST_SOURCE_ENDPOINT_ALLOWLIST="https://source.test",
                NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST="https://extract.test",
            ),
            "database",
        ),
        (
            _environment_with(
                _base_environ(tmp_path / "signer-egress", role="claimset-signer"),
                NODETRUST_SIGNING_KEY_ID="claimset-2026-09",
                NODETRUST_SIGNING_KEY_PATH=str(signing_key),
                HTTPS_PROXY="http://proxy.test:8080",
            ),
            "egress",
        ),
        (
            _environment_with(
                _base_environ(tmp_path / "planner-fetch", role="planner"),
                NODETRUST_PLANNER_DATABASE_URL="postgresql://planner@db/nodetrust",
                NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST="https://planner-model.test",
                NODETRUST_SOURCE_ENDPOINT_ALLOWLIST="https://source.test",
            ),
            "source",
        ),
        (
            _environment_with(
                _base_environ(tmp_path / "committer-fetch", role="committer"),
                NODETRUST_COMMITTER_DATABASE_URL="postgresql://committer@db/nodetrust",
                NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST="https://judge-model.test",
                NODETRUST_SOURCE_ENDPOINT_ALLOWLIST="https://source.test",
            ),
            "source",
        ),
        (
            _environment_with(
                _base_environ(tmp_path / "committer-open", role="committer"),
                NODETRUST_COMMITTER_DATABASE_URL="postgresql://committer@db/nodetrust",
                NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST="https://judge-model.test",
                NODETRUST_ALLOW_UNRESTRICTED_EGRESS="true",
            ),
            "egress",
        ),
    )

    for environ, expected_detail in cases:
        with pytest.raises(surface.RuntimeConfigurationError) as raised:
            surface.RuntimeConfig.from_env(environ)
        assert expected_detail in str(raised.value).lower()


def test_t334_arc_003_orchestration_mailbox_handoff_uses_canonical_researcher_actor(
    tmp_path: Path,
) -> None:
    mailbox_root = tmp_path / "mailbox"
    payload = b'{"entity_id":"entity-acme","task_id":"task-1"}'

    planner_mailbox = _artifact_mailbox(mailbox_root)
    reference = planner_mailbox.publish(
        message_type="ResearchTask",
        payload=payload,
        producer_id="planner",
        target_actor="researcher",
        entity_id="entity-acme",
        ordering_key="entity-acme-20260708-task-1",
    )

    restarted_mailbox = _artifact_mailbox(mailbox_root)
    assert restarted_mailbox.list_ready(target_actor="researcher") == (reference,)
    lease = restarted_mailbox.claim_next(
        target_actor="researcher",
        owner_id="research-worker-process-2",
    )
    assert lease is not None
    assert lease.artifact_id == reference.artifact_id
    assert lease.content_digest == reference.content_digest
    assert lease.producer_id == "planner"
    assert lease.target_actor == "researcher"

    _artifact_mailbox(mailbox_root).complete(
        lease,
        owner_id="research-worker-process-2",
    )
    assert (
        _artifact_mailbox(mailbox_root).list_ready(
            target_actor="researcher"
        )
        == ()
    )


def test_t334_arc_003_planner_composition_has_no_mailbox_input_capability(
    tmp_path: Path,
) -> None:
    surface = _surface()
    environ = _environment_with(
        _base_environ(tmp_path / "planner", role="planner"),
        NODETRUST_PLANNER_DATABASE_URL="postgresql://planner@db/nodetrust",
        NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST="https://planner-model.test",
    )
    config = surface.RuntimeConfig.from_env(environ)
    checkpoint_store = _FileCheckpointStore(
        tmp_path / "planner" / "operational-checkpoint"
    )
    runner = _QueueRunner([])
    database = _HealthyPort()
    model = _HealthyPort()

    runtime = surface.compose_runtime(
        config,
        {
            "mailbox": _routed_mailbox(tmp_path / "planner", capability="planner"),
            "checkpoint_store": checkpoint_store,
            "runner": runner,
            "planner_database": database,
            "planning_model": model,
        },
    )

    assert runtime.role == "planner"
    assert set(runtime.capability_names) == {
        "mailbox",
        "checkpoint_store",
        "planner_database",
        "planning_model",
        "runner",
    }
    assert database.probes == model.probes == checkpoint_store.probes == 1

    with pytest.raises(surface.RuntimeConfigurationError, match="source"):
        surface.compose_runtime(
            config,
            {
                "checkpoint_store": checkpoint_store,
                "mailbox": _routed_mailbox(
                    tmp_path / "planner",
                    capability="planner",
                ),
                "runner": runner,
                "planner_database": database,
                "planning_model": model,
                "source": _HealthyPort(),
            },
        )
    with pytest.raises(surface.RuntimeStartupError, match="unavailable"):
        surface.compose_runtime(
            config,
            {
                "checkpoint_store": checkpoint_store,
                "mailbox": _routed_mailbox(
                    tmp_path / "planner",
                    capability="planner",
                ),
                "runner": runner,
                "planner_database": _UnavailablePort(),
                "planning_model": model,
            },
        )


def test_one_shot_and_service_loop_entry_points_are_bounded(tmp_path: Path) -> None:
    surface = _surface()
    one_shot_result: JsonRecord = {
        "run_id": "run-once",
        "predecessor_run_id": None,
        "state": "partial",
        "next_options": ["resume_next_run"],
    }
    one_shot_runtime = _bounded_runtime(
        surface,
        tmp_path / "once",
        mode="once",
        runner=_QueueRunner([one_shot_result]),
    )

    assert surface.run_once(one_shot_runtime) == one_shot_result

    first_service_result: JsonRecord = {
        "run_id": "run-service-1",
        "predecessor_run_id": None,
        "state": "partial",
        "next_options": ["resume_next_run"],
    }
    second_service_result: JsonRecord = {
        "run_id": "run-service-2",
        "predecessor_run_id": "run-service-1",
        "state": "partial",
        "next_options": ["resume_next_run"],
    }
    service_runner = _QueueRunner([first_service_result, second_service_result, None])
    service_runtime = _bounded_runtime(
        surface,
        tmp_path / "service",
        mode="service",
        runner=service_runner,
    )

    outcomes = surface.run_service(
        service_runtime,
        stop_requested=lambda: len(service_runner.resume_inputs) >= 3,
    )

    assert tuple(outcomes) == (first_service_result, second_service_result)
    assert len(service_runner.resume_inputs) == 3
    assert all(outcome["state"] == "partial" for outcome in outcomes)


def test_partial_run_checkpoint_is_durable_and_resumes_as_a_linked_new_run(
    tmp_path: Path,
) -> None:
    surface = _surface()
    mailbox_root = tmp_path / "resumable"
    first_runner = _ResumeAwareRunner()
    first_runtime = _bounded_runtime(
        surface,
        mailbox_root,
        mode="once",
        runner=first_runner,
    )

    first = surface.run_once(first_runtime)

    assert first is not None
    assert first["state"] == "partial"
    assert first["next_options"] == ["resume_next_run"]
    assert "completed" not in first.values()

    resumed_runner = _ResumeAwareRunner()
    resumed_runtime = _bounded_runtime(
        surface,
        mailbox_root,
        mode="once",
        runner=resumed_runner,
    )
    resumed = surface.run_once(resumed_runtime)

    assert resumed is not None
    assert len(resumed_runner.resume_inputs) == 1
    resume_input = resumed_runner.resume_inputs[0]
    assert resume_input is not None
    assert resume_input["run_id"] == "run-partial-1"
    assert resume_input["state"] == "partial"
    assert resumed["run_id"] == "run-partial-2"
    assert resumed["predecessor_run_id"] == "run-partial-1"
    assert resumed["state"] == "partial"
    assert resumed["next_options"] == ["resume_next_run"]
    assert "completed" not in resumed.values()


def _bounded_runtime(
    surface: _RuntimeSurface,
    mailbox_root: Path,
    *,
    mode: str,
    runner: object,
) -> _ComposedRuntime:
    config = surface.RuntimeConfig.from_env(
        _environment_with(
            _base_environ(mailbox_root, role="research-worker", mode=mode),
            NODETRUST_SOURCE_ENDPOINT_ALLOWLIST="https://source.test",
            NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST="https://extract.test",
        )
    )
    return surface.compose_runtime(
        config,
        {
            "mailbox": _routed_mailbox(mailbox_root, capability="research-worker"),
            "checkpoint_store": _FileCheckpointStore(
                mailbox_root / "operational-checkpoint"
            ),
            "runner": runner,
            "source": _HealthyPort(),
            "extraction_model": _HealthyPort(),
        },
    )


def _base_environ(
    mailbox_root: Path,
    *,
    role: str,
    mode: str = "once",
) -> dict[str, str]:
    environ = {
        "NODETRUST_WORKER_ROLE": role,
        "NODETRUST_WORKER_MODE": mode,
        "NODETRUST_ENTITY_ID": "entity-acme",
        "NODETRUST_AS_OF": "2026-07-08",
        "NODETRUST_WORKER_POLL_SECONDS": "0",
    }
    environ.update(_typed_root_environment(mailbox_root, role=role))
    if role == "research-worker":
        retained_blob_root = mailbox_root / "retained-blobs"
        retained_blob_root.mkdir(parents=True, exist_ok=True)
        environ["NODETRUST_RETAINED_BLOB_ROOT"] = str(retained_blob_root)
    if role == "committer":
        environ.update(
            {
                "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
                "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
                "NODETRUST_JUDGE_API_KEY": "judge-api-key-for-t452",
            }
        )
    elif role == "planner":
        environ.update(
            {
                "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
                "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
                "NODETRUST_PLANNER_API_KEY": "planner-api-key-for-t452",
            }
        )
    elif role == "research-worker":
        environ.update(
            {
                "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
                "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
                "NODETRUST_EXTRACTOR_API_KEY": "extractor-api-key-for-t452",
            }
        )
    return environ


def _environment_with(environ: Mapping[str, str], **values: str) -> dict[str, str]:
    result = dict(environ)
    result.update(values)
    return result


def _surface() -> _RuntimeSurface:
    module = _runtime_module()
    required = (
        "RuntimeConfig",
        "RuntimeConfigurationError",
        "RuntimeStartupError",
        "compose_runtime",
        "dispatch_role",
        "run_once",
        "run_service",
    )
    missing = [name for name in required if not hasattr(module, name)]
    assert not missing, "T261 worker runtime surface is missing: " + ", ".join(missing)
    return cast(_RuntimeSurface, module)


def _artifact_mailbox(root: Path) -> _ArtifactMailbox:
    module = import_module("nodetrust_orchestration")
    factory = cast(_ArtifactMailboxFactory, getattr(module, "ArtifactMailbox"))
    return factory(root, max_artifact_bytes=1024)


def _routed_mailbox(root: Path, *, capability: str) -> _ArtifactMailbox:
    module = import_module("nodetrust_orchestration")
    route_factory = getattr(module, "ArtifactMailboxRoute")
    mailbox_factory = getattr(module, "create_routed_artifact_mailbox")
    route_contracts = {
        "research-task": ("ResearchTask", "planner", "researcher"),
        "evidence-pack": ("EvidencePack", "researcher", "extractor"),
        "unsigned-claimset": ("ClaimSetPayload", "extractor", "claimset-signer"),
        "signed-claimset": (
            "SignedClaimSetReference",
            "claimset-signer",
            "committer",
        ),
    }
    role_routes: Mapping[str, tuple[str, ...]] = {
        "planner": ("research-task",),
        "research-worker": ("research-task", "evidence-pack", "unsigned-claimset"),
    }
    routes = []
    for route_id in role_routes[capability]:
        route_root = root / route_id
        route_root.mkdir(parents=True, exist_ok=True)
        routes.append(
            route_factory(
                message_type=route_contracts[route_id][0],
                producer_id=route_contracts[route_id][1],
                target_actor=route_contracts[route_id][2],
                root=route_root,
            )
        )
    return cast(
        _ArtifactMailbox,
        mailbox_factory(
            capability=capability,
            routes=routes,
            max_artifact_bytes=1024,
        ),
    )


def _typed_root_environment(mailbox_root: Path, *, role: str) -> dict[str, str]:
    root_names: Mapping[str, tuple[str, ...]] = {
        "planner": ("research-task",),
        "research-worker": ("research-task", "evidence-pack", "unsigned-claimset"),
        "claimset-signer": ("unsigned-claimset", "signed-claimset"),
        "committer": ("signed-claimset",),
        "projector": (),
    }
    variables = {
        "research-task": "NODETRUST_RESEARCH_TASK_MAILBOX_ROOT",
        "evidence-pack": "NODETRUST_EVIDENCE_PACK_MAILBOX_ROOT",
        "unsigned-claimset": "NODETRUST_UNSIGNED_CLAIMSET_MAILBOX_ROOT",
        "signed-claimset": "NODETRUST_SIGNED_CLAIMSET_MAILBOX_ROOT",
    }
    configured = {
        variables[root_name]: mailbox_root / root_name
        for root_name in root_names[role]
    }
    configured["NODETRUST_OPERATIONAL_CHECKPOINT_ROOT"] = (
        mailbox_root / "operational-checkpoint"
    )
    for path in configured.values():
        path.mkdir(parents=True, exist_ok=True)
    return {name: str(path) for name, path in configured.items()}


def _runtime_module() -> ModuleType:
    try:
        return import_module("nodetrust_worker.runtime")
    except ModuleNotFoundError as exc:
        if exc.name not in {"nodetrust_worker", "nodetrust_worker.runtime"}:
            raise
        pytest.fail(
            "T261 requires the public nodetrust_worker.runtime composition module",
            pytrace=False,
        )
