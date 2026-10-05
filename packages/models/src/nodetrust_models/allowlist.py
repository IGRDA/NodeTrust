"""Role-local model endpoint allowlist, separate from provider transport."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from urllib.parse import urlsplit

from .assignments import ModelPolicyError
from .providers import ProviderIdentity


@dataclass(frozen=True, slots=True)
class ProviderBinding:
    """An immutable role-to-identity-to-endpoint binding."""

    role: str
    identity: ProviderIdentity
    endpoint: str


class ProviderAllowlist:
    """Expose exactly one secure configured endpoint per model role."""

    def __init__(
        self,
        *,
        identities: Mapping[str, ProviderIdentity],
        endpoints: Mapping[str, str],
    ) -> None:
        if not isinstance(identities, Mapping) or not isinstance(endpoints, Mapping):
            raise ModelPolicyError("provider allowlist values must be mappings")
        if set(identities) != set(endpoints) or not identities:
            raise ModelPolicyError("provider allowlist roles must match exactly")
        bindings: dict[str, ProviderBinding] = {}
        for role in sorted(identities):
            if not isinstance(role, str) or not role.strip():
                raise ModelPolicyError("provider allowlist role must be nonblank")
            identity = identities[role]
            if not isinstance(identity, ProviderIdentity):
                raise ModelPolicyError("provider allowlist identity must be ProviderIdentity")
            endpoint = _endpoint(endpoints[role])
            bindings[role] = ProviderBinding(
                role=role,
                identity=identity,
                endpoint=endpoint,
            )
        self._bindings = MappingProxyType(bindings)

    def binding_for(self, role: str) -> ProviderBinding:
        if not isinstance(role, str) or not role.strip():
            raise ModelPolicyError("provider allowlist role must be nonblank")
        binding = self._bindings.get(role)
        if binding is None:
            raise ModelPolicyError(f"endpoint is not allowlisted for role {role!r}")
        return binding


def _endpoint(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ModelPolicyError("endpoint must be a nonblank HTTPS URL")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise ModelPolicyError("endpoint must be an HTTPS URL without credentials or fragment")
    return value
