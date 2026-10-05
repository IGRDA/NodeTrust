"""Executable DOM-001 contract for the minimal M1 party-profile domain."""

from __future__ import annotations

from datetime import UTC, datetime
from importlib import import_module
from types import ModuleType
from typing import Protocol, Sequence, cast

import pytest


class _EnumFactory(Protocol):
    def __call__(self, value: str) -> object: ...


class _UnknownValue(Protocol):
    value: None
    reason: str


class _UnknownValueFactory(Protocol):
    def __call__(self, *, reason: str) -> _UnknownValue: ...


class _Party(Protocol):
    internal_id: str
    type: object
    identity_state: object
    name: str | _UnknownValue


class _PartyFactory(Protocol):
    def __call__(
        self,
        *,
        internal_id: str,
        type: object,
        identity_state: object,
        name: str | _UnknownValue,
        created_from: object,
        evidence_ids: tuple[str, ...],
    ) -> _Party: ...


class _RelationshipEndpoint(Protocol):
    internal_id: str
    type: object


class _RelationshipEndpointFactory(Protocol):
    def __call__(self, *, internal_id: str, type: object) -> _RelationshipEndpoint: ...


class _Relationship(Protocol):
    source: _RelationshipEndpoint
    target: _RelationshipEndpoint


class _RelationshipFactory(Protocol):
    def __call__(
        self,
        *,
        source: _RelationshipEndpoint,
        target: _RelationshipEndpoint,
    ) -> _Relationship: ...


class _Profile(Protocol):
    subject_id: str
    parties: Sequence[_Party]
    relationships: Sequence[_Relationship]


class _ProfileAssembler(Protocol):
    def __call__(
        self,
        *,
        subject_id: str,
        parties: tuple[_Party, ...],
        relationships: tuple[_Relationship, ...],
    ) -> _Profile: ...


class _DomainApi(Protocol):
    EntityType: _EnumFactory
    IdentityState: _EnumFactory
    UnknownValue: _UnknownValueFactory
    Party: _PartyFactory
    RelationshipEndpoint: _RelationshipEndpointFactory
    Relationship: _RelationshipFactory
    assemble_profile: _ProfileAssembler


_MODULE_NAME = "nodetrust_domain"
_COMPANY_ID = "11111111-1111-4111-8111-111111111111"
_PERSON_ID = "22222222-2222-4222-8222-222222222222"
_PLACEHOLDER_ID = "33333333-3333-4333-8333-333333333333"
_COMPANY_EVIDENCE_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
_PERSON_EVIDENCE_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
_OWNERSHIP_EVIDENCE_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
_COMPANY_CREATED_AT = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
_PERSON_CREATED_AT = datetime(2026, 1, 15, 12, 1, tzinfo=UTC)
_PLACEHOLDER_CREATED_AT = datetime(2026, 1, 15, 12, 2, tzinfo=UTC)
_REQUIRED_EXPORTS = (
    "EntityType",
    "IdentityState",
    "UnknownValue",
    "Party",
    "RelationshipEndpoint",
    "Relationship",
    "assemble_profile",
)


def _load_domain() -> ModuleType | None:
    try:
        return import_module(_MODULE_NAME)
    except ModuleNotFoundError as error:
        if error.name == _MODULE_NAME:
            return None
        raise


_DOMAIN_MODULE = _load_domain()
_MISSING_EXPORTS = (
    _REQUIRED_EXPORTS
    if _DOMAIN_MODULE is None
    else tuple(name for name in _REQUIRED_EXPORTS if not hasattr(_DOMAIN_MODULE, name))
)
requires_profile_domain = pytest.mark.skipif(
    bool(_MISSING_EXPORTS),
    reason="dependent DOM-001 behavior requires the public profile-domain API",
)


def _api() -> _DomainApi:
    assert _DOMAIN_MODULE is not None
    return cast(_DomainApi, _DOMAIN_MODULE)


def test_dom_001_profile_domain_is_exported_from_package_root() -> None:
    assert _DOMAIN_MODULE is not None, f"missing public package {_MODULE_NAME!r}"
    assert not _MISSING_EXPORTS, f"missing public exports: {_MISSING_EXPORTS!r}"


@requires_profile_domain
def test_company_and_person_parties_preserve_stable_identity() -> None:
    api = _api()
    company_type = api.EntityType("Company")
    person_type = api.EntityType("Person")
    resolved = api.IdentityState("resolved")
    candidate = api.IdentityState("candidate")

    company = api.Party(
        internal_id=_COMPANY_ID,
        type=company_type,
        identity_state=resolved,
        name="Acme Example Limited",
        created_from=_COMPANY_CREATED_AT,
        evidence_ids=(_COMPANY_EVIDENCE_ID,),
    )
    person = api.Party(
        internal_id=_PERSON_ID,
        type=person_type,
        identity_state=candidate,
        name="Alex Example",
        created_from=_PERSON_CREATED_AT,
        evidence_ids=(_PERSON_EVIDENCE_ID,),
    )

    assert company.internal_id == _COMPANY_ID
    assert company.type == company_type
    assert company.identity_state == resolved
    assert person.internal_id == _PERSON_ID
    assert person.type == person_type
    assert person.identity_state == candidate


