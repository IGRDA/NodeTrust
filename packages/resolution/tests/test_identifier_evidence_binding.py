"""T243: bind every decisive identifier observation to its exact evidence."""

from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from typing import Protocol, cast

import pytest

LEFT_REF = "10000000-0000-4000-8000-000000000001"
RIGHT_REF = "20000000-0000-4000-8000-000000000002"
LEFT_IDENTIFIER_EVIDENCE = "40000000-0000-4000-8000-000000000004"
RIGHT_IDENTIFIER_EVIDENCE = "50000000-0000-4000-8000-000000000005"
UNRELATED_EVIDENCE = "60000000-0000-4000-8000-000000000006"
DECIDED_AT = "2026-09-08T12:00:00Z"
DECIDER_VERSION = "m1-resolution-policy-v1"

IDENTIFIER_FIELDS = frozenset({"namespace", "value", "jurisdiction", "evidence_id"})


class _Resolver(Protocol):
    def resolve(
        self,
        left: Mapping[str, object],
        right: Mapping[str, object],
        *,
        evidence_ids: Sequence[str],
        decided_at: str,
        decider_version: str,
    ) -> object: ...


class _ResolverType(Protocol):
    def __call__(self) -> _Resolver: ...


def _resolver() -> _Resolver:
    module = importlib.import_module("nodetrust_resolution")
    resolver_type = getattr(module, "Resolver", None)
    assert callable(resolver_type), "T243 requires the public Resolver"
    return cast(_ResolverType, resolver_type)()


def _identifier(
    namespace: str,
    value: str,
    jurisdiction: str,
    evidence_id: str,
) -> dict[str, str]:
    return {
        "namespace": namespace,
        "value": value,
        "jurisdiction": jurisdiction,
        "evidence_id": evidence_id,
    }


def _entity(
    entity_ref: str,
    *,
    name: str,
    identifier: Mapping[str, str],
) -> dict[str, object]:
    return {
        "entity_ref": entity_ref,
        "entity_kind": "organization",
        "identity_state": "resolved",
        "display_name": name,
        "identifiers": [dict(identifier)],
        "domains": [],
        "jurisdiction": None,
        "organization_ref": None,
        "role": None,
        "valid_from": None,
        "valid_to": None,
        "naming_evidence_ids": [],
    }


def _resolve(
    left_identifier: Mapping[str, str],
    right_identifier: Mapping[str, str],
    evidence_ids: Sequence[str],
) -> dict[str, object]:
    result = _resolver().resolve(
        _entity(LEFT_REF, name="Acme Holdings", identifier=left_identifier),
        _entity(RIGHT_REF, name="ACME Holdings Ltd", identifier=right_identifier),
        evidence_ids=evidence_ids,
        decided_at=DECIDED_AT,
        decider_version=DECIDER_VERSION,
    )
    assert isinstance(result, Mapping)
    return {str(key): value for key, value in result.items()}


def _decision_evidence(decision: Mapping[str, object]) -> tuple[str, ...]:
    evidence_ids = decision.get("evidence_ids")
    assert isinstance(evidence_ids, (list, tuple))
    assert all(isinstance(evidence_id, str) for evidence_id in evidence_ids)
    return tuple(cast(Sequence[str], evidence_ids))


def _shared_identifiers() -> tuple[dict[str, str], dict[str, str]]:
    return (
        _identifier("lei", "529900T8BM49AURSDO55", "GB", LEFT_IDENTIFIER_EVIDENCE),
        _identifier("lei", "529900T8BM49AURSDO55", "GB", RIGHT_IDENTIFIER_EVIDENCE),
    )


def _conflicting_identifiers() -> tuple[dict[str, str], dict[str, str]]:
    return (
        _identifier("company_registry", "101", "GB", LEFT_IDENTIFIER_EVIDENCE),
        _identifier("company_registry", "202", "GB", RIGHT_IDENTIFIER_EVIDENCE),
    )


@pytest.mark.parametrize("missing_field", sorted(IDENTIFIER_FIELDS))
def test_identifier_observation_requires_every_closed_field(missing_field: str) -> None:
    identifier = _identifier("lei", "529900T8BM49AURSDO55", "GB", LEFT_IDENTIFIER_EVIDENCE)
    del identifier[missing_field]

    with pytest.raises(ValueError, match="identifier|evidence"):
        _resolve(identifier, identifier, (LEFT_IDENTIFIER_EVIDENCE,))


def test_identifier_observation_rejects_unknown_fields() -> None:
    identifier = _identifier("lei", "529900T8BM49AURSDO55", "GB", LEFT_IDENTIFIER_EVIDENCE)
    invalid = dict(identifier)
    invalid["source_hint"] = "registry"

    with pytest.raises(ValueError, match="identifier|closed|unknown"):
        _resolve(invalid, invalid, (LEFT_IDENTIFIER_EVIDENCE,))


def test_shared_identifier_requires_exact_observation_evidence() -> None:
    left, right = _shared_identifiers()
    expected_evidence = tuple(sorted((LEFT_IDENTIFIER_EVIDENCE, RIGHT_IDENTIFIER_EVIDENCE)))

    decision = _resolve(left, right, tuple(reversed(expected_evidence)))

    assert decision["outcome"] == "merge"
    assert _decision_evidence(decision) == expected_evidence


@pytest.mark.parametrize(
    "evidence_ids",
    [
        (LEFT_IDENTIFIER_EVIDENCE,),
        (LEFT_IDENTIFIER_EVIDENCE, RIGHT_IDENTIFIER_EVIDENCE, UNRELATED_EVIDENCE),
        (UNRELATED_EVIDENCE,),
    ],
    ids=("missing", "unrelated-extra", "unrelated-only"),
)
def test_shared_identifier_with_nonexact_evidence_abstains(
    evidence_ids: Sequence[str],
) -> None:
    left, right = _shared_identifiers()

    decision = _resolve(left, right, evidence_ids)

    assert decision["outcome"] == "abstain"


def test_conflicting_identifiers_require_exact_observation_evidence() -> None:
    left, right = _conflicting_identifiers()
    expected_evidence = tuple(sorted((LEFT_IDENTIFIER_EVIDENCE, RIGHT_IDENTIFIER_EVIDENCE)))

    decision = _resolve(left, right, expected_evidence)

    assert decision["outcome"] == "distinct"
    assert _decision_evidence(decision) == expected_evidence


@pytest.mark.parametrize(
    "evidence_ids",
    [
        (RIGHT_IDENTIFIER_EVIDENCE,),
        (LEFT_IDENTIFIER_EVIDENCE, RIGHT_IDENTIFIER_EVIDENCE, UNRELATED_EVIDENCE),
        (UNRELATED_EVIDENCE,),
    ],
    ids=("missing", "unrelated-extra", "unrelated-only"),
)
def test_conflicting_identifiers_with_nonexact_evidence_abstain(
    evidence_ids: Sequence[str],
) -> None:
    left, right = _conflicting_identifiers()

    decision = _resolve(left, right, evidence_ids)

    assert decision["outcome"] == "abstain"


def test_identifier_evidence_resolution_is_deterministic() -> None:
    left, right = _shared_identifiers()

    first = _resolve(
        left,
        right,
        (RIGHT_IDENTIFIER_EVIDENCE, LEFT_IDENTIFIER_EVIDENCE),
    )
    repeated = _resolve(
        left,
        right,
        (LEFT_IDENTIFIER_EVIDENCE, RIGHT_IDENTIFIER_EVIDENCE),
    )

    assert repeated == first
