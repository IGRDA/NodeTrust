"""M1 contract tests for the model policy port."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast

import pytest

JsonObject = dict[str, object]


class _Transport(Protocol):
    def complete(
        self,
        *,
        provider: str,
        model: str,
        version: str,
        prompt: str,
        schema: type[object],
        parameters: Mapping[str, object],
    ) -> Mapping[str, object]: ...


class _ConfiguredPort(Protocol):
    def complete(
        self,
        *,
        role: str,
        prompt: str,
        schema: type[object],
    ) -> object: ...


class _ConfiguredPortFactory(Protocol):
    def __call__(
        self,
        *,
        assignments: Sequence[Mapping[str, object]],
        config_hash: str,
        transport: _Transport,
        secret_values: tuple[str, ...] = (),
    ) -> _ConfiguredPort: ...


class _ResponseRecord(Protocol):
    role: str
    provider: str
    model: str
    version: str
    config_hash: str
    output: Mapping[str, object]
    metadata: Mapping[str, object]
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_ms: float


class _Failure(Protocol):
    kind: str
    role: str
    provider: str
    model: str
    version: str
    config_hash: str
    message: str


class _ModelApi(Protocol):
    ModelPort: type[object]
    ConfiguredModelPort: _ConfiguredPortFactory
    ModelResponseRecord: type[object]
    ModelFailure: type[object]
    ModelPolicyError: type[Exception]


class _SchemaValidator(Protocol):
    def validate(self, instance: object) -> None: ...


class _DraftValidatorFactory(Protocol):
    def check_schema(self, schema: Mapping[str, object]) -> None: ...

    def __call__(self, schema: Mapping[str, object]) -> _SchemaValidator: ...


class _JsonSchemaApi(Protocol):
    Draft202012Validator: _DraftValidatorFactory


class _Answer:
    """Opaque structured-response type passed through the policy port."""


class _InjectedTransport:
    def __init__(
        self,
        result: JsonObject | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = result if result is not None else _transport_result()
        self.error = error
        self.calls: list[JsonObject] = []

    def complete(
        self,
        *,
        provider: str,
        model: str,
        version: str,
        prompt: str,
        schema: type[object],
        parameters: Mapping[str, object],
    ) -> Mapping[str, object]:
        self.calls.append(
            {
                "provider": provider,
                "model": model,
                "version": version,
                "prompt": prompt,
                "schema": schema,
                "parameters": dict(parameters),
            }
        )
        if self.error is not None:
            raise self.error
        return self.result


_MODULE_NAME = "nodetrust_models"
_REQUIRED_EXPORTS = (
    "ModelPort",
    "ConfiguredModelPort",
    "ModelResponseRecord",
    "ModelFailure",
    "ModelPolicyError",
)
_REPO_ROOT = Path(__file__).resolve().parents[3]
_ASSIGNMENT_SCHEMA_PATH = _REPO_ROOT / "contracts/schema/model_assignment.schema.json"
_CONFIG_HASH = "ab" * 32
_PROMPT = "Return the requested structured answer using only supplied evidence."
_SECRET = "sk-test-never-record-this"
_JSONSCHEMA = cast(_JsonSchemaApi, import_module("jsonschema"))


def _load_models() -> ModuleType | None:
    try:
        return import_module(_MODULE_NAME)
    except ModuleNotFoundError as error:
        if error.name == _MODULE_NAME:
            return None
        raise


_MODELS_MODULE = _load_models()
_MISSING_EXPORTS = (
    _REQUIRED_EXPORTS
    if _MODELS_MODULE is None
    else tuple(name for name in _REQUIRED_EXPORTS if not hasattr(_MODELS_MODULE, name))
)
requires_model_api = pytest.mark.skipif(
    bool(_MISSING_EXPORTS),
    reason="dependent INV-030 behavior requires the public Model API",
)


def _api() -> _ModelApi:
    assert _MODELS_MODULE is not None
    return cast(_ModelApi, _MODELS_MODULE)


def _load_assignment_schema() -> JsonObject:
    return cast(
        JsonObject,
        json.loads(_ASSIGNMENT_SCHEMA_PATH.read_text(encoding="utf-8")),
    )


def _assignment(role: str, provider: str, model: str) -> JsonObject:
    return {
        "role": role,
        "provider": provider,
        "model": model,
        "version": "2026-09-01",
        "prompt": {
            "path": f"prompts/{role}.txt",
            "version": "v1",
            "sha256": "1" * 64,
        },
        "schema": {
            "id": "https://nodetrust.local/schema/test_answer.schema.json",
            "version": "v1",
            "sha256": "2" * 64,
        },
        "parameters": {
            "temperature": 0,
            "top_p": 1,
            "max_output_tokens": 128,
            "seed": 7,
        },
        "fallback_policy": "forbid",
    }


def _assignments(
    *,
    extractor_provider: str = "mistral",
    extractor_model: str = "shared-structured-model",
    judge_provider: str = "groq",
    judge_model: str = "shared-structured-model",
) -> tuple[JsonObject, ...]:
    return (
        _assignment("adjudicator", "anthropic", "adjudicator-model"),
        _assignment("extractor", extractor_provider, extractor_model),
        _assignment("judge", judge_provider, judge_model),
        _assignment("planner", "openai", "planner-model"),
        _assignment("researcher", "openai", "research-model"),
        _assignment("resolver", "anthropic", "resolver-model"),
    )


def _transport_result() -> JsonObject:
    return {
        "output": {"answer": "The supplied evidence supports the requested statement."},
        "usage": {
            "tokens_in": 41,
            "tokens_out": 13,
            "cost_usd": 0.0042,
            "latency_ms": 87.5,
        },
        "metadata": {
            "request_id": "provider-request-1",
            "headers": {"authorization": f"Bearer {_SECRET}"},
            "diagnostic": f"credential={_SECRET}",
        },
    }


def _validate_assignments(assignments: Sequence[Mapping[str, object]]) -> None:
    schema = _load_assignment_schema()
    _JSONSCHEMA.Draft202012Validator.check_schema(schema)
    validator = _JSONSCHEMA.Draft202012Validator(schema)
    for assignment in assignments:
        validator.validate(assignment)


def _port(
    api: _ModelApi,
    assignments: Sequence[Mapping[str, object]],
    transport: _InjectedTransport,
) -> _ConfiguredPort:
    _validate_assignments(assignments)
    return api.ConfiguredModelPort(
        assignments=assignments,
        config_hash=_CONFIG_HASH,
        transport=transport,
        secret_values=(_SECRET,),
    )


def _complete(port: _ConfiguredPort, role: str) -> object:
    return port.complete(role=role, prompt=_PROMPT, schema=_Answer)


def _record(api: _ModelApi, outcome: object) -> _ResponseRecord:
    assert isinstance(outcome, api.ModelResponseRecord)
    return cast(_ResponseRecord, outcome)


def _failure(api: _ModelApi, outcome: object) -> _Failure:
    assert isinstance(outcome, api.ModelFailure)
    return cast(_Failure, outcome)


def _plain(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def test_model_api_is_exported_from_package_root() -> None:
    assert _MODELS_MODULE is not None, f"missing public package {_MODULE_NAME!r}"
    assert not _MISSING_EXPORTS, f"missing public exports: {_MISSING_EXPORTS!r}"


@requires_model_api
def test_model_port_is_structural_and_policy_does_not_inherit_it() -> None:
    api = _api()
    model_port = api.ModelPort
    configured_port = cast(type[object], api.ConfiguredModelPort)

    assert getattr(model_port, "_is_protocol", False) is True
    assert model_port not in configured_port.__mro__


@requires_model_api
def test_explicit_assignment_is_selected_without_eager_transport_setup() -> None:
    api = _api()
    transport = _InjectedTransport()
    assignments = _assignments()

    port = _port(api, assignments, transport)

    assert transport.calls == []
    outcome = _complete(port, "researcher")
    record = _record(api, outcome)
    assert len(transport.calls) == 1
    assert transport.calls[0] == {
        "provider": "openai",
        "model": "research-model",
        "version": "2026-09-01",
        "prompt": _PROMPT,
        "schema": _Answer,
        "parameters": {
            "temperature": 0,
            "top_p": 1,
            "max_output_tokens": 128,
            "seed": 7,
        },
    }
    assert record.role == "researcher"


@requires_model_api
def test_same_provider_with_different_model_ids_hard_fails_inv_030() -> None:
    api = _api()
    transport = _InjectedTransport()
    assignments = _assignments(
        extractor_provider="mistral",
        extractor_model="extractor-model",
        judge_provider="mistral",
        judge_model="judge-model",
    )

    with pytest.raises(api.ModelPolicyError):
        port = _port(api, assignments, transport)
        _complete(port, "judge")

    assert transport.calls == []


@requires_model_api
def test_different_providers_with_the_same_model_id_are_allowed() -> None:
    api = _api()
    transport = _InjectedTransport()
    port = _port(api, _assignments(), transport)

    outcome = _complete(port, "judge")

    record = _record(api, outcome)
    assert record.provider == "groq"
    assert record.model == "shared-structured-model"
    assert transport.calls[0]["provider"] == "groq"


@requires_model_api
def test_missing_role_assignment_hard_fails_without_an_implicit_choice() -> None:
    api = _api()
    transport = _InjectedTransport()
    assignments = tuple(
        assignment for assignment in _assignments() if assignment["role"] != "researcher"
    )

    with pytest.raises(api.ModelPolicyError):
        port = _port(api, assignments, transport)
        _complete(port, "researcher")

    assert transport.calls == []


@requires_model_api
def test_provider_failure_is_typed_and_never_falls_back() -> None:
    api = _api()
    transport = _InjectedTransport(
        error=RuntimeError(f"provider unavailable; credential={_SECRET}")
    )
    port = _port(api, _assignments(), transport)

    outcome = _complete(port, "researcher")

    failure = _failure(api, outcome)
    assert failure.kind == "provider_error"
    assert failure.provider == "openai"
    assert failure.model == "research-model"
    assert failure.version == "2026-09-01"
    assert failure.config_hash == _CONFIG_HASH
    assert _SECRET not in failure.message
    assert _SECRET not in repr(failure)
    assert len(transport.calls) == 1


@requires_model_api
def test_response_record_is_immutable_accounted_and_secret_safe() -> None:
    api = _api()
    raw_result = _transport_result()
    transport = _InjectedTransport(result=raw_result)
    port = _port(api, _assignments(), transport)

    record = _record(api, _complete(port, "researcher"))

    assert record.config_hash == _CONFIG_HASH
    assert (record.provider, record.model, record.version) == (
        "openai",
        "research-model",
        "2026-09-01",
    )
    assert (record.tokens_in, record.tokens_out) == (41, 13)
    assert record.cost_usd == pytest.approx(0.0042)
    assert record.latency_ms == pytest.approx(87.5)
    serialized_record = json.dumps(
        {"output": _plain(record.output), "metadata": _plain(record.metadata)},
        sort_keys=True,
    )
    assert _SECRET not in serialized_record

    cast(JsonObject, raw_result["output"])["answer"] = "mutated after completion"
    cast(JsonObject, raw_result["metadata"])["diagnostic"] = _SECRET
    assert record.output["answer"] == ("The supplied evidence supports the requested statement.")
    assert _SECRET not in json.dumps(_plain(record.metadata), sort_keys=True)
    with pytest.raises((AttributeError, TypeError)):
        setattr(record, "config_hash", "cd" * 32)
    with pytest.raises(TypeError):
        cast(JsonObject, record.output)["answer"] = "tampered"
