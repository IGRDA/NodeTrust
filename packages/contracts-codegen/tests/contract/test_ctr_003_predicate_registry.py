"""CTR-003: the predicate registry carries its own display vocabulary (ADR-0064)."""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast


class _ValidationError(Protocol):
    @property
    def message(self) -> str: ...


class _Validator(Protocol):
    def iter_errors(self, instance: object) -> list[_ValidationError]: ...


ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = ROOT / "contracts/schema/predicate.schema.json"

BANNED = ("CONNECTED_WITH", "LINKED_TO", "ASSOCIATED_WITH", "PARTNERED_WITH", "RELATED_TO")


def _schema() -> dict[str, Any]:
    parsed = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    return cast(dict[str, Any], parsed)


def _errors(value: object) -> list[_ValidationError]:
    jsonschema = import_module("jsonschema")
    validator_class = getattr(jsonschema, "Draft202012Validator")
    validator = validator_class(_schema(), format_checker=getattr(jsonschema, "FormatChecker")())
    return list(cast(_Validator, validator).iter_errors(value))


def _predicate(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "predicate_id": "DIRECT_PARENT_OF",
        "category": "Parents",
        "display_label": "Direct parent of",
        "direction_verb": "is the direct parent of",
        "subject_types": ["Company"],
        "object_types": ["Company"],
        "symmetric": False,
        "required_qualifiers": ["percentage_unknown_reason"],
        "authority_ranking": ["registry", "filing"],
        "creation_bar": "single_authoritative",
        "retirement_bar": "positive_evidence_only",
        "propagates_exposure": "by_percentage",
        "taxonomy_version": "2026.09.1",
    }
    value.update(overrides)
    return value


def test_ctr_003_valid_predicate_round_trips_through_generated_model() -> None:
    value = _predicate()
    assert not _errors(value)

    generated = import_module("nodetrust_contracts")
    model = getattr(generated, "PredicateDefinition")
    round_tripped = model.model_validate(value).model_dump(mode="json", exclude_none=True)
    assert not _errors(round_tripped)
    assert round_tripped["display_label"] == "Direct parent of"
    assert round_tripped["direction_verb"] == "is the direct parent of"


def test_ctr_003_requires_a_nonblank_display_label_and_direction_verb() -> None:
    missing_label = _predicate()
    missing_label.pop("display_label")
    assert _errors(missing_label)

    missing_verb = _predicate()
    missing_verb.pop("direction_verb")
    assert _errors(missing_verb)

    assert _errors(_predicate(display_label=""))
    assert _errors(_predicate(display_label="   "))
    assert _errors(_predicate(direction_verb=""))


def test_ctr_003_rejects_the_banned_vague_predicates() -> None:
    """INV-011. The ban is enforced by the schema, not described in a comment."""

    for banned in BANNED:
        assert _errors(_predicate(predicate_id=banned)), f"{banned} must be rejected"


def test_ctr_003_rejects_an_unregistered_category() -> None:
    assert _errors(_predicate(category="Miscellaneous"))
    assert _errors(_predicate(category="parents"))
