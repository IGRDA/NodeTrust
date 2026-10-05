"""Explicit, fail-closed composition for capability-specific worker processes."""

from __future__ import annotations

import json
import os
import re
import signal
import stat
import time
from base64 import b64decode
from binascii import Error as BinasciiError
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from threading import Event
from types import FrameType, MappingProxyType
from typing import Protocol, cast

from ._topology import CapabilityViolation

type JsonScalar = None | bool | int | float | str
type JsonValue = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]
type JsonRecord = Mapping[str, object]

_ROLES = frozenset(
    {
        "planner",
        "research-worker",
        "claimset-signer",
        "committer",
        "projector",
    }
)
_MODES = frozenset({"once", "service"})
_RESTRICTED_MODEL_PROXY = "http://model-egress-proxy:8080"
_RESTRICTED_MODEL_PROXY_KEY = "NODETRUST_RESTRICTED_MODEL_PROXY_URL"
_RESTRICTED_PROXY_BLOCK_KEYS = frozenset(
    {
        _RESTRICTED_MODEL_PROXY_KEY,
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
    }
)
_RESTRICTED_PROXY_REQUIRED_KEYS = frozenset(
    {
        _RESTRICTED_MODEL_PROXY_KEY,
        "HTTP_PROXY",
        "HTTPS_PROXY",
    }
)
_ALLOWED_NO_PROXY_TARGETS = frozenset({"postgres", "127.0.0.1", "localhost"})
_DATABASE_KEYS = frozenset(
    {
        "DATABASE_URL",
        "NODETRUST_DATABASE_URL",
        "NODETRUST_PLANNER_DATABASE_URL",
        "NODETRUST_COMMITTER_DATABASE_URL",
        "NODETRUST_PROJECTOR_DATABASE_URL",
    }
)
_ENDPOINT_KEYS = frozenset(
    {
        "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST",
        "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST",
        "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST",
        "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST",
        "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST",
    }
)
_SIGNING_CREDENTIAL_KEYS = frozenset(
    {
        "NODETRUST_SIGNING_KEY_ID",
        "NODETRUST_SIGNING_KEY_PATH",
    }
)
_GRAPH_CREDENTIAL_KEYS = frozenset(
    {
        "NODETRUST_GRAPH_USERNAME",
        "NODETRUST_GRAPH_PASSWORD",
    }
)
_MODEL_CREDENTIAL_KEYS: Mapping[str, str] = MappingProxyType(
    {
        "planner": "NODETRUST_PLANNER_API_KEY",
        "research-worker": "NODETRUST_EXTRACTOR_API_KEY",
        "committer": "NODETRUST_JUDGE_API_KEY",
    }
)
_SUBSCRIPTION_AUTH_KEYS = frozenset({"CODEX_HOME", "CLAUDE_CONFIG_DIR"})
_AMBIENT_PROVIDER_CREDENTIAL_KEYS = frozenset(
    {"ANTHROPIC_API_KEY", "MISTRAL_API_KEY", "OPENAI_API_KEY"}
)
_RUNTIME_BINDING_PATH_KEY = "NODETRUST_RUNTIME_BINDING_PATH"
_RUN_CONFIG_KEYS = frozenset(
    {
        "NODETRUST_RUN_CONFIG_HASH",
        "NODETRUST_RUN_CONFIG_PATH",
    }
)
_GENERIC_MAILBOX_ROOT_KEY = "NODETRUST_MAILBOX_ROOT"
_OPERATIONAL_CHECKPOINT_ROOT_KEY = "NODETRUST_OPERATIONAL_CHECKPOINT_ROOT"
_RETAINED_BLOB_ROOT_KEY = "NODETRUST_RETAINED_BLOB_ROOT"
_TRACE_EXPORT_PATH_KEY = "NODETRUST_TRACE_EXPORT_PATH"
_ROUTE_ROOT_KEYS: Mapping[str, str] = MappingProxyType(
    {
        "research-task": "NODETRUST_RESEARCH_TASK_MAILBOX_ROOT",
        "evidence-pack": "NODETRUST_EVIDENCE_PACK_MAILBOX_ROOT",
        "unsigned-claimset": "NODETRUST_UNSIGNED_CLAIMSET_MAILBOX_ROOT",
        "signed-claimset": "NODETRUST_SIGNED_CLAIMSET_MAILBOX_ROOT",
    }
)
_ROLE_ROUTE_IDS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "planner": ("research-task",),
        "research-worker": (
            "research-task",
            "evidence-pack",
            "unsigned-claimset",
        ),
        "claimset-signer": ("unsigned-claimset", "signed-claimset"),
        "committer": ("signed-claimset",),
        "projector": (),
    }
)
_SHA256_HEX = re.compile(r"[0-9a-f]{64}\Z")
_ROLE_DATABASE_KEY: Mapping[str, str] = MappingProxyType(
    {
        "planner": "NODETRUST_PLANNER_DATABASE_URL",
        "committer": "NODETRUST_COMMITTER_DATABASE_URL",
        "projector": "NODETRUST_PROJECTOR_DATABASE_URL",
    }
)
_ROLE_ENDPOINT_KEYS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "planner": ("NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST",),
        "research-worker": (
            "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST",
            "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST",
        ),
        "claimset-signer": (),
        "committer": ("NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST",),
        "projector": ("NODETRUST_GRAPH_ENDPOINT_ALLOWLIST",),
    }
)
_ROLE_PORTS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "planner": frozenset(
            {
                "mailbox",
                "checkpoint_store",
                "runner",
                "planner_database",
                "planning_model",
            }
        ),
        "research-worker": frozenset(
            {
                "mailbox",
                "checkpoint_store",
                "runner",
                "source",
                "extraction_model",
            }
        ),
        "claimset-signer": frozenset({"mailbox", "checkpoint_store", "runner", "signer"}),
        "committer": frozenset(
            {
                "mailbox",
                "checkpoint_store",
                "runner",
                "committer_database",
                "judge_model",
                "commit_functions",
            }
        ),
        "projector": frozenset(
            {
                "checkpoint_store",
                "runner",
                "projector_database",
                "graph",
            }
        ),
    }
)
_NON_PROBED_PORTS = frozenset({"mailbox", "runner", "commit_functions", "signer"})