@requires_profile_domain
def test_unknown_value_is_null_with_an_explicit_reason() -> None:
    api = _api()

    unknown_name = api.UnknownValue(reason="the evidence does not name this party")

    assert unknown_name.value is None
    assert unknown_name.reason == "the evidence does not name this party"


@pytest.mark.parametrize("reason", ("", " \t "))
@requires_profile_domain
def test_unknown_value_rejects_a_missing_reason(reason: str) -> None:
    api = _api()

    with pytest.raises(ValueError):
        api.UnknownValue(reason=reason)


@requires_profile_domain
def test_placeholder_participates_in_a_typed_profile_relationship() -> None:
    api = _api()
    company_type = api.EntityType("Company")
    person_type = api.EntityType("Person")
    resolved = api.IdentityState("resolved")
    placeholder_state = api.IdentityState("placeholder")
    unknown_name = api.UnknownValue(reason="beneficial owner is unnamed")

    company = api.Party(
        internal_id=_COMPANY_ID,
        type=company_type,
        identity_state=resolved,
        name="Acme Example Limited",
        created_from=_COMPANY_CREATED_AT,
        evidence_ids=(_COMPANY_EVIDENCE_ID,),
    )
    placeholder = api.Party(
        internal_id=_PLACEHOLDER_ID,
        type=person_type,
        identity_state=placeholder_state,
        name=unknown_name,
        created_from=_PLACEHOLDER_CREATED_AT,
        evidence_ids=(_OWNERSHIP_EVIDENCE_ID,),
    )
    relationship = api.Relationship(
        source=api.RelationshipEndpoint(
            internal_id=placeholder.internal_id,
            type=placeholder.type,
        ),
        target=api.RelationshipEndpoint(
            internal_id=company.internal_id,
            type=company.type,
        ),
    )

    profile = api.assemble_profile(
        subject_id=company.internal_id,
        parties=(company, placeholder),
        relationships=(relationship,),
    )

    assert profile.subject_id == company.internal_id
    assert {party.internal_id for party in profile.parties} == {
        company.internal_id,
        placeholder.internal_id,
    }
    assembled_relationship = profile.relationships[0]
    assert assembled_relationship.source.internal_id == placeholder.internal_id
    assert assembled_relationship.source.type == person_type
    assert assembled_relationship.target.internal_id == company.internal_id
    assert assembled_relationship.target.type == company_type
    assembled_placeholder = next(
        party for party in profile.parties if party.internal_id == placeholder.internal_id
    )
    assert assembled_placeholder.identity_state == placeholder_state
    assert assembled_placeholder.name == unknown_name


@requires_profile_domain
def test_placeholder_cannot_claim_a_known_name() -> None:
    api = _api()

    with pytest.raises(ValueError):
        api.Party(
            internal_id=_PLACEHOLDER_ID,
            type=api.EntityType("Person"),
            identity_state=api.IdentityState("placeholder"),
            name="invented identity",
            created_from=_PLACEHOLDER_CREATED_AT,
            evidence_ids=(_OWNERSHIP_EVIDENCE_ID,),
        )


@requires_profile_domain
def test_value_objects_and_profile_snapshot_are_immutable() -> None:
    api = _api()
    company_type = api.EntityType("Company")
    person_type = api.EntityType("Person")
    unknown_name = api.UnknownValue(reason="beneficial owner is unnamed")
    company = api.Party(
        internal_id=_COMPANY_ID,
        type=company_type,
        identity_state=api.IdentityState("resolved"),
        name="Acme Example Limited",
        created_from=_COMPANY_CREATED_AT,
        evidence_ids=(_COMPANY_EVIDENCE_ID,),
    )
    placeholder = api.Party(
        internal_id=_PLACEHOLDER_ID,
        type=person_type,
        identity_state=api.IdentityState("placeholder"),
        name=unknown_name,
        created_from=_PLACEHOLDER_CREATED_AT,
        evidence_ids=(_OWNERSHIP_EVIDENCE_ID,),
    )
    source = api.RelationshipEndpoint(
        internal_id=placeholder.internal_id,
        type=placeholder.type,
    )
    target = api.RelationshipEndpoint(
        internal_id=company.internal_id,
        type=company.type,
    )
    relationship = api.Relationship(source=source, target=target)
    profile = api.assemble_profile(
        subject_id=company.internal_id,
        parties=(company, placeholder),
        relationships=(relationship,),
    )

    mutations = (
        (unknown_name, "reason", "rewritten"),
        (company, "internal_id", _PERSON_ID),
        (source, "type", company_type),
        (relationship, "target", source),
        (profile, "subject_id", _PLACEHOLDER_ID),
    )
    for value, attribute, replacement in mutations:
        with pytest.raises((AttributeError, TypeError)):
            setattr(value, attribute, replacement)
