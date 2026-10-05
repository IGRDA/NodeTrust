"""T139: public contract for immutable, independently judged model identities."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import Any, Mapping

import nodetrust_models as models
import pytest
from hypothesis import given
from hypothesis import strategies as st


def _m3_policy_api() -> tuple[type[Any], type[Any], type[Any]]:
    """Resolve the public M3 boundary with assertion failures instead of import errors."""

    required = ("ProviderIdentity", "ProviderBinding", "ProviderAllowlist")
    missing = tuple(name for name in required if not hasattr(models, name))
    assert not missing, (
        "M3 model-policy public boundary is incomplete; missing exports: "
        f"{', '.join(missing)}"
    )
    return tuple(getattr(models, name) for name in required)


def _assignment(*, role: str, provider: str, model: str, version: str = "2026-09-01") -> dict[str, object]:
    return {
        "role": role,
        "provider": provider,
        "model": model,
        "version": version,
        "prompt": {"path": "prompts/test", "version": "v1", "sha256": "a" * 64},
        "schema": {"id": "test.schema", "version": "v1", "sha256": "b" * 64},
        "parameters": {"temperature": 0, "top_p": 1, "max_output_tokens": 16, "seed": 0},
        "fallback_policy": "forbid",
    }


def test_provider_identity_is_immutable_and_rejects_floating_or_blank_components() -> None:
    """Provider/model/version identity is a fixed policy value, not mutable transport state."""

    identity_type, _binding_type, _allowlist_type = _m3_policy_api()
    identity = identity_type(provider="judge-provider", model="judge-model", version="2026-09-01")

    assert (identity.provider, identity.model, identity.version) == (
        "judge-provider",
        "judge-model",
        "2026-09-01",
    )
    with pytest.raises((FrozenInstanceError, AttributeError, TypeError)):
        identity.provider = "replacement-provider"

    for kwargs in (
        {"provider": "", "model": "judge-model", "version": "2026-09-01"},
        {"provider": "judge-provider", "model": "", "version": "2026-09-01"},
        {"provider": "judge-provider", "model": "judge-model", "version": "latest"},
    ):
        with pytest.raises(models.ModelPolicyError):
            identity_type(**kwargs)


def test_allowlist_binds_exact_role_identity_to_a_secure_endpoint() -> None:
    """Only an explicitly allowlisted HTTPS endpoint may carry a role's fixed identity."""

    identity_type, binding_type, allowlist_type = _m3_policy_api()
    identity = identity_type(provider="judge-provider", model="judge-model", version="2026-09-01")
    allowlist = allowlist_type(
        identities={"judge": identity},
        endpoints={"judge": "https://models.example.test/v1/judge"},
    )

    binding = allowlist.binding_for("judge")
    assert isinstance(binding, binding_type)
    assert (binding.role, binding.identity, binding.endpoint) == (
        "judge",
        identity,
        "https://models.example.test/v1/judge",
    )
    with pytest.raises((FrozenInstanceError, AttributeError, TypeError)):
        binding.endpoint = "https://replacement.example.test/v1"

    for invalid_endpoint in (
        "http://models.example.test/v1/judge",
        "https://user:secret@models.example.test/v1/judge",
        "https://models.example.test/v1/judge#fragment",
    ):
        with pytest.raises(models.ModelPolicyError):
            allowlist_type(
                identities={"judge": identity},
                endpoints={"judge": invalid_endpoint},
            )
    with pytest.raises(models.ModelPolicyError):
        allowlist_type(
            identities={"judge": identity},
            endpoints={"extractor": "https://models.example.test/v1/extractor"},
        )


@given(st.from_regex(r"[a-z][a-z0-9-]{0,15}", fullmatch=True))
def test_same_provider_is_rejected_even_when_the_models_differ(judge_model: str) -> None:
    """INV-030 compares provider identities, never merely the selected model IDs."""

    _m3_policy_api()
    registry_type: Any = models.AssignmentRegistry
    with pytest.raises(models.ModelPolicyError, match="INV-030"):
        registry_type(
            (
                _assignment(role="extractor", provider="provider-a", model="extractor-model"),
                _assignment(role="judge", provider="provider-a", model=judge_model),
            ),
        )


class _FailingTransport:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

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
            },
        )
        raise RuntimeError("provider timeout")


def test_provider_failure_makes_one_call_and_returns_no_substituted_identity() -> None:
    """ADR-0037: a forbidden fallback produces the original typed provider failure."""

    _m3_policy_api()
    transport = _FailingTransport()
    port = models.ConfiguredModelPort(
        assignments=(
            _assignment(role="extractor", provider="provider-a", model="extractor-model"),
        ),
        config_hash="c" * 64,
        transport=transport,
    )

    result = port.complete(role="extractor", prompt="judge only this passage", schema=dict)

    assert len(transport.calls) == 1
    assert isinstance(result, models.ModelFailure)
    assert (result.provider, result.model, result.version) == (
        "provider-a",
        "extractor-model",
        "2026-09-01",
    )