class RuntimeConfigurationError(ValueError):
    """A content-safe rejection of ambiguous or excessive runtime capabilities."""


class RuntimeStartupError(RuntimeError):
    """A required deployment dependency failed its startup probe."""


class RunnerPort(Protocol):
    """Execute at most one bounded item, optionally from a retained checkpoint."""

    def run_once(self, resume_from: JsonRecord | None) -> JsonRecord | None: ...


class CheckpointStorePort(Protocol):
    """Retain incomplete operational state outside the composition root."""

    def probe(self) -> None: ...

    def load(self, *, role: str, entity_id: str, as_of: date) -> JsonRecord | None: ...

    def save(
        self,
        *,
        role: str,
        entity_id: str,
        as_of: date,
        checkpoint: JsonRecord,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    """Closed environment-derived identity for one capability-specific process."""

    role: str
    mode: str
    mailbox_roots: Mapping[str, Path] = field(repr=False)
    operational_checkpoint_root: Path = field(repr=False)
    entity_id: str
    as_of: date
    database_url: str | None = field(repr=False)
    signing_key_id: str | None = field(repr=False)
    signing_key_path: Path | None = field(repr=False)
    graph_username: str | None = field(repr=False)
    graph_password: str | None = field(repr=False)
    egress_allowlist: tuple[str, ...] = field(repr=False)
    endpoint_allowlists: Mapping[str, tuple[str, ...]] = field(repr=False)
    model_credential: str | None = field(default=None, repr=False)
    runtime_binding_path: Path | None = field(default=None, repr=False)
    run_config_path: Path | None = field(default=None, repr=False)
    run_config_hash: str | None = field(default=None, repr=False)
    restricted_model_proxy_url: str | None = field(default=None, repr=False)
    poll_seconds: float = 0.0
    source_routes: Mapping[str, Mapping[str, object]] = field(
        default_factory=lambda: MappingProxyType({}),
        repr=False,
    )
    world_clock: Mapping[str, object] = field(
        default_factory=lambda: MappingProxyType({}),
        repr=False,
    )
    retained_blob_root: Path | None = field(default=None, repr=False)
    trace_export_path: Path | None = field(default=None, repr=False)
    max_source_requests: int = 8

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> RuntimeConfig:
        """Parse one explicit role environment without ambient capability fallback."""

        role = _required(environ, "NODETRUST_WORKER_ROLE", label="worker role")
        if role not in _ROLES:
            raise RuntimeConfigurationError("worker role is not recognized")
        mode = _required(environ, "NODETRUST_WORKER_MODE", label="worker mode")
        if mode not in _MODES:
            raise RuntimeConfigurationError("worker mode must be once or service")

        mailbox_roots, operational_checkpoint_root = _parse_storage_roots(
            environ,
            role=role,
        )
        entity_id = _required(environ, "NODETRUST_ENTITY_ID", label="entity id")
        raw_as_of = _required(environ, "NODETRUST_AS_OF", label="as_of")
        try:
            as_of = date.fromisoformat(raw_as_of)
        except ValueError as error:
            raise RuntimeConfigurationError("as_of must be an ISO calendar date") from error
        raw_poll = environ.get("NODETRUST_WORKER_POLL_SECONDS", "1").strip()
        try:
            poll_seconds = float(raw_poll)
        except ValueError as error:
            raise RuntimeConfigurationError("worker poll seconds must be numeric") from error
        if poll_seconds < 0:
            raise RuntimeConfigurationError("worker poll seconds cannot be negative")

        _reject_unowned_environment(environ, role=role)
        restricted_model_proxy_url = _restricted_model_proxy_url(environ, role=role)
        database_key = _ROLE_DATABASE_KEY.get(role)
        database_url = (
            None
            if database_key is None
            else _required(environ, database_key, label=f"{role} database URL")
        )
        endpoint_keys = _ROLE_ENDPOINT_KEYS[role]
        endpoint_allowlists: Mapping[str, tuple[str, ...]] = MappingProxyType(
            {key: _allowlist(environ, key, role=role) for key in endpoint_keys}
        )
        egress = tuple(
            sorted(endpoint for values in endpoint_allowlists.values() for endpoint in values)
        )
        signing_key_id: str | None = None
        signing_key_path: Path | None = None
        if role == "claimset-signer":
            signing_key_id = _required(
                environ,
                "NODETRUST_SIGNING_KEY_ID",
                label="signing key id",
            )
            if len(signing_key_id) > 128:
                raise RuntimeConfigurationError("signing key id cannot exceed 128 characters")
            signing_key_path = Path(
                _required(
                    environ,
                    "NODETRUST_SIGNING_KEY_PATH",
                    label="signing key path",
                )
            )
            _validate_signing_key_file(signing_key_path)

        graph_username: str | None = None
        graph_password: str | None = None
        if role == "projector":
            graph_username = _required(
                environ,
                "NODETRUST_GRAPH_USERNAME",
                label="graph username",
            )
            graph_password = _required(
                environ,
                "NODETRUST_GRAPH_PASSWORD",
                label="graph password",
            )

        run_config_path: Path | None = None
        run_config_hash: str | None = None
        model_credential: str | None = None
        runtime_binding_path: Path | None = None
        if role in _MODEL_CREDENTIAL_KEYS:
            run_config_path = Path(
                _required_exact(
                    environ,
                    "NODETRUST_RUN_CONFIG_PATH",
                    label="RunConfig path",
                )
            )
            run_config_hash = _required_exact(
                environ,
                "NODETRUST_RUN_CONFIG_HASH",
                label="RunConfig hash",
            )
            if _SHA256_HEX.fullmatch(run_config_hash) is None:
                raise RuntimeConfigurationError(
                    "RunConfig hash must be 64 lowercase hexadecimal characters"
                )
            model_credential = _required_exact(
                environ,
                _MODEL_CREDENTIAL_KEYS[role],
                label=f"{role} model credential",
            )
            raw_binding_path = environ.get(_RUNTIME_BINDING_PATH_KEY)
            if raw_binding_path is not None:
                if not raw_binding_path or raw_binding_path != raw_binding_path.strip():
                    raise RuntimeConfigurationError(
                        "runtime binding path is required without surrounding whitespace"
                    )
                runtime_binding_path = Path(raw_binding_path)

        retained_blob_root: Path | None = None
        if role == "research-worker":
            retained_blob_root = _existing_writable_root(
                Path(
                    _required_exact(
                        environ,
                        _RETAINED_BLOB_ROOT_KEY,
                        label="research-worker retained blob root",
                    )
                ),
                label="research-worker retained blob root",
            )
            _require_distinct_retained_root(
                retained_blob_root,
                mailbox_roots=mailbox_roots,
                checkpoint_root=operational_checkpoint_root,
            )

        trace_export_path: Path | None = None
        raw_trace_export_path = environ.get(_TRACE_EXPORT_PATH_KEY)
        if raw_trace_export_path is not None:
            if not raw_trace_export_path or raw_trace_export_path != raw_trace_export_path.strip():
                raise RuntimeConfigurationError(
                    "trace export path is required without surrounding whitespace"
                )
            trace_export_path = Path(raw_trace_export_path)

        world_clock: Mapping[str, object] = MappingProxyType(
            {
                "mode": "live",
                "as_of": f"{as_of.isoformat()}T23:59:59Z",
            }
        )
        source_routes = _source_routes(environ) if role == "research-worker" else MappingProxyType({})

        return cls(
            role=role,
            mode=mode,
            mailbox_roots=mailbox_roots,
            operational_checkpoint_root=operational_checkpoint_root,
            entity_id=entity_id,
            as_of=as_of,
            database_url=database_url,
            signing_key_id=signing_key_id,
            signing_key_path=signing_key_path,
            graph_username=graph_username,
            graph_password=graph_password,
            model_credential=model_credential,
            runtime_binding_path=runtime_binding_path,
            egress_allowlist=egress,
            endpoint_allowlists=endpoint_allowlists,
            run_config_path=run_config_path,
            run_config_hash=run_config_hash,
            restricted_model_proxy_url=restricted_model_proxy_url,
            poll_seconds=poll_seconds,
            source_routes=source_routes,
            world_clock=world_clock,
            retained_blob_root=retained_blob_root,
            trace_export_path=trace_export_path,
        )


@dataclass(frozen=True, slots=True)
class ComposedRuntime:
    """Validated runtime with immutable, role-exact injected capabilities."""

    config: RuntimeConfig
    ports: Mapping[str, object] = field(repr=False)

    @property
    def role(self) -> str:
        return self.config.role

    @property
    def capability_names(self) -> tuple[str, ...]:
        return tuple(sorted(self.ports))


def compose_runtime(
    config: RuntimeConfig,
    ports: Mapping[str, object],
) -> ComposedRuntime:
    """Validate exact role capabilities and live-probe external dependencies."""

    expected = _ROLE_PORTS[config.role]
    actual = frozenset(ports)
    if actual != expected:
        missing = sorted(expected - actual)
        forbidden = sorted(actual - expected)
        details: list[str] = []
        if missing:
            details.append(f"missing {', '.join(missing)}")
        if forbidden:
            details.append(f"forbidden {', '.join(forbidden)}")
        raise RuntimeConfigurationError(
            f"{config.role} capability set is closed: {'; '.join(details)}"
        )

    identities = [id(capability) for capability in ports.values()]
    if len(set(identities)) != len(identities):
        raise RuntimeConfigurationError("role capabilities cannot collapse into one object")

    if "mailbox" in ports:
        _require_methods(
            ports["mailbox"],
            "mailbox",
            ("publish", "claim_next", "read_payload", "complete", "release"),
        )
    _require_methods(
        ports["checkpoint_store"],
        "checkpoint_store",
        ("probe", "load", "save"),
    )
    _require_methods(ports["runner"], "runner", ("run_once",))
    bind_runtime_ports = getattr(ports["runner"], "bind_runtime_ports", None)
    if callable(bind_runtime_ports):
        bind_runtime_ports(MappingProxyType(dict(ports)))
    for name, port in ports.items():
        if name in _NON_PROBED_PORTS:
            continue
        probe = getattr(port, "probe", None)
        if not callable(probe):
            raise RuntimeConfigurationError(f"{name} must expose a startup probe")
        try:
            probe()
        except Exception as error:
            raise RuntimeStartupError(f"{name} is unavailable") from error

    frozen_ports: Mapping[str, object] = MappingProxyType(dict(ports))
    return ComposedRuntime(config=config, ports=frozen_ports)


def run_once(runtime: ComposedRuntime) -> JsonRecord | None:
    """Execute one item and durably retain any non-completed outcome."""

    checkpoint_store = cast(CheckpointStorePort, runtime.ports["checkpoint_store"])
    runner = cast(RunnerPort, runtime.ports["runner"])
    resume_from = checkpoint_store.load(
        role=runtime.role,
        entity_id=runtime.config.entity_id,
        as_of=runtime.config.as_of,
    )
    outcome = runner.run_once(deepcopy(resume_from))
    if outcome is None:
        return None
    detached = _json_record(outcome)
    _validate_run_transition(resume_from, detached)
    checkpoint_store.save(
        role=runtime.role,
        entity_id=runtime.config.entity_id,
        as_of=runtime.config.as_of,
        checkpoint=deepcopy(detached),
    )
    return detached


def run_service(
    runtime: ComposedRuntime,
    *,
    stop_requested: Callable[[], bool],
) -> tuple[JsonRecord, ...]:
    """Run persistently until the owning process requests a safe stop."""

    if not callable(stop_requested):
        raise RuntimeConfigurationError("stop_requested must be callable")

    outcomes: list[JsonRecord] = []
    while not stop_requested():
        outcome = run_once(runtime)
        if outcome is None:
            if runtime.config.poll_seconds and not stop_requested():
                time.sleep(runtime.config.poll_seconds)
            continue
        outcomes.append(outcome)
    return tuple(outcomes)


def build_production_ports(config: RuntimeConfig) -> Mapping[str, object]:
    """Construct the exact concrete adapters owned by one worker role."""

    from .production_ports import build_production_ports as build

    return build(config)


def compose_production_runtime(config: RuntimeConfig) -> ComposedRuntime:
    """Construct and probe one role's production adapters."""

    return compose_runtime(config, build_production_ports(config))


def dispatch_role(role: str) -> int:
    """Compose the fixed console role and execute one bounded dispatch step."""

    if role not in _ROLES:
        raise RuntimeConfigurationError("worker role is not recognized")
    environ = dict(os.environ)
    environ["NODETRUST_WORKER_ROLE"] = role
    config = RuntimeConfig.from_env(environ)
    runtime = compose_production_runtime(config)
    if config.mode == "once":
        run_once(runtime)
    else:
        with _process_stop_boundary() as stop_requested:
            run_service(runtime, stop_requested=stop_requested)
    return 0


@contextmanager
def _process_stop_boundary() -> Iterator[Callable[[], bool]]:
    """Translate SIGINT/SIGTERM into a cooperative service-loop stop request."""

    requested = Event()

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        requested.set()

    try:
        previous_interrupt = signal.signal(signal.SIGINT, request_stop)
        previous_terminate = signal.signal(signal.SIGTERM, request_stop)
    except ValueError as error:
        raise RuntimeStartupError(
            "service stop boundary must be installed by the main process thread"
        ) from error
    try:
        yield requested.is_set
    finally:
        signal.signal(signal.SIGINT, previous_interrupt)
        signal.signal(signal.SIGTERM, previous_terminate)


def _source_routes(environ: Mapping[str, str]) -> Mapping[str, Mapping[str, object]]:
    """Parse immutable, deployment-owned Source routes for the researcher only."""

    raw = environ.get("NODETRUST_SOURCE_ROUTES", "").strip()
    if not raw:
        return MappingProxyType({})
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError as error:
        raise RuntimeConfigurationError("NODETRUST_SOURCE_ROUTES must be JSON") from error
    if not isinstance(decoded, dict) or not decoded:
        raise RuntimeConfigurationError("NODETRUST_SOURCE_ROUTES must be a non-empty object")
    routes: dict[str, Mapping[str, object]] = {}
    for key, value in decoded.items():
        if not isinstance(key, str) or not key or not isinstance(value, dict):
            raise RuntimeConfigurationError("NODETRUST_SOURCE_ROUTES contains an invalid route")
        adapter_id = value.get("adapter_id")
        request = value.get("request")
        source = value.get("source")
        if not isinstance(adapter_id, str) or not isinstance(request, dict) or not isinstance(source, dict):
            raise RuntimeConfigurationError("NODETRUST_SOURCE_ROUTES route is incomplete")
        routes[key] = MappingProxyType(dict(value))
    return MappingProxyType(routes)


def _reject_unowned_environment(environ: Mapping[str, str], *, role: str) -> None:
    present_database = {key for key in _DATABASE_KEYS if environ.get(key, "").strip()}
    owned_database = _ROLE_DATABASE_KEY.get(role)
    allowed_database = set() if owned_database is None else {owned_database}
    if present_database - allowed_database:
        raise RuntimeConfigurationError(f"{role} received a forbidden database capability")

    present_endpoints = {key for key in _ENDPOINT_KEYS if environ.get(key, "").strip()}
    allowed_endpoints = set(_ROLE_ENDPOINT_KEYS[role])
    forbidden_endpoints = present_endpoints - allowed_endpoints
    if forbidden_endpoints:
        detail = (
            "source" if "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST" in forbidden_endpoints else "egress"
        )
        raise RuntimeConfigurationError(f"{role} received forbidden {detail} capability")

    if environ.get("NODETRUST_ALLOW_UNRESTRICTED_EGRESS", "").strip():
        raise RuntimeConfigurationError(f"{role} cannot enable unrestricted egress")
    present_signing_credentials = _SIGNING_CREDENTIAL_KEYS.intersection(environ)
    if role != "claimset-signer" and present_signing_credentials:
        raise RuntimeConfigurationError(f"{role} received a forbidden signing key")

    present_graph_credentials = _GRAPH_CREDENTIAL_KEYS.intersection(environ)
    if role != "projector" and present_graph_credentials:
        raise RuntimeConfigurationError(f"{role} received forbidden graph credentials")

    present_run_config = _RUN_CONFIG_KEYS.intersection(environ)
    if role not in _MODEL_CREDENTIAL_KEYS and present_run_config:
        raise RuntimeConfigurationError(f"{role} received a forbidden RunConfig capability")

    present_model_credentials = set(_MODEL_CREDENTIAL_KEYS.values()).intersection(environ)
    owned_model_credential = _MODEL_CREDENTIAL_KEYS.get(role)
    if present_model_credentials - ({owned_model_credential} if owned_model_credential else set()):
        raise RuntimeConfigurationError(f"{role} received a forbidden model credential")

    if _AMBIENT_PROVIDER_CREDENTIAL_KEYS.intersection(environ):
        raise RuntimeConfigurationError(f"{role} received a forbidden ambient provider credential")

    present_subscription_auth = _SUBSCRIPTION_AUTH_KEYS.intersection(environ)
    if role != "research-worker" and present_subscription_auth:
        raise RuntimeConfigurationError(f"{role} received forbidden subscription authentication")
    if len(present_subscription_auth) > 1:
        raise RuntimeConfigurationError(
            "research-worker must receive exactly one subscription authentication root"
        )

    if role not in _MODEL_CREDENTIAL_KEYS and _RUNTIME_BINDING_PATH_KEY in environ:
        raise RuntimeConfigurationError(f"{role} received a forbidden runtime binding")

    if role != "research-worker" and _RETAINED_BLOB_ROOT_KEY in environ:
        raise RuntimeConfigurationError(f"{role} received a forbidden retained blob capability")


def _parse_storage_roots(
    environ: Mapping[str, str],
    *,
    role: str,
) -> tuple[Mapping[str, Path], Path]:
    """Freeze the exact typed roots mounted into one fixed worker role."""

    if _GENERIC_MAILBOX_ROOT_KEY in environ:
        raise RuntimeConfigurationError(
            f"{_GENERIC_MAILBOX_ROOT_KEY} is forbidden; configure typed mailbox roots"
        )

    owned_route_ids = _ROLE_ROUTE_IDS[role]
    present_route_ids = {route_id for route_id, key in _ROUTE_ROOT_KEYS.items() if key in environ}
    unowned_route_ids = sorted(present_route_ids - set(owned_route_ids))
    if unowned_route_ids:
        raise RuntimeConfigurationError(
            f"{role} received unowned {unowned_route_ids[0]} mailbox root"
        )

    roots: dict[str, Path] = {}
    for route_id in owned_route_ids:
        key = _ROUTE_ROOT_KEYS[route_id]
        raw_root = _required_exact(
            environ,
            key,
            label=f"{role} {route_id} mailbox root",
        )
        roots[route_id] = _existing_writable_root(
            Path(raw_root),
            label=f"{role} {route_id} mailbox root",
        )

    raw_checkpoint_root = _required_exact(
        environ,
        _OPERATIONAL_CHECKPOINT_ROOT_KEY,
        label=f"{role} operational checkpoint root",
    )
    checkpoint_root = _existing_writable_root(
        Path(raw_checkpoint_root),
        label=f"{role} operational checkpoint root",
    )
    _require_distinct_roots(roots, checkpoint_root=checkpoint_root, role=role)
    return MappingProxyType(roots), checkpoint_root


def _existing_writable_root(path: Path, *, label: str) -> Path:
    """Validate a deployment mount without creating any missing path."""

    try:
        metadata = path.lstat()
    except OSError:
        raise RuntimeConfigurationError(
            f"{label} must be a pre-existing mounted directory"
        ) from None
    if stat.S_ISLNK(metadata.st_mode):
        raise RuntimeConfigurationError(f"{label} cannot be symlinked")
    if not stat.S_ISDIR(metadata.st_mode):
        raise RuntimeConfigurationError(f"{label} must be a pre-existing mounted directory")
    if metadata.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH) == 0:
        raise RuntimeConfigurationError(f"{label} must be writable")
    return path


