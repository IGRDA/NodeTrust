"""T427 RED: authenticated model composition from one frozen RunConfig.

The worker owns capability selection, not provider policy.  It must verify the
caller-selected RunConfig, select exactly one assignment for its fixed process,
and delegate the resulting endpoint/credential binding to the public models
package without recreating a second transport protocol.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable, Collection, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast

import pytest

JsonObject = dict[str, object]

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_RUN_CONFIG_TEMPLATE = _REPOSITORY_ROOT / "experiments/configs/m1-synthetic.json"
_RESTRICTED_PROXY = "http://model-egress-proxy:8080"
_SECRETS: Mapping[str, str] = {
    "planner": "t427-planner-secret-never-render",
    "extractor": "t427-extractor-secret-never-render",
    "judge": "t427-judge-secret-never-render",
}
_ENDPOINTS: Mapping[str, str] = {
    "planner": "https://openai.models.example.test/v1",
    "extractor": "https://mistral.models.example.test/v1",
    "judge": "https://gemini.models.example.test/v1",
}
_CREDENTIAL_KEYS: Mapping[str, str] = {
    "planner": "NODETRUST_PLANNER_API_KEY",
    "extractor": "NODETRUST_EXTRACTOR_API_KEY",
    "judge": "NODETRUST_JUDGE_API_KEY",
}
_PROCESS_CASES = (
    ("planner", "planner", "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST", "planning_model"),
    (
        "research-worker",
        "extractor",
        "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST",
        "extraction_model",
    ),
    ("committer", "judge", "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST", "judge_model"),
)
_FORBIDDEN_COMPOSITION_CAPABILITIES = frozenset(
    {
        "browser",
        "connection",
        "cursor",
        "database",
        "database_url",
        "db",
        "dns",
        "dsn",
        "fetch",
        "http_client",
        "mcp",
        "mcp_client",
        "proxy",
        "search",
        "source",
        "transport_response",
        "url_fetcher",
        "urlopen",
    }
)


class _Answer:
    """Opaque structured response type passed through the adopted model boundary."""


class _WorkerModelPort(Protocol):
    def probe(self) -> None: ...

    def complete(self, *, role: str, prompt: str, schema: type[object]) -> object: ...


class _AuthenticatedCompositionFactory(Protocol):
    def __call__(
        self,
        *,
        run_config_path: Path,
        expected_config_hash: str,
        assignment_role: str,
        endpoint_allowlist: Sequence[str],
        credential: str,
    ) -> _WorkerModelPort: ...


class _RuntimeConfigView(Protocol):
    role: str
    run_config_path: Path | None
    run_config_hash: str | None
    restricted_model_proxy_url: str | None


class _RuntimeConfigFactory(Protocol):
    def from_env(self, environ: Mapping[str, str]) -> _RuntimeConfigView: ...


class _RuntimeSurface(Protocol):
    RuntimeConfig: _RuntimeConfigFactory
    RuntimeConfigurationError: type[Exception]


class _ProductionSurface(Protocol):
    def build_production_ports(self, config: object) -> Mapping[str, object]: ...


class _Canonicalizer(Protocol):
    def __call__(self, value: object) -> bytes: ...


class _AdapterFactory(Protocol):
    def __call__(
        self,
        *,
        assignment: Mapping[str, object],
        endpoint_binding: Mapping[str, object],
        allowed_endpoints: Collection[str],
        credential: Mapping[str, object] | None,
        config_hash: str,
        transport: object,
    ) -> object: ...


@dataclass(frozen=True, slots=True)
class _AdapterCall:
    assignment: Mapping[str, object]
    endpoint_binding: Mapping[str, object]
    allowed_endpoints: tuple[str, ...]
    credential: Mapping[str, object] | None
    config_hash: str
    transport: object


@dataclass(slots=True)
class _AdapterSentinel:
    completions: list[tuple[str, type[object]]] = field(default_factory=list)

    def complete(self, *, prompt: str, schema: type[object]) -> Mapping[str, object]:
        self.completions.append((prompt, schema))
        return {"adapter": "authenticated-public-boundary"}


@dataclass(slots=True)
class _PublicModelsRecorder:
    transport: object = field(default_factory=object)
    adapter: _AdapterSentinel = field(default_factory=_AdapterSentinel)
    transport_constructions: int = 0
    adapter_calls: list[_AdapterCall] = field(default_factory=list)

    def create_transport(self) -> object:
        self.transport_constructions += 1
        return self.transport

    def create_adapter(
        self,
        *,
        assignment: Mapping[str, object],
        endpoint_binding: Mapping[str, object],
        allowed_endpoints: Collection[str],
        credential: Mapping[str, object] | None,
        config_hash: str,
        transport: object,
    ) -> _AdapterSentinel:
        self.adapter_calls.append(
            _AdapterCall(
                assignment=deepcopy(dict(assignment)),
                endpoint_binding=deepcopy(dict(endpoint_binding)),
                allowed_endpoints=tuple(allowed_endpoints),
                credential=(
                    None if credential is None else deepcopy(dict(credential))
                ),
                config_hash=config_hash,
                transport=transport,
            )
        )
        return self.adapter


@dataclass(slots=True)
class _FailingTransport:
    secret: str
    calls: list[JsonObject] = field(default_factory=list)

    def complete(
        self,
        *,
        endpoint: str,
        credential: str,
        provider: str,
        model: str,
        version: str,
        prompt: str,
        schema: type[object],
        parameters: Mapping[str, object],
    ) -> object:
        self.calls.append(
            {
                "endpoint": endpoint,
                "credential": credential,
                "provider": provider,
                "model": model,
                "version": version,
                "prompt": prompt,
                "schema": schema,
                "parameters": dict(parameters),
            }
        )
        raise RuntimeError(f"provider refused credential {self.secret}")


@dataclass(slots=True)
class _ProductionModelSentinel:
    probes: int = 0

    def probe(self) -> None:
        self.probes += 1

    def complete(self, *, role: str, prompt: str, schema: type[object]) -> object:
        del role, prompt, schema
        raise AssertionError("production model transport must not run during composition")


class _DatabaseSentinel:
    """A construction-only database delegate; any operation is an escaped capability."""

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"unexpected database operation during composition: {name}")


class _VerifierSentinel:
    def verify(self, artifact_address: str) -> object:
        raise AssertionError(f"unexpected verification during composition: {artifact_address}")


def _production_module() -> ModuleType:
    return import_module("nodetrust_worker.production_ports")


def _runtime_surface() -> _RuntimeSurface:
    return cast(_RuntimeSurface, import_module("nodetrust_worker.runtime"))


def _composition_factory_or_none() -> _AuthenticatedCompositionFactory | None:
    candidate = getattr(_production_module(), "create_authenticated_model_composition", None)
    if not callable(candidate):
        return None
    return cast(_AuthenticatedCompositionFactory, candidate)


_REQUIRES_COMPOSITION = pytest.mark.skipif(
    _composition_factory_or_none() is None,
    reason="dependent T427 cases await create_authenticated_model_composition",
)


def _composition_factory() -> _AuthenticatedCompositionFactory:
    factory = _composition_factory_or_none()
    if factory is None:
        pytest.skip("dependent T427 behavior awaits the public composition seam")
    return factory


def _template_config() -> JsonObject:
    decoded: object = json.loads(_RUN_CONFIG_TEMPLATE.read_text(encoding="utf-8"))
    if not isinstance(decoded, dict) or not all(isinstance(key, str) for key in decoded):
        raise AssertionError("the retained MIL-1 RunConfig template must be an object")
    return deepcopy(cast(JsonObject, decoded))


def _canonical_hash(config: Mapping[str, object]) -> str:
    projection = {key: deepcopy(value) for key, value in config.items() if key != "config_hash"}
    public = import_module("nodetrust_orchestration")
    canonicalize = cast(_Canonicalizer, getattr(public, "canonicalize_rfc8785"))
    return sha256(canonicalize(projection)).hexdigest()


def _write_config(path: Path, config: JsonObject, *, repin: bool = True) -> str:
    detached = deepcopy(config)
    if repin:
        detached["config_hash"] = _canonical_hash(detached)
    declared_hash = detached.get("config_hash")
    if not isinstance(declared_hash, str):
        raise AssertionError("test RunConfig requires a declared hash")
    path.write_text(
        json.dumps(detached, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
        encoding="utf-8",
    )
    return declared_hash


def _materialize_config(
    tmp_path: Path,
    *,
    mutate: Callable[[JsonObject], None] | None = None,
    repin: bool = True,
) -> tuple[Path, str, JsonObject]:
    config = _template_config()
    if mutate is not None:
        mutate(config)
    path = tmp_path / "selected-run-config.json"
    declared_hash = _write_config(path, config, repin=repin)
    persisted = cast(JsonObject, json.loads(path.read_text(encoding="utf-8")))
    return path, declared_hash, persisted


def _assignments(config: Mapping[str, object]) -> list[JsonObject]:
    value = config.get("model_assignments")
    if not isinstance(value, list):
        raise AssertionError("test RunConfig requires model assignments")
    assignments: list[JsonObject] = []
    for raw in value:
        if not isinstance(raw, dict) or not all(isinstance(key, str) for key in raw):
            raise AssertionError("test model assignment must be an object")
        assignments.append(cast(JsonObject, raw))
    return assignments


def _assignment(config: Mapping[str, object], role: str) -> JsonObject:
    selected = [item for item in _assignments(config) if item.get("role") == role]
    if len(selected) != 1:
        raise AssertionError(f"test RunConfig must contain one {role} assignment")
    return deepcopy(selected[0])


def _remove_planner_assignment(config: JsonObject) -> None:
    config["model_assignments"] = [
        item for item in _assignments(config) if item.get("role") != "planner"
    ]


def _duplicate_planner_assignment(config: JsonObject) -> None:
    assignments = _assignments(config)
    assignments.append(deepcopy(_assignment(config, "planner")))
    config["model_assignments"] = assignments


def _collapse_extractor_and_judge_provider(config: JsonObject) -> None:
    extractor = _assignment(config, "extractor")
    extractor_provider = extractor["provider"]
    for assignment in _assignments(config):
        if assignment.get("role") == "judge":
            assignment["provider"] = extractor_provider
            return
    raise AssertionError("test RunConfig lacks judge assignment")


def _permit_fallback(config: JsonObject) -> None:
    for assignment in _assignments(config):
        if assignment.get("role") == "planner":
            assignment["fallback_policy"] = "allow"
            return
    raise AssertionError("test RunConfig lacks planner assignment")


def _tamper_selected_assignment(config: JsonObject) -> None:
    for assignment in _assignments(config):
        if assignment.get("role") == "planner":
            assignment["model"] = "tampered-model"
            return
    raise AssertionError("test RunConfig lacks planner assignment")


def _endpoint_binding(assignment: Mapping[str, object], endpoint: str) -> JsonObject:
    return {
        "role": assignment["role"],
        "provider": assignment["provider"],
        "model": assignment["model"],
        "version": assignment["version"],
        "url": endpoint,
    }


def _install_public_models_recorder(
    monkeypatch: pytest.MonkeyPatch,
    recorder: _PublicModelsRecorder,
) -> None:
    models = import_module("nodetrust_models")
    monkeypatch.setattr(models, "LiteLLMTransport", recorder.create_transport)
    monkeypatch.setattr(models, "AuthenticatedProviderAdapter", recorder.create_adapter)

    def forbidden_configured_port(*args: object, **kwargs: object) -> object:
        del args, kwargs
        raise AssertionError("worker must not recreate the response-supplied model protocol")

    monkeypatch.setattr(models, "ConfiguredModelPort", forbidden_configured_port)


def _install_failing_transport(
    monkeypatch: pytest.MonkeyPatch,
    transport: _FailingTransport,
) -> None:
    models = import_module("nodetrust_models")
    monkeypatch.setattr(models, "LiteLLMTransport", lambda: transport)

    def forbidden_configured_port(*args: object, **kwargs: object) -> object:
        del args, kwargs
        raise AssertionError("worker must use AuthenticatedProviderAdapter")

    monkeypatch.setattr(models, "ConfiguredModelPort", forbidden_configured_port)


def _expect_rejection(action: Callable[[], object]) -> Exception:
    try:
        action()
    except Exception as error:
        assert not isinstance(error, AssertionError)
        assert type(error) is not Exception
        return error
    pytest.fail("T427 accepted invalid authenticated model configuration", pytrace=False)


def _typed_root_environment(tmp_path: Path, role: str) -> dict[str, str]:
    root_names: Mapping[str, tuple[str, ...]] = {
        "planner": ("research-task",),
        "research-worker": ("research-task", "evidence-pack", "unsigned-claimset"),
        "committer": ("signed-claimset",),
    }
    variables = {
        "research-task": "NODETRUST_RESEARCH_TASK_MAILBOX_ROOT",
        "evidence-pack": "NODETRUST_EVIDENCE_PACK_MAILBOX_ROOT",
        "unsigned-claimset": "NODETRUST_UNSIGNED_CLAIMSET_MAILBOX_ROOT",
        "signed-claimset": "NODETRUST_SIGNED_CLAIMSET_MAILBOX_ROOT",
    }
    roots = {
        variables[name]: tmp_path / name
        for name in root_names[role]
    }
    roots["NODETRUST_OPERATIONAL_CHECKPOINT_ROOT"] = tmp_path / "checkpoint"
    for root in roots.values():
        root.mkdir(parents=True, exist_ok=True)
    return {key: str(root) for key, root in roots.items()}


def _runtime_environment(
    tmp_path: Path,
    *,
    process_role: str,
    assignment_role: str,
    config_path: Path,
    config_hash: str,
) -> dict[str, str]:
    environment = {
        "NODETRUST_WORKER_ROLE": process_role,
        "NODETRUST_WORKER_MODE": "once",
        "NODETRUST_ENTITY_ID": "entity-t427",
        "NODETRUST_AS_OF": "2026-06-01",
        "NODETRUST_WORKER_POLL_SECONDS": "0",
        "NODETRUST_RUN_CONFIG_PATH": str(config_path),
        "NODETRUST_RUN_CONFIG_HASH": config_hash,
        _CREDENTIAL_KEYS[assignment_role]: _SECRETS[assignment_role],
        **_typed_root_environment(tmp_path, process_role),
    }
    if process_role == "planner":
        environment.update(
            {
                "NODETRUST_PLANNER_DATABASE_URL": (
                    "postgresql://nodetrust_planner@db/nodetrust"
                ),
                "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST": _ENDPOINTS[assignment_role],
            }
        )
    elif process_role == "research-worker":
        retained_root = tmp_path / "retained-blobs"
        retained_root.mkdir(parents=True, exist_ok=True)
        environment.update(
            {
                "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST": "https://sources.example.test",
                "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST": _ENDPOINTS[assignment_role],
                "NODETRUST_RETAINED_BLOB_ROOT": str(retained_root),
            }
        )
    elif process_role == "committer":
        environment.update(
            {
                "NODETRUST_COMMITTER_DATABASE_URL": (
                    "postgresql://nodetrust_committer@db/nodetrust"
                ),
                "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": _ENDPOINTS[assignment_role],
                "NODETRUST_RESTRICTED_MODEL_PROXY_URL": _RESTRICTED_PROXY,
                "HTTP_PROXY": _RESTRICTED_PROXY,
                "HTTPS_PROXY": _RESTRICTED_PROXY,
                "NO_PROXY": "postgres",
            }
        )
    else:
        raise AssertionError(f"unsupported test role: {process_role}")
    return environment


def _replace_construction_only_dependencies(
    monkeypatch: pytest.MonkeyPatch,
    module: ModuleType,
) -> None:
    storage = getattr(module, "nodetrust_storage")
    monkeypatch.setattr(
        storage,
        "create_planner_database_port",
        lambda _dsn: _DatabaseSentinel(),
    )
    monkeypatch.setattr(
        storage,
        "create_committer_database_port",
        lambda _dsn: _DatabaseSentinel(),
    )
    orchestration = getattr(module, "nodetrust_orchestration")
    monkeypatch.setattr(
        orchestration,
        "create_claimset_verifier",
        lambda **_kwargs: _VerifierSentinel(),
    )

    def forbidden_network(*args: object, **kwargs: object) -> object:
        del args, kwargs
        raise AssertionError("model composition must not perform a network call")

    urllib_module = getattr(module, "urllib")
    monkeypatch.setattr(urllib_module.request, "urlopen", forbidden_network)


def test_t427_public_authenticated_model_composition_exists() -> None:
    """The initial RED is one absent public behavior, not a cascade of failures."""

    module = _production_module()
    candidate = _composition_factory_or_none()

    assert candidate is not None, (
        "T427 requires public create_authenticated_model_composition in "
        "nodetrust_worker.production_ports"
    )
    parameters = inspect.signature(candidate).parameters
    assert {
        "run_config_path",
        "expected_config_hash",
        "assignment_role",
        "endpoint_allowlist",
        "credential",
    } <= set(parameters)
    assert not any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
    ), "the model composition boundary must reject undeclared capabilities"
    assert _FORBIDDEN_COMPOSITION_CAPABILITIES.isdisjoint(parameters)
    exports = getattr(module, "__all__", ())
    assert "create_authenticated_model_composition" in exports


@pytest.mark.parametrize(
    "assignment_role",
    ("planner", "extractor", "judge"),
)
@_REQUIRES_COMPOSITION
def test_t427_composition_selects_exact_assignment_and_public_authenticated_adapter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    assignment_role: str,
) -> None:
    config_path, config_hash, config = _materialize_config(tmp_path)
    expected_assignment = _assignment(config, assignment_role)
    endpoint = _ENDPOINTS[assignment_role]
    secret = _SECRETS[assignment_role]
    recorder = _PublicModelsRecorder()
    _install_public_models_recorder(monkeypatch, recorder)

    port = _composition_factory()(
        run_config_path=config_path,
        expected_config_hash=config_hash,
        assignment_role=assignment_role,
        endpoint_allowlist=(endpoint,),
        credential=secret,
    )

    assert recorder.transport_constructions == 1
    assert recorder.adapter_calls == [
        _AdapterCall(
            assignment=expected_assignment,
            endpoint_binding=_endpoint_binding(expected_assignment, endpoint),
            allowed_endpoints=(endpoint,),
            credential={"role": assignment_role, "value": secret},
            config_hash=config_hash,
            transport=recorder.transport,
        )
    ]
    port.probe()
    assert recorder.adapter.completions == []

    result = port.complete(
        role=assignment_role,
        prompt="Return the one schema-valid result.",
        schema=_Answer,
    )

    assert result == {"adapter": "authenticated-public-boundary"}
    assert recorder.adapter.completions == [
        ("Return the one schema-valid result.", _Answer)
    ]
    other_role = "judge" if assignment_role != "judge" else "extractor"
    with pytest.raises(Exception) as raised:
        port.complete(role=other_role, prompt="cross-role", schema=_Answer)
    assert not isinstance(raised.value, AssertionError)
    assert recorder.adapter.completions == [
        ("Return the one schema-valid result.", _Answer)
    ]


@_REQUIRES_COMPOSITION
def test_t427_provider_failure_is_typed_redacted_and_never_rerouted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path, config_hash, config = _materialize_config(tmp_path)
    expected = _assignment(config, "extractor")
    secret = _SECRETS["extractor"]
    transport = _FailingTransport(secret=secret)
    _install_failing_transport(monkeypatch, transport)

    port = _composition_factory()(
        run_config_path=config_path,
        expected_config_hash=config_hash,
        assignment_role="extractor",
        endpoint_allowlist=(_ENDPOINTS["extractor"],),
        credential=secret,
    )
    port.probe()
    assert transport.calls == []

    outcome = port.complete(
        role="extractor",
        prompt="Extract only claims supported by evidence.",
        schema=_Answer,
    )

    models = import_module("nodetrust_models")
    assert isinstance(outcome, getattr(models, "ModelFailure"))
    failure = cast(object, outcome)
    assert getattr(failure, "kind") == "provider_error"
    assert getattr(failure, "role") == "extractor"
    assert getattr(failure, "provider") == expected["provider"]
    assert getattr(failure, "model") == expected["model"]
    assert getattr(failure, "version") == expected["version"]
    assert getattr(failure, "config_hash") == config_hash
    assert secret not in f"{failure!s} {failure!r}"
    assert len(transport.calls) == 1, "fallback must not cause a second provider call"
    assert transport.calls[0] == {
        "endpoint": _ENDPOINTS["extractor"],
        "credential": secret,
        "provider": expected["provider"],
        "model": expected["model"],
        "version": expected["version"],
        "prompt": "Extract only claims supported by evidence.",
        "schema": _Answer,
        "parameters": expected["parameters"],
    }


@pytest.mark.parametrize(
    "case",
    (
        "missing-file",
        "directory",
        "symlink",
        "wrong-expected-hash",
        "tampered-content",
        "missing-assignment",
        "duplicate-assignment",
        "provider-collision",
        "fallback-permitted",
    ),
)
@_REQUIRES_COMPOSITION
def test_t427_invalid_run_config_rejects_before_any_model_transport(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    config_path, config_hash, _ = _materialize_config(tmp_path)
    if case == "missing-file":
        config_path.unlink()
    elif case == "directory":
        config_path.unlink()
        config_path.mkdir()
    elif case == "symlink":
        target = tmp_path / "real-run-config.json"
        config_path.replace(target)
        config_path.symlink_to(target)
    elif case == "wrong-expected-hash":
        config_hash = "0" * 64
    elif case == "tampered-content":
        tampered = _template_config()
        _tamper_selected_assignment(tampered)
        _write_config(config_path, tampered, repin=False)
    else:
        mutations: Mapping[str, Callable[[JsonObject], None]] = {
            "missing-assignment": _remove_planner_assignment,
            "duplicate-assignment": _duplicate_planner_assignment,
            "provider-collision": _collapse_extractor_and_judge_provider,
            "fallback-permitted": _permit_fallback,
        }
        config_path, config_hash, _ = _materialize_config(
            tmp_path,
            mutate=mutations[case],
        )
    transport = _FailingTransport(secret=_SECRETS["planner"])
    _install_failing_transport(monkeypatch, transport)

    error = _expect_rejection(
        lambda: _composition_factory()(
            run_config_path=config_path,
            expected_config_hash=config_hash,
            assignment_role="planner",
            endpoint_allowlist=(_ENDPOINTS["planner"],),
            credential=_SECRETS["planner"],
        )
    )

    assert transport.calls == []
    diagnostic = f"{error!s} {error!r}"
    assert _SECRETS["planner"] not in diagnostic
    assert config_hash not in diagnostic
    assert str(config_path) not in diagnostic


@pytest.mark.parametrize(
    ("assignment_role", "endpoint_allowlist", "credential"),
    (
        ("researcher", (_ENDPOINTS["planner"],), _SECRETS["planner"]),
        ("adjudicator", (_ENDPOINTS["judge"],), _SECRETS["judge"]),
        ("research-worker", (_ENDPOINTS["extractor"],), _SECRETS["extractor"]),
        ("planner", (), _SECRETS["planner"]),
        (
            "planner",
            (_ENDPOINTS["planner"], "https://fallback.models.example.test/v1"),
            _SECRETS["planner"],
        ),
        ("planner", ("http://openai.models.example.test/v1",), _SECRETS["planner"]),
        ("planner", (_ENDPOINTS["planner"],), ""),
        ("planner", (_ENDPOINTS["planner"],), " \t "),
    ),
)
@_REQUIRES_COMPOSITION
def test_t427_role_endpoint_and_credential_mismatch_fail_without_transport(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    assignment_role: str,
    endpoint_allowlist: tuple[str, ...],
    credential: str,
) -> None:
    config_path, config_hash, _ = _materialize_config(tmp_path)
    transport = _FailingTransport(secret="never-called")
    _install_failing_transport(monkeypatch, transport)

    _expect_rejection(
        lambda: _composition_factory()(
            run_config_path=config_path,
            expected_config_hash=config_hash,
            assignment_role=assignment_role,
            endpoint_allowlist=endpoint_allowlist,
            credential=credential,
        )
    )

    assert transport.calls == []


@pytest.mark.parametrize(
    ("process_role", "assignment_role", "_endpoint_key", "_port_name"),
    _PROCESS_CASES,
)
@_REQUIRES_COMPOSITION
def test_t427_runtime_requires_and_redacts_exact_role_model_inputs(
    tmp_path: Path,
    process_role: str,
    assignment_role: str,
    _endpoint_key: str,
    _port_name: str,
) -> None:
    config_path, config_hash, _ = _materialize_config(tmp_path)
    environment = _runtime_environment(
        tmp_path / process_role,
        process_role=process_role,
        assignment_role=assignment_role,
        config_path=config_path,
        config_hash=config_hash,
    )

    config = _runtime_surface().RuntimeConfig.from_env(environment)

    assert config.role == process_role
    assert config.run_config_path == config_path
    assert config.run_config_hash == config_hash
    if process_role == "committer":
        assert config.restricted_model_proxy_url == _RESTRICTED_PROXY
    else:
        assert config.restricted_model_proxy_url is None
    rendering = f"{config!s} {config!r}"
    assert _SECRETS[assignment_role] not in rendering
    assert config_hash not in rendering
    assert str(config_path) not in rendering


@pytest.mark.parametrize(
    ("process_role", "assignment_role", "_endpoint_key", "_port_name"),
    _PROCESS_CASES,
)
@pytest.mark.parametrize("missing", ("run-config-path", "run-config-hash", "credential"))
@_REQUIRES_COMPOSITION
def test_t427_runtime_rejects_missing_model_identity_without_ambient_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    process_role: str,
    assignment_role: str,
    _endpoint_key: str,
    _port_name: str,
    missing: str,
) -> None:
    config_path, config_hash, _ = _materialize_config(tmp_path)
    environment = _runtime_environment(
        tmp_path / process_role,
        process_role=process_role,
        assignment_role=assignment_role,
        config_path=config_path,
        config_hash=config_hash,
    )
    removed_key = {
        "run-config-path": "NODETRUST_RUN_CONFIG_PATH",
        "run-config-hash": "NODETRUST_RUN_CONFIG_HASH",
        "credential": _CREDENTIAL_KEYS[assignment_role],
    }[missing]
    environment.pop(removed_key)
    monkeypatch.setenv("NODETRUST_RUN_CONFIG_PATH", str(config_path))
    monkeypatch.setenv("NODETRUST_RUN_CONFIG_HASH", config_hash)
    monkeypatch.setenv(_CREDENTIAL_KEYS[assignment_role], _SECRETS[assignment_role])
    monkeypatch.setenv("OPENAI_API_KEY", "ambient-openai-fallback-forbidden")
    monkeypatch.setenv("MISTRAL_API_KEY", "ambient-mistral-fallback-forbidden")
    monkeypatch.setenv("GEMINI_API_KEY", "ambient-gemini-fallback-forbidden")

    error = _expect_rejection(
        lambda: _runtime_surface().RuntimeConfig.from_env(environment)
    )

    diagnostic = f"{error!s} {error!r}"
    assert _SECRETS[assignment_role] not in diagnostic
    assert "ambient-openai-fallback-forbidden" not in diagnostic
    assert "ambient-mistral-fallback-forbidden" not in diagnostic
    assert "ambient-gemini-fallback-forbidden" not in diagnostic


@pytest.mark.parametrize(
    ("process_role", "assignment_role", "_endpoint_key", "_port_name"),
    _PROCESS_CASES,
)
@_REQUIRES_COMPOSITION
def test_t427_runtime_rejects_cross_role_model_credentials(
    tmp_path: Path,
    process_role: str,
    assignment_role: str,
    _endpoint_key: str,
    _port_name: str,
) -> None:
    config_path, config_hash, _ = _materialize_config(tmp_path)
    environment = _runtime_environment(
        tmp_path / process_role,
        process_role=process_role,
        assignment_role=assignment_role,
        config_path=config_path,
        config_hash=config_hash,
    )
    other_roles = sorted(set(_CREDENTIAL_KEYS) - {assignment_role})
    environment[_CREDENTIAL_KEYS[other_roles[0]]] = _SECRETS[other_roles[0]]

    error = _expect_rejection(
        lambda: _runtime_surface().RuntimeConfig.from_env(environment)
    )

    diagnostic = f"{error!s} {error!r}"
    for secret in _SECRETS.values():
        assert secret not in diagnostic


@_REQUIRES_COMPOSITION
def test_t427_committer_rejects_proxy_escape_before_model_composition(
    tmp_path: Path,
) -> None:
    config_path, config_hash, _ = _materialize_config(tmp_path)
    environment = _runtime_environment(
        tmp_path / "committer",
        process_role="committer",
        assignment_role="judge",
        config_path=config_path,
        config_hash=config_hash,
    )
    environment["HTTPS_PROXY"] = "http://attacker-proxy.invalid:8080"

    error = _expect_rejection(
        lambda: _runtime_surface().RuntimeConfig.from_env(environment)
    )

    diagnostic = f"{error!s} {error!r}"
    assert _SECRETS["judge"] not in diagnostic
    assert "attacker-proxy.invalid" not in diagnostic


@pytest.mark.parametrize(
    ("process_role", "assignment_role", "endpoint_key", "port_name"),
    _PROCESS_CASES,
)
@_REQUIRES_COMPOSITION
def test_t427_production_ports_delegate_only_frozen_role_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    process_role: str,
    assignment_role: str,
    endpoint_key: str,
    port_name: str,
) -> None:
    config_path, config_hash, _ = _materialize_config(tmp_path)
    environment = _runtime_environment(
        tmp_path / process_role,
        process_role=process_role,
        assignment_role=assignment_role,
        config_path=config_path,
        config_hash=config_hash,
    )
    config = _runtime_surface().RuntimeConfig.from_env(environment)
    module = _production_module()
    _replace_construction_only_dependencies(monkeypatch, module)
    sentinel = _ProductionModelSentinel()
    calls: list[Mapping[str, object]] = []

    def observed_composition(**kwargs: object) -> _ProductionModelSentinel:
        calls.append(dict(kwargs))
        return sentinel

    monkeypatch.setattr(module, "create_authenticated_model_composition", observed_composition)

    ports = cast(_ProductionSurface, module).build_production_ports(config)

    assert ports[port_name] is sentinel
    assert sentinel.probes == 0
    assert calls == [
        {
            "run_config_path": config_path,
            "expected_config_hash": config_hash,
            "assignment_role": assignment_role,
            "endpoint_allowlist": (_ENDPOINTS[assignment_role],),
            "credential": _SECRETS[assignment_role],
        }
    ]
    assert _FORBIDDEN_COMPOSITION_CAPABILITIES.isdisjoint(calls[0])
    assert endpoint_key in environment


@_REQUIRES_COMPOSITION
def test_t427_custom_response_supplied_assignment_protocol_is_removed() -> None:
    module = _production_module()

    assert not hasattr(module, "_AllowlistedModelPort")
    assert not hasattr(module, "_RetainedModelTransport")
