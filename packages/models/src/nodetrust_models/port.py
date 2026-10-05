"""Deep model policy boundary over an adopted transport."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Final, Protocol

from .allowlist import ProviderAllowlist
from .assignments import AssignmentRegistry, ModelAssignment, ModelPolicyError
from .providers import ProviderIdentity
from .recordings import (
    ModelFailure,
    ModelResponseRecord,
    ModelTransportFailure,
    frozen_redacted_mapping,
    redact_text,
    usage_integer,
    usage_number,
)

_CONFIG_HASH_PATTERN: Final = re.compile(r"^[0-9a-f]{64}$")


class ModelTransport(Protocol):
    """The small normalized surface delegated to LiteLLM or a deterministic test transport."""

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


class ModelPort(Protocol):
    """Resolve an explicit role assignment and return a retained typed outcome."""

    def complete(
        self,
        *,
        role: str,
        prompt: str,
        schema: type[object],
    ) -> ModelResponseRecord | ModelFailure: ...


class _AuthenticatedTransport(Protocol):
    """Credential-aware provider transport supplied by runtime composition."""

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


class AuthenticatedProviderAdapter:
    """Bind one assignment to one authenticated HTTPS provider endpoint."""

    __slots__ = ("_bound_complete",)

    def __init__(
        self,
        *,
        assignment: Mapping[str, object],
        endpoint_binding: Mapping[str, object],
        allowed_endpoints: Collection[str],
        credential: Mapping[str, object] | None,
        config_hash: str,
        transport: _AuthenticatedTransport,
    ) -> None:
        parsed_assignment = ModelAssignment.from_mapping(assignment)
        endpoint = _validated_endpoint(
            endpoint_binding,
            assignment=parsed_assignment,
            allowed_endpoints=allowed_endpoints,
        )
        secret = _validated_credential(credential, role=parsed_assignment.role)
        _validate_config_hash(config_hash)
        complete = getattr(transport, "complete", None)
        if not callable(complete):
            raise TypeError("transport must provide complete(...)")

        role = parsed_assignment.role
        provider = parsed_assignment.provider
        model = parsed_assignment.model
        version = parsed_assignment.version
        parameters = parsed_assignment.parameters

        def bound_complete(
            *,
            prompt: str,
            schema: type[object],
        ) -> ModelResponseRecord | ModelFailure:
            if not isinstance(prompt, str) or not prompt.strip():
                raise ModelPolicyError("prompt must be a nonblank string")
            if not isinstance(schema, type):
                raise ModelPolicyError("schema must be a response type")

            try:
                raw = complete(
                    endpoint=endpoint,
                    credential=secret,
                    provider=provider,
                    model=model,
                    version=version,
                    prompt=prompt,
                    schema=schema,
                    parameters=parameters,
                )
                return _authenticated_record(
                    raw,
                    role=role,
                    provider=provider,
                    model=model,
                    version=version,
                    config_hash=config_hash,
                    secret=secret,
                )
            except Exception as error:
                return ModelFailure(
                    kind="provider_error",
                    role=role,
                    provider=provider,
                    model=model,
                    version=version,
                    config_hash=config_hash,
                    message=redact_text(str(error), secret_values=(secret,)),
                )

        self._bound_complete = bound_complete

    def complete(
        self,
        *,
        prompt: str,
        schema: type[object],
    ) -> ModelResponseRecord | ModelFailure:
        """Invoke the sole bound endpoint without fallback or rerouting."""

        return self._bound_complete(prompt=prompt, schema=schema)


class ConfiguredModelPort:
    """Own assignment, independence, accounting, redaction, and no-fallback policy."""

    def __init__(
        self,
        *,
        assignments: Sequence[Mapping[str, object]],
        config_hash: str,
        transport: ModelTransport,
        secret_values: tuple[str, ...] = (),
    ) -> None:
        if not isinstance(config_hash, str) or _CONFIG_HASH_PATTERN.fullmatch(config_hash) is None:
            raise ModelPolicyError("config_hash must be lowercase SHA-256 hex")
        if not callable(getattr(transport, "complete", None)):
            raise TypeError("transport must provide complete(...)")
        if any(not isinstance(secret, str) or not secret for secret in secret_values):
            raise ModelPolicyError("secret_values must contain nonempty strings")
        self._assignments = AssignmentRegistry(assignments)
        self._config_hash = config_hash
        self._transport = transport
        self._secret_values = tuple(secret_values)

    def complete(
        self,
        *,
        role: str,
        prompt: str,
        schema: type[object],
    ) -> ModelResponseRecord | ModelFailure:
        assignment = self._assignments.for_role(role)
        if not isinstance(prompt, str) or not prompt.strip():
            raise ModelPolicyError("prompt must be a nonblank string")
        if not isinstance(schema, type):
            raise ModelPolicyError("schema must be a response type")

        try:
            raw = self._transport.complete(
                provider=assignment.provider,
                model=assignment.model,
                version=assignment.version,
                prompt=prompt,
                schema=schema,
                parameters=assignment.parameters,
            )
            return self._record_success(raw, role=assignment.role)
        except ModelTransportFailure as error:
            return ModelFailure(
                kind=error.kind,
                role=assignment.role,
                provider=assignment.provider,
                model=assignment.model,
                version=assignment.version,
                config_hash=self._config_hash,
                message=redact_text(str(error), secret_values=self._secret_values),
            )
        except Exception as error:
            return ModelFailure(
                kind="provider_error",
                role=assignment.role,
                provider=assignment.provider,
                model=assignment.model,
                version=assignment.version,
                config_hash=self._config_hash,
                message=redact_text(str(error), secret_values=self._secret_values),
            )

    def _record_success(
        self,
        raw: Mapping[str, object],
        *,
        role: str,
    ) -> ModelResponseRecord:
        if not isinstance(raw, Mapping):
            raise TypeError("model transport result must be an object")
        usage = raw.get("usage")
        if not isinstance(usage, Mapping):
            raise TypeError("model transport result requires usage accounting")
        assignment = self._assignments.for_role(role)
        tokens_in = _optional_usage_integer(
            usage.get("tokens_in"),
            field_name="transport.usage.tokens_in",
        )
        tokens_out = _optional_usage_integer(
            usage.get("tokens_out"),
            field_name="transport.usage.tokens_out",
        )
        cost_usd = _optional_usage_number(
            usage.get("cost_usd"),
            field_name="transport.usage.cost_usd",
        )
        unknown_reason = usage.get("unknown_reason")
        usage_is_unknown = any(
            item is None for item in (tokens_in, tokens_out, cost_usd)
        )
        if usage_is_unknown:
            if not isinstance(unknown_reason, str) or not unknown_reason.strip():
                raise ValueError(
                    "unknown model usage requires a nonblank usage_unknown_reason"
                )
        elif unknown_reason is not None:
            raise ValueError("known model usage cannot carry usage_unknown_reason")
        return ModelResponseRecord(
            role=role,
            provider=assignment.provider,
            model=assignment.model,
            version=assignment.version,
            config_hash=self._config_hash,
            output=frozen_redacted_mapping(
                raw.get("output"),
                field_name="transport.output",
                secret_values=self._secret_values,
            ),
            metadata=frozen_redacted_mapping(
                raw.get("metadata", {}),
                field_name="transport.metadata",
                secret_values=self._secret_values,
            ),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost_usd,
            latency_ms=usage_number(
                usage.get("latency_ms"),
                field_name="transport.usage.latency_ms",
            ),
            usage_unknown_reason=unknown_reason if isinstance(unknown_reason, str) else None,
        )


def _optional_usage_integer(value: object, *, field_name: str) -> int | None:
    return None if value is None else usage_integer(value, field_name=field_name)


def _optional_usage_number(value: object, *, field_name: str) -> float | None:
    return None if value is None else usage_number(value, field_name=field_name)


def _validated_endpoint(
    value: Mapping[str, object],
    *,
    assignment: ModelAssignment,
    allowed_endpoints: Collection[str],
) -> str:
    fields = frozenset({"role", "provider", "model", "version", "url"})
    if not isinstance(value, Mapping) or set(value) != fields:
        raise ModelPolicyError("endpoint binding fields must match exactly")
    if isinstance(allowed_endpoints, (str, bytes, bytearray)) or any(
        not isinstance(candidate, str) for candidate in allowed_endpoints
    ):
        raise ModelPolicyError("endpoint allowlist must contain only URLs")

    expected = {
        "role": assignment.role,
        "provider": assignment.provider,
        "model": assignment.model,
        "version": assignment.version,
    }
    for field_name, expected_value in expected.items():
        if value.get(field_name) != expected_value:
            raise ModelPolicyError(
                f"endpoint {field_name} must match the exact model assignment"
            )

    endpoint = value.get("url")
    if not isinstance(endpoint, str) or not endpoint.strip():
        raise ModelPolicyError("endpoint URL must be a nonblank string")
    if endpoint not in allowed_endpoints:
        raise ModelPolicyError("endpoint is not present in the allowlist")
    identity = ProviderIdentity(
        provider=assignment.provider,
        model=assignment.model,
        version=assignment.version,
    )
    return ProviderAllowlist(
        identities={assignment.role: identity},
        endpoints={assignment.role: endpoint},
    ).binding_for(assignment.role).endpoint


def _validated_credential(
    value: Mapping[str, object] | None,
    *,
    role: str,
) -> str:
    if not isinstance(value, Mapping) or set(value) != {"role", "value"}:
        raise ModelPolicyError("credential requires exact role and value fields")
    if value.get("role") != role:
        raise ModelPolicyError("credential role must match the model assignment role")
    secret = value.get("value")
    if not isinstance(secret, str) or not secret.strip():
        raise ModelPolicyError("credential value must be a nonblank string")
    return secret


def _validate_config_hash(value: str) -> None:
    if not isinstance(value, str) or _CONFIG_HASH_PATTERN.fullmatch(value) is None:
        raise ModelPolicyError("config_hash must be lowercase SHA-256 hex")


def _authenticated_record(
    raw: object,
    *,
    role: str,
    provider: str,
    model: str,
    version: str,
    config_hash: str,
    secret: str,
) -> ModelResponseRecord:
    if not isinstance(raw, Mapping):
        raise TypeError("model transport result must be an object")
    usage = raw.get("usage")
    if not isinstance(usage, Mapping):
        raise TypeError("model transport result requires usage accounting")
    secret_values = (secret,)
    return ModelResponseRecord(
        role=role,
        provider=provider,
        model=model,
        version=version,
        config_hash=config_hash,
        output=frozen_redacted_mapping(
            raw.get("output"),
            field_name="transport.output",
            secret_values=secret_values,
        ),
        metadata=frozen_redacted_mapping(
            raw.get("metadata", {}),
            field_name="transport.metadata",
            secret_values=secret_values,
        ),
        tokens_in=usage_integer(
            usage.get("tokens_in"),
            field_name="transport.usage.tokens_in",
        ),
        tokens_out=usage_integer(
            usage.get("tokens_out"),
            field_name="transport.usage.tokens_out",
        ),
        cost_usd=usage_number(
            usage.get("cost_usd"),
            field_name="transport.usage.cost_usd",
        ),
        latency_ms=usage_number(
            usage.get("latency_ms"),
            field_name="transport.usage.latency_ms",
        ),
    )