def _require_distinct_roots(
    roots: Mapping[str, Path],
    *,
    checkpoint_root: Path,
    role: str,
) -> None:
    observed: dict[Path, str] = {}
    for route_id, root in roots.items():
        canonical = root.resolve(strict=True)
        previous = observed.get(canonical)
        if previous is not None:
            raise RuntimeConfigurationError(
                f"{role} {route_id} mailbox root must be distinct from {previous}"
            )
        observed[canonical] = route_id
    canonical_checkpoint = checkpoint_root.resolve(strict=True)
    if canonical_checkpoint in observed:
        raise RuntimeConfigurationError(
            f"{role} operational checkpoint root must be distinct and cannot alias a typed root"
        )


def _require_distinct_retained_root(
    retained_root: Path,
    *,
    mailbox_roots: Mapping[str, Path],
    checkpoint_root: Path,
) -> None:
    canonical = retained_root.resolve(strict=True)
    if canonical == checkpoint_root.resolve(strict=True) or any(
        canonical == root.resolve(strict=True) for root in mailbox_roots.values()
    ):
        raise RuntimeConfigurationError(
            "research-worker retained blob root must be distinct from operational and mailbox roots"
        )


def _restricted_model_proxy_url(environ: Mapping[str, str], *, role: str) -> str | None:
    proxy_keys = {key for key in environ if "proxy" in key.casefold()}
    declared_keys = _RESTRICTED_PROXY_BLOCK_KEYS.intersection(environ)
    if role != "committer":
        if proxy_keys or declared_keys:
            raise RuntimeConfigurationError(f"{role} received forbidden proxy egress")
        return None

    forbidden_keys = proxy_keys - _RESTRICTED_PROXY_BLOCK_KEYS
    if forbidden_keys:
        raise RuntimeConfigurationError("committer received unrestricted proxy egress")
    if not declared_keys:
        return None
    if not _RESTRICTED_PROXY_REQUIRED_KEYS.issubset(environ):
        raise RuntimeConfigurationError("committer restricted proxy block is incomplete")
    if any(environ[key] != _RESTRICTED_MODEL_PROXY for key in _RESTRICTED_PROXY_REQUIRED_KEYS):
        raise RuntimeConfigurationError("committer restricted proxy identity is invalid")

    raw_no_proxy = environ.get("NO_PROXY")
    if raw_no_proxy is not None and raw_no_proxy != "":
        targets = raw_no_proxy.split(",")
        if (
            any(not target or target != target.strip() for target in targets)
            or len(targets) != len(set(targets))
            or not set(targets).issubset(_ALLOWED_NO_PROXY_TARGETS)
        ):
            raise RuntimeConfigurationError("committer proxy bypass set is invalid")
    return _RESTRICTED_MODEL_PROXY


