"""T148 red contracts for DOM-006 multilingual and conservative identity behaviour."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from importlib import import_module
from typing import Any

import pytest

_LEFT = "10000000-0000-4000-8000-000000000001"
_RIGHT = "20000000-0000-4000-8000-000000000002"
_LEFT_EVIDENCE = "30000000-0000-4000-8000-000000000003"
_RIGHT_EVIDENCE = "40000000-0000-4000-8000-000000000004"
_AT = "2026-09-09T12:00:00Z"


def _resolver() -> Any:
    api = import_module("nodetrust_resolution")
    resolver_type = getattr(api, "Resolver", None)
    assert callable(resolver_type), "DOM-006 requires public nodetrust_resolution.Resolver"
    return resolver_type()


def _entity(
    entity_ref: str,
    *,
    name: str | None,
    state: str = "resolved",
    aliases: Sequence[Mapping[str, object]] = (),
    identifiers: Sequence[Mapping[str, object]] = (),
    jurisdiction: str | None = None,
    domains: Sequence[str] = (),
) -> dict[str, object]:
    entity: dict[str, object] = {
        "entity_ref": entity_ref,
        "entity_kind": "organization",
        "identity_state": state,
        "display_name": name,
        "identifiers": list(identifiers),
        "jurisdiction": jurisdiction,
        "domains": list(domains),
        "organization_ref": None,
        "role": None,
        "valid_from": None,
        "valid_to": None,
        "naming_evidence_ids": [_LEFT_EVIDENCE],
    }
    if aliases:
        entity["aliases"] = list(aliases)
    return entity


def _decision(left: Mapping[str, object], right: Mapping[str, object]) -> Mapping[str, object]:
    value = _resolver().resolve(
        left,
        right,
        evidence_ids=(_LEFT_EVIDENCE, _RIGHT_EVIDENCE),
        decided_at=_AT,
        decider_version="m4-identity-contract-v1",
    )
    if isinstance(value, Mapping):
        return value
    dump = getattr(value, "model_dump", None)
    assert callable(dump), "Resolver must return the public ResolutionDecision boundary"
    rendered = dump(mode="json")
    assert isinstance(rendered, Mapping)
    return rendered


def _identifier(value: str, jurisdiction: str, evidence_id: str) -> dict[str, object]:
    return {
        "namespace": "company_registry",
        "value": value,
        "jurisdiction": jurisdiction,
        "evidence_id": evidence_id,
    }


def test_evidenced_multilingual_aliases_merge_using_a_deterministic_icu_key() -> None:
    left = _entity(
        _LEFT,
        name="АО Алмалыкский Горно-Металлургический Комбинат",
        aliases=(
            {"text": "АО Алмалыкский Горно-Металлургический Комбинат", "script": "Cyrl", "language": "ru", "evidence_id": _LEFT_EVIDENCE},
        ),
    )
    right = _entity(
        _RIGHT,
        name="AO Almalykskiy Gorno-Metallurgicheskiy Kombinat",
        aliases=(
            {"text": "AO Almalykskiy Gorno-Metallurgicheskiy Kombinat", "script": "Latn", "language": "ru-Latn", "evidence_id": _RIGHT_EVIDENCE},
        ),
    )

    decision = _decision(left, right)

    assert decision["outcome"] == "merge"
    assert decision["method"] == "contextual"
    assert decision["reversible_snapshot"] is not None


def test_icu_transliteration_key_is_public_and_repeatable() -> None:
    resolver = _resolver()
    assert hasattr(resolver, "transliteration_key"), (
        "M4 must expose the versioned ICU transliteration key through Resolver"
    )
    key = resolver.transliteration_key(
        text="АО Алмалыкский Горно-Металлургический Комбинат", language="ru", script="Cyrl"
    )
    assert key == resolver.transliteration_key(
        text="АО Алмалыкский Горно-Металлургический Комбинат", language="ru", script="Cyrl"
    )
    assert key == "AO Almalykskiy Gorno-Metallurgicheskiy Kombinat"


@pytest.mark.parametrize(
    "left,right",
    (
        (
            _entity(_LEFT, name="Acme Ltd", identifiers=(_identifier("123", "GB", _LEFT_EVIDENCE),), jurisdiction="GB"),
            _entity(_RIGHT, name="Acme Ltd", identifiers=(_identifier("123", "US", _RIGHT_EVIDENCE),), jurisdiction="US"),
        ),
        (
            _entity(_LEFT, name="Acme Ltd", domains=("acme.example",)),
            _entity(_RIGHT, name="Acme Ltd", domains=("acme.example",)),
        ),
    ),
)
def test_name_or_domain_collisions_never_merge(left: Mapping[str, object], right: Mapping[str, object]) -> None:
    assert _decision(left, right)["outcome"] in {"distinct", "abstain"}


def test_placeholder_promotion_is_an_evidenced_reversible_merge() -> None:
    shared = _identifier("529900T8BM49AURSDO55", "GB", _LEFT_EVIDENCE)
    placeholder = _entity(_LEFT, name=None, state="placeholder", identifiers=(shared,))
    resolved = _entity(_RIGHT, name="Acme Holdings Ltd", identifiers=(shared,))

    decision = _decision(placeholder, resolved)

    assert decision["outcome"] == "merge"
    assert decision["promotes_placeholder"] is True
    snapshot = decision["reversible_snapshot"]
    assert isinstance(snapshot, Mapping) and {"left", "right"}.issubset(snapshot)


def test_ambiguous_identity_is_recorded_as_an_abstention_not_a_false_merge() -> None:
    decision = _decision(_entity(_LEFT, name="Northstar Trading"), _entity(_RIGHT, name="Northstar Trading"))

    assert decision["outcome"] == "abstain"
    assert isinstance(decision["abstain_reason"], str) and decision["abstain_reason"].strip()
