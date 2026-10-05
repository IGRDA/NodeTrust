"""T425 RED: bounded ResearchTask-to-Source production composition.

The ResearchTask selects one approved source key.  It does not carry transport
coordinates: the worker resolves that key through frozen route configuration and
passes the resulting request through the one public Source boundary.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast
from uuid import NAMESPACE_URL, uuid5

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

JsonObject = dict[str, object]

_AS_OF_DATE = "2026-01-15"
_RUN_CONFIG_PATH = (
    Path(__file__).resolve().parents[3] / "experiments/configs/m1-synthetic.json"
)
_MODEL_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
_WORLD_CLOCK: Mapping[str, object] = {
    "mode": "replay",
    "as_of": f"{_AS_OF_DATE}T23:59:59Z",
}
_RUN_ID = "20000000-0000-4000-8000-000000000425"
_ENTITY_ID = "30000000-0000-4000-8000-000000000425"
_FORBIDDEN_TASK_COORDINATES = frozenset(
    {
        "fixture_path",
        "http_transport",
        "lei",
        "locator",
        "mcp",
        "mcp_client",
        "resource",
        "url",
    }
)
_FORBIDDEN_CAPABILITY_NAMES = frozenset(
    {
        "connection",
        "cursor",
        "database",
        "database_url",
        "db",
        "dsn",
        "http_transport",
        "mcp",
        "mcp_client",
        "preserve_unretained",
        "raw_fetch",
        "transport",
        "url_fetcher",
        "urlopen",
    }
)
_FORBIDDEN_SOURCE_FACTORY_CONFIGURATION = frozenset(
    {
        "connection",
        "cursor",
        "database",
        "database_url",
        "db",
        "dsn",
        "mcp",
        "mcp_client",
        "preserve_unretained",
    }
)


class _SourcePort(Protocol):
    def fetch(
        self,
        request: Mapping[str, object],
        world_clock: Mapping[str, object],
    ) -> object: ...


class _ResearchSourceComposition(Protocol):
    def fetch(self, task: Mapping[str, object]) -> object: ...


class _RuntimeSourceFactory(Protocol):
    def __call__(self, **configuration: object) -> _SourcePort: ...


class _ResearchSourceCompositionFactory(Protocol):
    def __call__(
        self,
        *,
        source_routes: Mapping[str, Mapping[str, object]],
        world_clock: Mapping[str, object],
        retained_blob_root: Path,
        max_source_requests: int,
        runtime_source_factory: _RuntimeSourceFactory,
    ) -> _ResearchSourceComposition: ...


class _RuntimeConfigView(Protocol):
    role: str
    retained_blob_root: Path | None


class _RuntimeConfigFactory(Protocol):
    def from_env(self, environ: Mapping[str, str]) -> _RuntimeConfigView: ...


class _RuntimeSurface(Protocol):
    RuntimeConfig: _RuntimeConfigFactory
    RuntimeConfigurationError: type[Exception]


class _ProductionPortSurface(Protocol):
    def build_production_ports(self, config: object) -> Mapping[str, object]: ...


@dataclass(frozen=True, slots=True)
class _SourceFetch:
    request: Mapping[str, object]
    world_clock: Mapping[str, object]


@dataclass(slots=True)
class _FakeSource:
    adapter_id: str
    source: Mapping[str, object]
    preserve: Callable[[str, bytes], str]
    calls: list[_SourceFetch] = field(default_factory=list)

    def fetch(
        self,
        request: Mapping[str, object],
        world_clock: Mapping[str, object],
    ) -> Mapping[str, object]:
        detached_request = deepcopy(dict(request))
        detached_clock = deepcopy(dict(world_clock))
        self.calls.append(_SourceFetch(request=detached_request, world_clock=detached_clock))
        content = f"retained bytes from {self.adapter_id}".encode()
        content_digest = f"sha256:{sha256(content).hexdigest()}"
        blob_ref = self.preserve(content_digest, content)
        locator = _effective_locator(self.adapter_id, detached_request)
        source_id = self.source.get("source_id")
        assert isinstance(source_id, str)
        document_id = str(
            uuid5(NAMESPACE_URL, f"https://nodetrust.test/document/{self.adapter_id}")
        )
        document_version_id = str(
            uuid5(NAMESPACE_URL, f"https://nodetrust.test/version/{content_digest}")
        )
        return {
            "document_version_id": document_version_id,
            "document_id": document_id,
            "source_id": source_id,
            "content_digest": content_digest,
            "blob_ref": blob_ref,
            "retrieval_context": {
                "request_id": detached_request["request_id"],
                "request_digest": f"sha256:{'4' * 64}",
                "mode": detached_clock["mode"],
                "world_clock_as_of": detached_clock["as_of"],
                "locator": locator,
                "adapter_id": self.adapter_id,
                "adapter_version": "1.0.0",
                "ingress_port": "Source",
            },
            "published_at": f"{_AS_OF_DATE}T12:00:00Z",
            "published_at_unknown_reason": None,
            "fetched_at": detached_clock["as_of"],
            "valid_from": _AS_OF_DATE,
            "valid_to": None,
            "valid_from_unknown_reason": None,
            "recorded_from": detached_clock["as_of"],
            "recorded_to": None,
            "media_type": "application/json",
            "charset": "utf-8",
            "byte_size": len(content),
            "parser_version": "t425-fake-1.0.0",
            "integrity": {
                "algorithm": "sha-256",
                "verified_content_digest": content_digest,
                "verified_at": detached_clock["as_of"],
                "verifier_id": "t425-source-fake",
            },
        }


@dataclass(slots=True)
class _RecordingSourceFactory:
    configurations: list[Mapping[str, object]] = field(default_factory=list)
    sources: list[_FakeSource] = field(default_factory=list)

    def __call__(self, **configuration: object) -> _SourcePort:
        self.configurations.append(deepcopy(configuration))
        adapter_id = configuration.get("adapter_id")
        source = configuration.get("source")
        preserve = configuration.get("preserve")
        assert isinstance(adapter_id, str)
        assert isinstance(source, Mapping)
        assert callable(preserve)
        delegate = _FakeSource(
            adapter_id=adapter_id,
            source=cast(Mapping[str, object], source),
            preserve=cast(Callable[[str, bytes], str], preserve),
        )
        self.sources.append(delegate)
        return delegate

    @property
    def fetches(self) -> tuple[_SourceFetch, ...]:
        return tuple(call for source in self.sources for call in source.calls)


class _SourceSentinel:
    def probe(self) -> None:
        return None

    def fetch(self, task: Mapping[str, object]) -> object:
        raise AssertionError(f"unexpected Source fetch for {task!r}")


@dataclass(frozen=True, slots=True)
class _ProductionConfig:
    role: str
    mailbox_roots: Mapping[str, Path]
    operational_checkpoint_root: Path
    entity_id: str
    as_of: date
    database_url: str | None
    signing_key_path: Path | None
    signing_key_id: str | None
    graph_username: str | None
    graph_password: str | None
    egress_allowlist: Sequence[str]
    endpoint_allowlists: Mapping[str, tuple[str, ...]]
    run_config_path: Path | None
    run_config_hash: str | None
    model_credential: str | None
    source_routes: Mapping[str, Mapping[str, object]]
    world_clock: Mapping[str, object]
    retained_blob_root: Path
    max_source_requests: int


def _production_module() -> ModuleType:
    return import_module("nodetrust_worker.production_ports")


def _runtime_surface() -> _RuntimeSurface:
    return cast(_RuntimeSurface, import_module("nodetrust_worker.runtime"))


def _composition_factory_or_none() -> _ResearchSourceCompositionFactory | None:
    candidate = getattr(_production_module(), "create_research_source_composition", None)
    if not callable(candidate):
        return None
    return cast(_ResearchSourceCompositionFactory, candidate)


_REQUIRES_COMPOSITION = pytest.mark.skipif(
    _composition_factory_or_none() is None,
    reason="dependent T425 cases await create_research_source_composition",
)


def _composition_factory() -> _ResearchSourceCompositionFactory:
    factory = _composition_factory_or_none()
    if factory is None:
        pytest.skip("dependent T425 behavior awaits the public composition seam")
    return factory


def _source_id(source_key: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"https://nodetrust.test/source/{source_key}"))


def _request_id(source_key: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"https://nodetrust.test/request/{source_key}"))


def _routes(fixture_root: Path) -> dict[str, Mapping[str, object]]:
    return {
        "synthetic": {
            "adapter_id": "synthetic",
            "source": {"source_id": _source_id("synthetic")},
            "fixture_root": fixture_root,
            "request": {
                "request_id": _request_id("synthetic"),
                "fixture_path": "ownership/current.json",
                "locator": "synthetic://m1/ownership/current",
                "document_id": "40000000-0000-4000-8000-000000000425",
                "published_at": f"{_AS_OF_DATE}T12:00:00Z",
                "valid_from": _AS_OF_DATE,
                "valid_to": None,
                "media_type": "application/json",
                "charset": "utf-8",
            },
        },
        "registry": {
            "adapter_id": "gleif",
            "source": {"source_id": _source_id("registry")},
            "request": {
                "request_id": _request_id("registry"),
                "lei": "5493001KJTIIGC8Y1R12",
                "resource": "identity",
            },
        },
        "company-primary": {
            "adapter_id": "web-fetch",
            "source": {"source_id": _source_id("company-primary")},
            "approved_web_origins": ("https://filings.example",),
            "request": {
                "request_id": _request_id("company-primary"),
                "locator": "https://filings.example/acme/ownership.json",
            },
        },
    }


def _task(source_keys: Sequence[str]) -> JsonObject:
    suffix = "-".join(source_keys) or "missing"
    return {
        "task_id": str(uuid5(NAMESPACE_URL, f"https://nodetrust.test/task/{suffix}")),
        "question": "Which dated source identifies the current beneficial owner?",
        "entity_id": _ENTITY_ID,
        "predicate_scope": ["beneficial_owner"],
        "as_of": _AS_OF_DATE,
        "allowed_sources": list(source_keys),
        "freshness_target_days": 7,
        "reason": "gap",
        "budget": {
            "max_tokens_in": 100,
            "max_tokens_out": 50,
            "max_cost_usd": 0.25,
            "max_tool_calls": 1,
            "max_wall_seconds": 10,
        },
        "run_id": _RUN_ID,
        "seed": 425,
    }


def _exhaust_task_tool_budget(task: JsonObject) -> None:
    budget = cast(JsonObject, task["budget"])
    budget["max_tool_calls"] = 0


def _compose(
    tmp_path: Path,
    *,
    max_source_requests: int = 8,
) -> tuple[
    _ResearchSourceComposition,
    _RecordingSourceFactory,
    Path,
    Mapping[str, Mapping[str, object]],
]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    fixture_root = tmp_path / "fixtures"
    fixture_root.mkdir(exist_ok=True)
    retained_blob_root = tmp_path / "retained-blobs"
    retained_blob_root.mkdir(exist_ok=True)
    routes = _routes(fixture_root)
    source_factory = _RecordingSourceFactory()
    composition = _composition_factory()(
        source_routes=routes,
        world_clock=_WORLD_CLOCK,
        retained_blob_root=retained_blob_root,
        max_source_requests=max_source_requests,
        runtime_source_factory=source_factory,
    )
    return composition, source_factory, retained_blob_root, routes


def _effective_locator(adapter_id: str, request: Mapping[str, object]) -> str:
    if adapter_id == "gleif":
        return f"https://api.gleif.org/api/v1/lei-records/{request['lei']}"
    locator = request.get("locator")
    assert isinstance(locator, str)
    return locator


def _public_names(value: object) -> frozenset[str]:
    return frozenset(name.casefold() for name in dir(value) if not name.startswith("_"))


def _retained_path(root: Path, content_digest: str) -> Path:
    digest = content_digest.removeprefix("sha256:")
    return root / "sha256" / digest[:2] / digest


def _research_environment(tmp_path: Path, retained_blob_root: Path) -> dict[str, str]:
    route_roots = {
        "NODETRUST_RESEARCH_TASK_MAILBOX_ROOT": tmp_path / "research-task",
        "NODETRUST_EVIDENCE_PACK_MAILBOX_ROOT": tmp_path / "evidence-pack",
        "NODETRUST_UNSIGNED_CLAIMSET_MAILBOX_ROOT": tmp_path / "unsigned-claimset",
        "NODETRUST_OPERATIONAL_CHECKPOINT_ROOT": tmp_path / "checkpoint",
    }
    for root in route_roots.values():
        root.mkdir(parents=True, exist_ok=True)
    return {
        "NODETRUST_WORKER_ROLE": "research-worker",
        "NODETRUST_WORKER_MODE": "once",
        "NODETRUST_ENTITY_ID": _ENTITY_ID,
        "NODETRUST_AS_OF": _AS_OF_DATE,
        "NODETRUST_WORKER_POLL_SECONDS": "0",
        "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST": "https://filings.example",
        "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST": "https://extractor.example/v1",
        "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
        "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
        "NODETRUST_EXTRACTOR_API_KEY": "extractor-api-key-for-t452",
        "NODETRUST_RETAINED_BLOB_ROOT": str(retained_blob_root),
        **{key: str(root) for key, root in route_roots.items()},
    }


def _production_config(tmp_path: Path) -> _ProductionConfig:
    roots = {
        route_id: tmp_path / route_id
        for route_id in ("research-task", "evidence-pack", "unsigned-claimset")
    }
    checkpoint = tmp_path / "checkpoint"
    retained = tmp_path / "retained-blobs"
    fixture_root = tmp_path / "fixtures"
    for root in (*roots.values(), checkpoint, retained, fixture_root):
        root.mkdir(parents=True, exist_ok=True)
    return _ProductionConfig(
        role="research-worker",
        mailbox_roots=roots,
        operational_checkpoint_root=checkpoint,
        entity_id=_ENTITY_ID,
        as_of=date.fromisoformat(_AS_OF_DATE),
        database_url=None,
        signing_key_path=None,
        signing_key_id=None,
        graph_username=None,
        graph_password=None,
        egress_allowlist=(
            "https://extractor.example/v1",
            "https://filings.example",
        ),
        endpoint_allowlists={
            "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST": ("https://filings.example",),
            "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST": ("https://extractor.example/v1",),
        },
        run_config_path=_RUN_CONFIG_PATH,
        run_config_hash=_MODEL_RUN_CONFIG_HASH,
        model_credential="extractor-api-key-for-t452",
        source_routes=_routes(fixture_root),
        world_clock=_WORLD_CLOCK,
        retained_blob_root=retained,
        max_source_requests=8,
    )


def test_t425_public_research_source_composition_exists() -> None:
    """The initial RED is one absent public behavior, not an import failure."""

    candidate = _composition_factory_or_none()

    assert candidate is not None, (
        "T425 requires public create_research_source_composition in "
        "nodetrust_worker.production_ports"
    )
    parameters = inspect.signature(candidate).parameters
    assert {
        "source_routes",
        "world_clock",
        "retained_blob_root",
        "max_source_requests",
        "runtime_source_factory",
    } <= set(parameters)
    assert not any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    ), "the composition boundary must reject undeclared capabilities"
    assert _FORBIDDEN_CAPABILITY_NAMES.isdisjoint(parameters)


@_REQUIRES_COMPOSITION
def test_t425_composition_exposes_only_the_bounded_source_operation(tmp_path: Path) -> None:
    composition, source_factory, _, _ = _compose(tmp_path)

    public_names = _public_names(composition)

    assert "fetch" in public_names
    assert _FORBIDDEN_CAPABILITY_NAMES.isdisjoint(public_names)
    unchecked_factory = cast(Callable[..., object], _composition_factory())
    with pytest.raises(TypeError):
        unchecked_factory(
            source_routes=_routes(tmp_path / "fixtures"),
            world_clock=_WORLD_CLOCK,
            retained_blob_root=tmp_path,
            max_source_requests=1,
            runtime_source_factory=source_factory,
            database=object(),
        )


@_REQUIRES_COMPOSITION
def test_t425_production_ports_delegate_source_construction_to_the_bounded_composition(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _production_module()
    surface = cast(_ProductionPortSurface, module)
    config = _production_config(tmp_path)
    sentinel = _SourceSentinel()
    calls: list[Mapping[str, object]] = []

    def observed_composition(**kwargs: object) -> _ResearchSourceComposition:
        calls.append(dict(kwargs))
        return sentinel

    monkeypatch.setattr(module, "create_research_source_composition", observed_composition)

    ports = surface.build_production_ports(config)

    assert ports["source"] is sentinel
    assert len(calls) == 1
    assert calls[0]["source_routes"] == config.source_routes
    assert calls[0]["world_clock"] == config.world_clock
    assert calls[0]["retained_blob_root"] == config.retained_blob_root
    assert calls[0]["max_source_requests"] == config.max_source_requests
    assert callable(calls[0]["runtime_source_factory"])
    assert {
        "mailbox",
        "checkpoint_store",
        "runner",
        "source",
        "extraction_model",
    } == set(ports)
    assert {
        "planner_database",
        "committer_database",
        "database",
        "mcp",
        "mcp_client",
        "raw_fetch",
        "url_fetcher",
    }.isdisjoint(ports)


@pytest.mark.parametrize(
    ("source_key", "adapter_id", "locator"),
    (
        ("synthetic", "synthetic", "synthetic://m1/ownership/current"),
        (
            "registry",
            "gleif",
            "https://api.gleif.org/api/v1/lei-records/5493001KJTIIGC8Y1R12",
        ),
        (
            "company-primary",
            "web-fetch",
            "https://filings.example/acme/ownership.json",
        ),
    ),
)
@_REQUIRES_COMPOSITION
def test_t425_one_allowed_source_selects_one_exact_configured_locator_and_retains_bytes(
    tmp_path: Path,
    source_key: str,
    adapter_id: str,
    locator: str,
) -> None:
    composition, source_factory, retained_root, routes = _compose(tmp_path)
    task = _task([source_key])
    original_task = deepcopy(task)

    result = composition.fetch(task)

    assert task == original_task, "production composition must not rewrite its ResearchTask"
    assert len(source_factory.fetches) == 1
    source_fetch = source_factory.fetches[0]
    route_request = cast(Mapping[str, object], routes[source_key]["request"])
    assert source_fetch.request == route_request
    assert source_fetch.world_clock == _WORLD_CLOCK
    assert len(source_factory.sources) == 1
    assert source_factory.sources[0].adapter_id == adapter_id
    assert all(
        _FORBIDDEN_SOURCE_FACTORY_CONFIGURATION.isdisjoint(configuration)
        for configuration in source_factory.configurations
    )

    assert isinstance(result, Mapping)
    document = cast(Mapping[str, object], result)
    retrieval = cast(Mapping[str, object], document["retrieval_context"])
    assert retrieval["locator"] == locator
    assert retrieval["ingress_port"] == "Source"
    assert retrieval["world_clock_as_of"] == _WORLD_CLOCK["as_of"]
    assert _FORBIDDEN_TASK_COORDINATES.isdisjoint(document)
    assert {
        "claim",
        "claims",
        "decision",
        "evidence",
        "fact",
        "facts",
        "resolution",
    }.isdisjoint(document)

    content_digest = cast(str, document["content_digest"])
    retained = _retained_path(retained_root, content_digest)
    assert retained.is_file()
    assert retained.read_bytes() == f"retained bytes from {adapter_id}".encode()
    assert document["blob_ref"] == f"blob:{content_digest}"
    assert not (tmp_path / "evidence-pack" / "source-content").exists(), (
        "Source bytes belong in the configured retained store, not a mailbox subtree"
    )


@pytest.mark.parametrize(
    "mutate",
    (
        lambda task: task.pop("allowed_sources"),
        lambda task: task.__setitem__("allowed_sources", []),
        lambda task: task.__setitem__("allowed_sources", ["synthetic", "registry"]),
        lambda task: task.__setitem__("allowed_sources", ["opensanctions"]),
        lambda task: task.__setitem__("allowed_sources", ["unconfigured-primary"]),
        lambda task: task.__setitem__("mcp_client", object()),
        _exhaust_task_tool_budget,
    ),
    ids=(
        "missing-choice",
        "empty-choice",
        "ambiguous-choice",
        "denied-choice",
        "unconfigured-choice",
        "direct-mcp-capability",
        "invalid-request-budget",
    ),
)
@_REQUIRES_COMPOSITION
def test_t425_invalid_source_choices_are_rejected_before_source_transport(
    tmp_path: Path,
    mutate: Callable[[JsonObject], object],
) -> None:
    composition, source_factory, _, _ = _compose(tmp_path)
    task = _task(["synthetic"])
    mutate(task)

    with pytest.raises(ValueError):
        composition.fetch(task)

    assert source_factory.fetches == ()


@settings(
    max_examples=32,
    deadline=None,
    suppress_health_check=(HealthCheck.function_scoped_fixture,),
)
@given(
    suffix=st.text(
        alphabet="abcdefghijklmnopqrstuvwxyz0123456789-._~/%?=&",
        min_size=1,
        max_size=48,
    )
)
@_REQUIRES_COMPOSITION
def test_t425_task_supplied_locator_can_never_bypass_the_configured_route(
    tmp_path: Path,
    suffix: str,
) -> None:
    composition, source_factory, _, _ = _compose(tmp_path)
    task = _task(["company-primary"])
    task["locator"] = f"https://attacker.invalid/{suffix}"

    with pytest.raises(ValueError):
        composition.fetch(task)

    assert source_factory.fetches == ()


@_REQUIRES_COMPOSITION
def test_t425_world_clock_and_request_budget_remain_outside_transport_control(
    tmp_path: Path,
) -> None:
    composition, source_factory, _, _ = _compose(tmp_path, max_source_requests=1)

    composition.fetch(_task(["registry"]))
    with pytest.raises(ValueError):
        composition.fetch(_task(["company-primary"]))

    assert len(source_factory.fetches) == 1
    assert source_factory.fetches[0].world_clock == _WORLD_CLOCK

    other, other_factory, _, _ = _compose(tmp_path / "clock-mismatch")
    mismatched = _task(["synthetic"])
    mismatched["as_of"] = "2026-01-16"
    with pytest.raises(ValueError):
        other.fetch(mismatched)
    assert other_factory.fetches == ()


@_REQUIRES_COMPOSITION
def test_t425_runtime_config_parses_a_distinct_regular_retained_blob_root(
    tmp_path: Path,
) -> None:
    retained_root = tmp_path / "retained-blobs"
    retained_root.mkdir()
    config = _runtime_surface().RuntimeConfig.from_env(
        _research_environment(tmp_path, retained_root)
    )

    assert config.role == "research-worker"
    assert config.retained_blob_root == retained_root


@pytest.mark.parametrize("kind", ("missing", "file", "symlink"))
@_REQUIRES_COMPOSITION
def test_t425_runtime_refuses_an_unretained_or_aliased_blob_root(
    tmp_path: Path,
    kind: str,
) -> None:
    retained_root = tmp_path / "retained-blobs"
    if kind == "file":
        retained_root.write_bytes(b"not a retained directory")
    elif kind == "symlink":
        target = tmp_path / "retained-target"
        target.mkdir()
        retained_root.symlink_to(target, target_is_directory=True)
    environ = _research_environment(tmp_path, retained_root)
    if kind == "missing":
        environ.pop("NODETRUST_RETAINED_BLOB_ROOT")

    with pytest.raises(_runtime_surface().RuntimeConfigurationError):
        _runtime_surface().RuntimeConfig.from_env(environ)
