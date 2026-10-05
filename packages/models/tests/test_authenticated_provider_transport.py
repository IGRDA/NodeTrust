"""CTR-029 contract tests for endpoint-bound authenticated model composition."""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from importlib import import_module
from types import ModuleType
from typing import Protocol, cast

import pytest

JsonObject = dict[str, object]


class _Answer:
    """Opaque structured response type delegated to the provider transport."""


class _BoundModel(Protocol):
    def complete(self, *, prompt: str, schema: type[object]) -> object: ...


class _AuthenticatedTransport(Protocol):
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
    ) -> object: ...


class _AuthenticatedAdapterFactory(Protocol):
    def __call__(
        self,
        *,
        assignment: Mapping[str, object],
        endpoint_binding: Mapping[str, object],
        allowed_endpoints: Collection[str],
        credential: Mapping[str, object] | None,
        config_hash: str,
        transport: _AuthenticatedTransport,
    ) -> _BoundModel: ...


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


class _ModelsApi(Protocol):
    AuthenticatedProviderAdapter: _AuthenticatedAdapterFactory
    ModelResponseRecord: type[object]
    ModelFailure: type[object]
    ModelPolicyError: type[Exception]


class _FakeTransport:
    """Credential-aware provider stand-in; it never opens a network connection."""

    def __init__(
        self,
        *,
        result: object | None = None,
        error: Exception | None = None,
    ) -> None:
        self.result = _transport_result() if result is None else result
        self.error = error
        self.calls: list[JsonObject] = []
        self.parameter_mutation_rejected = False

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
        try:
            cast(JsonObject, parameters)["temperature"] = 1
        except TypeError:
            self.parameter_mutation_rejected = True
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
        if self.error is not None:
            raise self.error
        return self.result


_MODULE_NAME = "nodetrust_models"
_REQUIRED_EXPORTS = (
    "AuthenticatedProviderAdapter",
    "ModelResponseRecord",
    "ModelFailure",
    "ModelPolicyError",
)
_CONFIG_HASH = "a7" * 32
_ENDPOINT = "https://models.example.test/v1/structured-completions"
_OTHER_ENDPOINT = "https://backup.example.test/v1/structured-completions"
_PROMPT = "Return one structured answer supported by the supplied evidence."
_SECRET = "role-researcher-secret-never-record"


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
requires_authenticated_adapter = pytest.mark.skipif(
    bool(_MISSING_EXPORTS),
    reason="dependent CTR-029 behavior requires the public authenticated adapter",
)


def _api() -> _ModelsApi:
    assert _MODELS_MODULE is not None
    return cast(_ModelsApi, _MODELS_MODULE)


