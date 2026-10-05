"""Immutable entity value objects for the M1 domain."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from uuid import UUID


class EntityType(str, Enum):
    """Node types whose identity shape is part of the M1 ontology."""

    COMPANY = "Company"
    COMPANY_GROUP = "CompanyGroup"
    PERSON = "Person"
    ADDRESS = "Address"
    BANK_ACCOUNT = "BankAccount"
    PHONE_NUMBER = "PhoneNumber"
    REGISTRATION_ID = "RegistrationId"
    RISK_TOPIC = "RiskTopic"
    JURISDICTION = "Jurisdiction"


class IdentityState(str, Enum):
    """Explicit resolution state for a party identity."""

    RESOLVED = "resolved"
    CANDIDATE = "candidate"
    PLACEHOLDER = "placeholder"


def _nonblank(value: str, *, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a string")
    if not value.strip():
        raise ValueError(f"{field_name} must not be blank")
    return value


def _canonical_uuid(value: str, *, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a UUID string")
    try:
        parsed = UUID(value)
    except ValueError as error:
        raise ValueError(f"{field_name} must be a UUID") from error
    canonical = str(parsed)
    if canonical != value.lower():
        raise ValueError(f"{field_name} must use canonical UUID syntax")
    return canonical


@dataclass(frozen=True, slots=True)
class UnknownValue:
    """An explicitly unknown value together with the reason it is unknown."""

    reason: str
    value: None = field(default=None, init=False)

    def __post_init__(self) -> None:
        _nonblank(self.reason, field_name="reason")


@dataclass(frozen=True, slots=True)
class Party:
    """A Company or Person identity represented without inferred facts."""

    internal_id: str
    type: EntityType
    identity_state: IdentityState
    name: str | UnknownValue
    created_from: datetime
    evidence_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "internal_id",
            _canonical_uuid(self.internal_id, field_name="internal_id"),
        )
        if not isinstance(self.type, EntityType):
            raise TypeError("type must be an EntityType")
        if self.type not in (EntityType.COMPANY, EntityType.PERSON):
            raise ValueError("Party type must be Company or Person")
        if not isinstance(self.identity_state, IdentityState):
            raise TypeError("identity_state must be an IdentityState")

        if self.identity_state is IdentityState.PLACEHOLDER:
            if not isinstance(self.name, UnknownValue):
                raise ValueError("a placeholder cannot claim a known name")
        elif isinstance(self.name, UnknownValue):
            raise ValueError("candidate and resolved parties require a known name")
        else:
            _nonblank(self.name, field_name="name")

        if not isinstance(self.created_from, datetime):
            raise TypeError("created_from must be a datetime")
        if self.created_from.tzinfo is None or self.created_from.utcoffset() is None:
            raise ValueError("created_from must be timezone-aware")

        evidence_ids = tuple(
            _canonical_uuid(evidence_id, field_name="evidence_ids item")
            for evidence_id in self.evidence_ids
        )
        if not evidence_ids:
            raise ValueError("evidence_ids must contain provenance")
        if len(set(evidence_ids)) != len(evidence_ids):
            raise ValueError("evidence_ids must be unique")
        object.__setattr__(self, "evidence_ids", evidence_ids)


@dataclass(frozen=True, slots=True)
class RelationshipEndpoint:
    """An identity plus its expected entity type at a relationship endpoint."""

    internal_id: str
    type: EntityType

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "internal_id",
            _canonical_uuid(self.internal_id, field_name="internal_id"),
        )
        if not isinstance(self.type, EntityType):
            raise TypeError("type must be an EntityType")


@dataclass(frozen=True, slots=True)
class Relationship:
    """A pair of typed endpoints; relationship meaning remains evidence-owned."""

    source: RelationshipEndpoint
    target: RelationshipEndpoint

    def __post_init__(self) -> None:
        if not isinstance(self.source, RelationshipEndpoint):
            raise TypeError("source must be a RelationshipEndpoint")
        if not isinstance(self.target, RelationshipEndpoint):
            raise TypeError("target must be a RelationshipEndpoint")