def _allowlist(environ: Mapping[str, str], key: str, *, role: str) -> tuple[str, ...]:
    raw = _required(environ, key, label=f"{role} egress allowlist")
    values = tuple(item.strip() for item in raw.split(",") if item.strip())
    if not values or len(set(values)) != len(values):
        raise RuntimeConfigurationError(f"{role} egress allowlist is invalid")
    return values


def _required(environ: Mapping[str, str], key: str, *, label: str) -> str:
    value = environ.get(key, "").strip()
    if not value:
        raise RuntimeConfigurationError(f"{label} is required")
    return value


def _required_exact(environ: Mapping[str, str], key: str, *, label: str) -> str:
    value = environ.get(key)
    if value is None or not value or value != value.strip():
        raise RuntimeConfigurationError(f"{label} is required without surrounding whitespace")
    return value


def _validate_signing_key_file(path: Path) -> None:
    """Accept only an unencrypted PKCS#8 PEM containing an Ed25519 seed."""

    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            raise RuntimeConfigurationError(
                "signing key must be a non-symlink unencrypted Ed25519 PKCS#8 PEM file"
            )
        pem = path.read_bytes()
    except RuntimeConfigurationError:
        raise
    except OSError:
        raise RuntimeConfigurationError(
            "signing key must be a readable unencrypted Ed25519 PKCS#8 PEM file"
        ) from None

    lines = pem.splitlines()
    if (
        len(lines) < 3
        or lines[0] != b"-----BEGIN PRIVATE KEY-----"
        or lines[-1] != b"-----END PRIVATE KEY-----"
    ):
        raise RuntimeConfigurationError(
            "signing key must be an unencrypted Ed25519 PKCS#8 PEM file"
        )
    try:
        private_key_info = b64decode(b"".join(lines[1:-1]), validate=True)
    except (BinasciiError, ValueError):
        raise RuntimeConfigurationError(
            "signing key must be an unencrypted Ed25519 PKCS#8 PEM file"
        ) from None
    if not _is_ed25519_pkcs8(private_key_info):
        raise RuntimeConfigurationError(
            "signing key must be an unencrypted Ed25519 PKCS#8 PEM file"
        )


