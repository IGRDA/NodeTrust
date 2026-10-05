"""Immutable model-provider identities owned by the policy layer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from .assignments import ModelPolicyError

_FORBIDDEN_VERSIONS: Final = frozenset({"latest", "default", "auto", "current"})


@dataclass(frozen=True, slots=True)
class ProviderIdentity:
    """The exact provider/model/version identity selected by configuration."""

    provider: str
    model: str
    version: str

    def __post_init__(self) -> None:
        for field_name in ("provider", "model", "version"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ModelPolicyError(f"provider identity {field_name} must be nonblank")
        if self.version.casefold() in _FORBIDDEN_VERSIONS:
            raise ModelPolicyError("provider identity version must be immutable and explicit")
