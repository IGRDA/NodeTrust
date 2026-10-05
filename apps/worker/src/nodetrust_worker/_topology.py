"""Immutable descriptions of the M1 process topology.

This module contains data only.  The role-specific modules own validation of the
capabilities injected into each operating-system process.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping


class CapabilityViolation(ValueError):
    """Raised when a process receives a capability outside its closed contract."""


@dataclass(frozen=True, slots=True)
class ProcessBoundary:
    """One process and the exact capabilities injected into it."""

    name: str
    ports: Mapping[str, object]

    @classmethod
    def create(cls, name: str, ports: Mapping[str, object]) -> ProcessBoundary:
        return cls(name=name, ports=MappingProxyType(dict(ports)))


@dataclass(frozen=True, slots=True)
class ArtifactRoute:
    """A typed, durable handoff between isolated processes or roles."""

    artifact_type: str
    publisher: str
    consumer: str


@dataclass(frozen=True, slots=True)
class M1ProcessTopology:
    """The complete, immutable M1 process/capability graph."""

    processes: Mapping[str, ProcessBoundary]
    artifact_routes: tuple[ArtifactRoute, ...]

    @classmethod
    def create(
        cls,
        processes: Mapping[str, ProcessBoundary],
        artifact_routes: tuple[ArtifactRoute, ...],
    ) -> M1ProcessTopology:
        return cls(processes=MappingProxyType(dict(processes)), artifact_routes=artifact_routes)


def require_exact_ports(
    process_name: str,
    ports: Mapping[str, object],
    expected: frozenset[str],
) -> None:
    """Fail closed when a capability is missing or unexpectedly present."""

    actual = frozenset(ports)
    if actual != expected:
        missing = sorted(expected - actual)
        forbidden = sorted(actual - expected)
        details: list[str] = []
        if missing:
            details.append(f"missing={missing!r}")
        if forbidden:
            details.append(f"forbidden={forbidden!r}")
        raise CapabilityViolation(f"{process_name} capability set is closed: {', '.join(details)}")


def require_true(port: object, attribute: str, *, process_name: str) -> None:
    if getattr(port, attribute, None) is not True:
        raise CapabilityViolation(f"{process_name}.{attribute} must be true")


def require_false(port: object, attribute: str, *, process_name: str) -> None:
    if getattr(port, attribute, None) is not False:
        raise CapabilityViolation(f"{process_name}.{attribute} must be false")