def _is_ed25519_pkcs8(value: bytes) -> bool:
    """Recognize the bounded RFC 8410 PrivateKeyInfo encoding without loading the key."""

    try:
        outer, end = _der_value(value, 0, tag=0x30)
        if end != len(value):
            return False
        version, offset = _der_value(outer, 0, tag=0x02)
        algorithm, offset = _der_value(outer, offset, tag=0x30)
        private_key, offset = _der_value(outer, offset, tag=0x04)
        if offset != len(outer) or version != b"\x00":
            return False
        oid, algorithm_end = _der_value(algorithm, 0, tag=0x06)
        if algorithm_end != len(algorithm) or oid != b"+ep":
            return False
        seed, private_key_end = _der_value(private_key, 0, tag=0x04)
        return private_key_end == len(private_key) and len(seed) == 32
    except ValueError:
        return False


def _der_value(value: bytes, offset: int, *, tag: int) -> tuple[bytes, int]:
    if offset + 2 > len(value) or value[offset] != tag:
        raise ValueError("invalid DER value")
    length_octet = value[offset + 1]
    content_offset = offset + 2
    if length_octet & 0x80:
        length_octets = length_octet & 0x7F
        if length_octets == 0 or length_octets > 4:
            raise ValueError("invalid DER length")
        length_end = content_offset + length_octets
        if length_end > len(value) or value[content_offset] == 0:
            raise ValueError("invalid DER length")
        length = int.from_bytes(value[content_offset:length_end], "big")
        if length < 128:
            raise ValueError("non-canonical DER length")
        content_offset = length_end
    else:
        length = length_octet
    content_end = content_offset + length
    if content_end > len(value):
        raise ValueError("truncated DER value")
    return value[content_offset:content_end], content_end