def _assignment() -> JsonObject:
    return {
        "role": "researcher",
        "provider": "openai",
        "model": "research-model",
        "version": "2026-09-01",
        "prompt": {
            "path": "prompts/m1/researcher.md",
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


def _endpoint_binding() -> JsonObject:
    return {
        "role": "researcher",
        "provider": "openai",
        "model": "research-model",
        "version": "2026-09-01",
        "url": _ENDPOINT,
    }


def _credential() -> JsonObject:
    return {"role": "researcher", "value": _SECRET}


def _transport_result() -> JsonObject:
    return {
        "output": {"answer": "The retained evidence supports the statement."},
        "usage": {
            "tokens_in": 37,
            "tokens_out": 11,
            "cost_usd": 0.0031,
            "latency_ms": 64.5,
        },
        "metadata": {
            "request_id": "provider-request-426",
            "authorization": f"Bearer {_SECRET}",
            "diagnostic": f"credential={_SECRET}",
        },
    }


def _adapter(
    api: _ModelsApi,
    transport: _FakeTransport,
    *,
    assignment: Mapping[str, object] | None = None,
    endpoint_binding: Mapping[str, object] | None = None,
    allowed_endpoints: Collection[str] = (_ENDPOINT,),
    credential: Mapping[str, object] | None = None,
) -> _BoundModel:
    return api.AuthenticatedProviderAdapter(
        assignment=_assignment() if assignment is None else assignment,
        endpoint_binding=(_endpoint_binding() if endpoint_binding is None else endpoint_binding),
        allowed_endpoints=allowed_endpoints,
        credential=_credential() if credential is None else credential,
        config_hash=_CONFIG_HASH,
        transport=transport,
    )


def _record(api: _ModelsApi, outcome: object) -> _ResponseRecord:
    assert isinstance(outcome, api.ModelResponseRecord)
    return cast(_ResponseRecord, outcome)


def _failure(api: _ModelsApi, outcome: object) -> _Failure:
    assert isinstance(outcome, api.ModelFailure)
    return cast(_Failure, outcome)


def _plain(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def test_authenticated_provider_adapter_is_exported_from_package_root() -> None:
    assert _MODELS_MODULE is not None, f"missing public package {_MODULE_NAME!r}"
    assert not _MISSING_EXPORTS, f"missing public exports: {_MISSING_EXPORTS!r}"


@requires_authenticated_adapter
def test_exact_assignment_endpoint_and_role_credential_are_bound_once(
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    api = _api()
    raw_result = _transport_result()
    transport = _FakeTransport(result=raw_result)
    adapter = _adapter(api, transport)

    assert transport.calls == []
    record = _record(
        api,
        adapter.complete(prompt=_PROMPT, schema=_Answer),
    )

    assert transport.calls == [
        {
            "endpoint": _ENDPOINT,
            "credential": _SECRET,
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
    ]
    assert transport.parameter_mutation_rejected is True
    assert (
        record.role,
        record.provider,
        record.model,
        record.version,
        record.config_hash,
    ) == (
        "researcher",
        "openai",
        "research-model",
        "2026-09-01",
        _CONFIG_HASH,
    )
    assert record.output == {"answer": "The retained evidence supports the statement."}
    assert (record.tokens_in, record.tokens_out) == (37, 11)
    assert record.cost_usd == pytest.approx(0.0031)
    assert record.latency_ms == pytest.approx(64.5)

    serialized = json.dumps(
        {
            "output": _plain(record.output),
            "metadata": _plain(record.metadata),
        },
        sort_keys=True,
    )
    captured = capsys.readouterr()
    assert _SECRET not in serialized
    assert _SECRET not in repr(adapter)
    assert _SECRET not in repr(record)
    assert _SECRET not in caplog.text
    assert _SECRET not in captured.out
    assert _SECRET not in captured.err

    cast(JsonObject, raw_result["output"])["answer"] = "changed later"
    cast(JsonObject, raw_result["metadata"])["diagnostic"] = _SECRET
    assert record.output["answer"] == "The retained evidence supports the statement."
    with pytest.raises((AttributeError, TypeError)):
        setattr(record, "config_hash", "00" * 32)
    with pytest.raises(TypeError):
        cast(JsonObject, record.output)["answer"] = "tampered"


@requires_authenticated_adapter
def test_caller_mutation_cannot_rebind_assignment_endpoint_or_credential() -> None:
    api = _api()
    assignment = _assignment()
    endpoint_binding = _endpoint_binding()
    credential = _credential()
    transport = _FakeTransport()
    adapter = _adapter(
        api,
        transport,
        assignment=assignment,
        endpoint_binding=endpoint_binding,
        credential=credential,
    )

    assignment["provider"] = "attacker-provider"
    cast(JsonObject, assignment["parameters"])["max_output_tokens"] = 999
    endpoint_binding["url"] = _OTHER_ENDPOINT
    endpoint_binding["provider"] = "attacker-provider"
    credential["role"] = "judge"
    credential["value"] = "replacement-secret"

    record = _record(api, adapter.complete(prompt=_PROMPT, schema=_Answer))

    assert len(transport.calls) == 1
    assert transport.calls[0]["endpoint"] == _ENDPOINT
    assert transport.calls[0]["credential"] == _SECRET
    assert transport.calls[0]["provider"] == "openai"
    assert transport.calls[0]["parameters"] == {
        "temperature": 0,
        "top_p": 1,
        "max_output_tokens": 128,
        "seed": 7,
    }
    assert record.provider == "openai"


@pytest.mark.parametrize(
    "credential",
    [
        pytest.param(None, id="absent"),
        pytest.param({}, id="empty"),
        pytest.param({"role": "researcher"}, id="missing-value"),
        pytest.param({"role": "researcher", "value": ""}, id="blank-value"),
        pytest.param({"role": "judge", "value": _SECRET}, id="wrong-role"),
    ],
)
@requires_authenticated_adapter
def test_absent_or_mismatched_role_credential_fails_before_transport(
    credential: Mapping[str, object] | None,
) -> None:
    api = _api()
    transport = _FakeTransport()

    with pytest.raises(api.ModelPolicyError, match="credential|role") as caught:
        api.AuthenticatedProviderAdapter(
            assignment=_assignment(),
            endpoint_binding=_endpoint_binding(),
            allowed_endpoints=(_ENDPOINT,),
            credential=credential,
            config_hash=_CONFIG_HASH,
            transport=transport,
        )

    assert _SECRET not in str(caught.value)
    assert _SECRET not in repr(caught.value)
    assert transport.calls == []


def _changed_binding(**changes: object) -> JsonObject:
    binding = _endpoint_binding()
    binding.update(changes)
    return binding


@pytest.mark.parametrize(
    ("endpoint_binding", "allowed_endpoints"),
    [
        pytest.param(
            _changed_binding(url="http://models.example.test/v1/completions"),
            ("http://models.example.test/v1/completions",),
            id="not-https",
        ),
        pytest.param(
            _endpoint_binding(),
            (_OTHER_ENDPOINT,),
            id="not-allowlisted",
        ),
        pytest.param(
            _changed_binding(role="judge"),
            (_ENDPOINT,),
            id="role-mismatch",
        ),
        pytest.param(
            _changed_binding(provider="mistral"),
            (_ENDPOINT,),
            id="provider-mismatch",
        ),
        pytest.param(
            _changed_binding(model="other-model"),
            (_ENDPOINT,),
            id="model-mismatch",
        ),
        pytest.param(
            _changed_binding(version="2026-09-02"),
            (_ENDPOINT,),
            id="version-mismatch",
        ),
    ],
)
@requires_authenticated_adapter
def test_endpoint_must_be_https_allowlisted_and_match_the_exact_assignment(
    endpoint_binding: Mapping[str, object],
    allowed_endpoints: Collection[str],
) -> None:
    api = _api()
    transport = _FakeTransport()

    with pytest.raises(
        api.ModelPolicyError,
        match="HTTPS|allowlist|assignment|endpoint|role|provider|model|version",
    ):
        _adapter(
            api,
            transport,
            endpoint_binding=endpoint_binding,
            allowed_endpoints=allowed_endpoints,
        )

    assert transport.calls == []


@requires_authenticated_adapter
def test_provider_error_is_typed_redacted_and_never_rerouted() -> None:
    api = _api()
    transport = _FakeTransport(
        error=RuntimeError(f"provider unavailable at {_ENDPOINT}; credential={_SECRET}; try backup")
    )
    adapter = _adapter(
        api,
        transport,
        allowed_endpoints=(_ENDPOINT, _OTHER_ENDPOINT),
    )

    failure = _failure(api, adapter.complete(prompt=_PROMPT, schema=_Answer))

    assert failure.kind == "provider_error"
    assert (
        failure.role,
        failure.provider,
        failure.model,
        failure.version,
        failure.config_hash,
    ) == (
        "researcher",
        "openai",
        "research-model",
        "2026-09-01",
        _CONFIG_HASH,
    )
    assert _SECRET not in failure.message
    assert _SECRET not in repr(failure)
    assert len(transport.calls) == 1
    assert transport.calls[0]["endpoint"] == _ENDPOINT
    assert all(call["endpoint"] != _OTHER_ENDPOINT for call in transport.calls)


@pytest.mark.parametrize(
    "malformed",
    [
        pytest.param([], id="non-object-response"),
        pytest.param({"output": {"answer": "x"}}, id="missing-accounting"),
        pytest.param(
            {
                "output": "not-structured",
                "usage": {
                    "tokens_in": 1,
                    "tokens_out": 1,
                    "cost_usd": 0,
                    "latency_ms": 1,
                },
            },
            id="non-object-output",
        ),
        pytest.param(
            {
                "output": {"answer": "x"},
                "usage": {
                    "tokens_in": -1,
                    "tokens_out": 1,
                    "cost_usd": 0,
                    "latency_ms": 1,
                },
            },
            id="invalid-accounting",
        ),
    ],
)
@requires_authenticated_adapter
def test_malformed_response_fails_closed_without_fallback(malformed: object) -> None:
    api = _api()
    transport = _FakeTransport(result=malformed)
    adapter = _adapter(
        api,
        transport,
        allowed_endpoints=(_ENDPOINT, _OTHER_ENDPOINT),
    )

    outcome = adapter.complete(prompt=_PROMPT, schema=_Answer)

    failure = _failure(api, outcome)
    assert failure.kind in {"provider_error", "malformed_response"}
    assert failure.role == "researcher"
    assert failure.provider == "openai"
    assert failure.model == "research-model"
    assert failure.version == "2026-09-01"
    assert failure.config_hash == _CONFIG_HASH
    assert _SECRET not in failure.message
    assert _SECRET not in repr(failure)
    assert len(transport.calls) == 1
    assert transport.calls[0]["endpoint"] == _ENDPOINT
