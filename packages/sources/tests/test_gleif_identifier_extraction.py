"""FR-102: registration identifiers, succession and the properties the inspector shows."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from nodetrust_sources.gleif import extract_structured_gleif

RECORDS = Path(__file__).resolve().parents[1] / "fixtures/corpus/gleif/records"


def _extract(name: str) -> tuple[dict[str, Any], bytes]:
    document = (RECORDS / f"{name}.json").read_bytes()
    return cast(dict[str, Any], extract_structured_gleif(document)), document


def test_registered_as_becomes_a_registration_identifier() -> None:
    extracted, _ = _extract("trade-name")
    identifiers = cast(list[dict[str, Any]], extracted["identifiers"])
    registration = [i for i in identifiers if i["predicate"] == "REGISTERED_AS"]
    assert registration, "entity.registeredAs must become a RegistrationId"
    entry = registration[0]
    assert cast(str, entry["value"]).strip()
    assert cast(str, entry["label"]).strip()
    assert entry["registry_authority"], "the issuing register must be recorded, not just the number"


def test_the_lei_itself_is_a_searchable_identifier() -> None:
    """An analyst pasting an LEI must find the company."""

    extracted, _ = _extract("former-name")
    identifiers = cast(list[dict[str, Any]], extracted["identifiers"])
    assert any(i["scheme"] == "LEI" for i in identifiers)


def test_every_identifier_span_resolves_in_the_retained_document() -> None:
    for name in ("trade-name", "former-name", "alt-language"):
        extracted, document = _extract(name)
        for identifier in cast(list[dict[str, Any]], extracted["identifiers"]):
            span = cast(dict[str, int], identifier["span"])
            retained = document[span["start"]:span["end"]].decode("utf-8")
            assert cast(str, identifier["value"]) in retained


def test_properties_carry_what_the_inspector_displays() -> None:
    extracted, _ = _extract("former-name")
    properties = cast(dict[str, Any], extracted["properties"])
    for field in ("jurisdiction", "legal_form", "entity_category", "entity_status", "creation_date"):
        assert field in properties, f"the inspector needs {field}"
    assert properties["entity_status"] in {"ACTIVE", "INACTIVE", "NULL", None}


def test_every_property_that_is_present_carries_its_own_span() -> None:
    """FR-114. A displayed value with no evidence reference cannot be served."""

    extracted, document = _extract("former-name")
    spans = cast(dict[str, Any], extracted["property_spans"])
    properties = cast(dict[str, Any], extracted["properties"])
    for field, value in properties.items():
        if value is None:
            continue
        assert field in spans, f"{field} is displayed but has no evidence span"
        span = cast(dict[str, int], spans[field])
        assert document[span["start"]:span["end"]]


def test_an_absent_successor_produces_no_succession_fact() -> None:
    """`successorEntity: {lei: null, name: null}` is absence, not a relationship."""

    extracted, _ = _extract("trade-name")
    relationships = cast(list[dict[str, Any]], extracted["relationships"])
    assert not [r for r in relationships if r["predicate"] == "SUCCEEDED_BY"]


def test_extraction_stays_deterministic_with_the_new_fields() -> None:
    first, _ = _extract("former-name")
    second, _ = _extract("former-name")
    assert first == second