def _require_methods(port: object, name: str, methods: Sequence[str]) -> None:
    missing = [method for method in methods if not callable(getattr(port, method, None))]
    if missing:
        raise RuntimeConfigurationError(
            f"{name} is missing required operations: {', '.join(missing)}"
        )


def _json_record(value: Mapping[str, object]) -> dict[str, object]:
    try:
        detached = deepcopy(dict(value))
    except (TypeError, ValueError) as error:
        raise RuntimeStartupError("runner returned an invalid outcome") from error
    return detached


def _validate_run_transition(
    previous: JsonRecord | None,
    current: Mapping[str, object],
) -> None:
    run_id = current.get("run_id")
    state = current.get("state")
    if not isinstance(run_id, str) or not run_id.strip():
        raise RuntimeStartupError("runner outcome requires a nonblank run_id")
    if not isinstance(state, str) or not state.strip():
        raise RuntimeStartupError("runner outcome requires a nonblank state")
    if state == "completed":
        raise RuntimeStartupError(
            "completed state requires the separate verified OPS-006 recovery transition"
        )
    if previous is None:
        return
    previous_id = previous.get("run_id")
    if current.get("predecessor_run_id") != previous_id or run_id == previous_id:
        raise RuntimeStartupError("resumed work must use a new run linked to its predecessor")


__all__ = [
    "CapabilityViolation",
    "ComposedRuntime",
    "RuntimeConfig",
    "RuntimeConfigurationError",
    "RuntimeStartupError",
    "build_production_ports",
    "compose_production_runtime",
    "compose_runtime",
    "dispatch_role",
    "run_once",
    "run_service",
]
