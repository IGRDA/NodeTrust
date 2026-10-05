"""Contract tests for endpoint-bound authentication through the adopted transport."""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from nodetrust_models import (
    AuthenticatedProviderAdapter,
    ConfiguredModelPort,
    LiteLLMTransport,
    ModelResponseRecord,
)

_CONFIG_HASH = "3" * 64
_ENDPOINT = "https://models.example.test/v1"
_CREDENTIAL = "t450-role-scoped-secret"
_PARAMETERS: dict[str, object] = {
    "temperature": 0.0,
    "top_p": 1.0,
    "max_output_tokens": 64,
    "seed": 7,
}
_ASSIGNMENT: dict[str, object] = {
    "role": "extractor",
    "provider": "mistral",
    "model": "mistral-small",
    "version": "2026-01-01",
    "prompt": {
        "path": "prompts/extract.txt",
        "version": "v1",
        "sha256": "1" * 64,
    },
    "schema": {
        "id": "claimset",
        "version": "v1",
        "sha256": "2" * 64,
    },
    "parameters": _PARAMETERS,
    "fallback_policy": "forbid",
}
_ENDPOINT_BINDING: dict[str, object] = {
    "role": "extractor",
    "provider": "mistral",
    "model": "mistral-small",
    "version": "2026-01-01",
    "url": _ENDPOINT,
}


class StructuredClaims:
    """Opaque schema identity passed unchanged to the adopted provider transport."""


class _CompletionProbe:
    def __init__(self, *, authenticated: bool) -> None:
        self.authenticated = authenticated
        self.calls: list[Mapping[str, object]] = []

    def __call__(self, **kwargs: object) -> Mapping[str, object]:
        call = dict(kwargs)
        if self.authenticated:
            # The secret is consumed for this one invocation and is deliberately not retained
            # by the probe, so later state checks measure the transport rather than the test spy.
            assert call.pop("api_key") == "t450-role-scoped-secret"
            assert call.pop("base_url") == _ENDPOINT
        else:
            assert "api_key" not in call
            assert "base_url" not in call

        self.calls.append(MappingProxyType(call))
        return {
            "id": "completion-request-7",
            "model": "mistral-small-2026-01-01",
            "created": 1_770_000_000,
            "system_fingerprint": "fp-t450",
            "choices": [
                {"message": {"content": ('{"claims":[{"subject":"Acme","confidence":0.75}]}')}}
            ],
            "usage": {"prompt_tokens": 13, "completion_tokens": 5},
        }


class _CostProbe:
    def __init__(self) -> None:
        self.responses: list[Mapping[str, object]] = []

    def __call__(self, **kwargs: object) -> float:
        assert set(kwargs) == {"completion_response"}
        response = kwargs["completion_response"]
        assert isinstance(response, Mapping)
        self.responses.append(response)
        return 0.03125


def _assert_exact_litellm_policy_call(call: Mapping[str, object]) -> None:
    assert call == {
        "model": "mistral/mistral-small",
        "messages": [{"role": "user", "content": "extract this claim"}],
        "response_format": StructuredClaims,
        "max_tokens": 64,
        "temperature": 0.0,
        "top_p": 1.0,
        "seed": 7,
    }


def _assert_exact_normalized_record(record: ModelResponseRecord) -> None:
    assert record.role == "extractor"
    assert record.provider == "mistral"
    assert record.model == "mistral-small"
    assert record.version == "2026-01-01"
    assert record.config_hash == _CONFIG_HASH
    assert isinstance(record.output, MappingProxyType)
    assert record.output == {
        "claims": ({"subject": "Acme", "confidence": 0.75},),
    }
    assert record.metadata == {
        "request_id": "completion-request-7",
        "response_model": "mistral-small-2026-01-01",
        "created": 1_770_000_000,
        "system_fingerprint": "fp-t450",
        "provider": "mistral",
        "requested_version": "2026-01-01",
    }
    assert record.tokens_in == 13
    assert record.tokens_out == 5
    assert record.cost_usd == 0.03125
    assert math.isfinite(record.latency_ms)
    assert record.latency_ms >= 0.0


def test_authenticated_adapter_passes_auth_only_as_litellm_call_inputs() -> None:
    completion = _CompletionProbe(authenticated=True)
    cost = _CostProbe()
    transport = LiteLLMTransport(
        completion=completion,
        cost_calculator=cost,
    )
    adapter = AuthenticatedProviderAdapter(
        assignment=_ASSIGNMENT,
        endpoint_binding=_ENDPOINT_BINDING,
        allowed_endpoints=(_ENDPOINT,),
        credential={"role": "extractor", "value": _CREDENTIAL},
        config_hash=_CONFIG_HASH,
        transport=transport,
    )
    environment_before = dict(os.environ)

    record = adapter.complete(prompt="extract this claim", schema=StructuredClaims)

    assert dict(os.environ) == environment_before
    assert isinstance(record, ModelResponseRecord)
    assert len(completion.calls) == 1
    _assert_exact_litellm_policy_call(completion.calls[0])
    assert len(cost.responses) == 1
    _assert_exact_normalized_record(record)

    # The credential belongs to the provider invocation only: neither the adopted transport,
    # its injected delegates, nor the normalized public value may persist or display it.
    visible_state: tuple[Any, ...] = (
        transport,
        vars(transport),
        completion.__dict__,
        cost.__dict__,
        record,
    )
    assert _CREDENTIAL not in repr(visible_state)
    assert "api_key" not in repr(visible_state)


def test_configured_model_port_keeps_credential_free_litellm_call_shape() -> None:
    completion = _CompletionProbe(authenticated=False)
    cost = _CostProbe()
    transport = LiteLLMTransport(
        completion=completion,
        cost_calculator=cost,
    )
    port = ConfiguredModelPort(
        assignments=(_ASSIGNMENT,),
        config_hash=_CONFIG_HASH,
        transport=transport,
    )
    environment_before = dict(os.environ)

    record = port.complete(
        role="extractor",
        prompt="extract this claim",
        schema=StructuredClaims,
    )

    assert dict(os.environ) == environment_before
    assert isinstance(record, ModelResponseRecord)
    assert len(completion.calls) == 1
    _assert_exact_litellm_policy_call(completion.calls[0])
    assert len(cost.responses) == 1
    _assert_exact_normalized_record(record)
    assert _CREDENTIAL not in repr((transport, vars(transport), record))
