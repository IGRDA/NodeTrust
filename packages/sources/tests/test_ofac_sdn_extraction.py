"""FR-106: OFAC's own published data becomes a sanctioned subgraph, with nothing invented."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from nodetrust_sources.ofac import extract_sdn, is_valid_lei

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/corpus/ofac/sdn-advanced-excerpt.xml"


@pytest.fixture(scope="module")
def extracted() -> dict[str, Any]:
    return cast(dict[str, Any], extract_sdn(FIXTURE.read_bytes()))


def test_parties_are_typed_as_companies_or_people(extracted: dict[str, Any]) -> None:
    parties = cast(list[dict[str, Any]], extracted["parties"])
    assert parties
    kinds = {party["entity_type"] for party in parties}
    assert kinds <= {"Company", "Person"}
    assert "Person" in kinds and "Company" in kinds


def test_every_party_carries_a_primary_name(extracted: dict[str, Any]) -> None:
    for party in cast(list[dict[str, Any]], extracted["parties"]):
        aliases = cast(list[dict[str, Any]], party["aliases"])
        primary = [alias for alias in aliases if alias["alias_type"] == "legal_name"]
        assert primary, f"profile {party['profile_id']} has no primary name"
        assert cast(str, primary[0]["text"]).strip()


def test_alias_types_follow_ofacs_own_vocabulary(extracted: dict[str, Any]) -> None:
    types = {
        alias["alias_type"]
        for party in cast(list[dict[str, Any]], extracted["parties"])
        for alias in cast(list[dict[str, Any]], party["aliases"])
    }
    assert types <= {"legal_name", "trade_name", "former_name"}


def test_designations_carry_their_authority_and_programme(extracted: dict[str, Any]) -> None:
    designations = cast(list[dict[str, Any]], extracted["designations"])
    assert designations
    for designation in designations:
        assert designation["authority"] == "OFAC"
        assert designation["list_name"]
        assert designation["predicate"] == "DESIGNATED_BY"


def test_published_relationships_become_facts_with_registered_predicates(
    extracted: dict[str, Any],
) -> None:
    relationships = cast(list[dict[str, Any]], extracted["relationships"])
    assert relationships
    allowed = {
        "OWNED_OR_CONTROLLED_BY", "OWNS_CONTROLS_OR_OPERATES", "ACTING_FOR",
        "PROVIDING_SUPPORT_TO", "LEADER_OR_OFFICIAL_OF", "PRINCIPAL_EXECUTIVE_OFFICER_OF",
        "FAMILY_MEMBER_OF", "SIGNIFICANT_ROLE_IN", "PROPERTY_IN_THE_INTEREST_OF",
    }
    assert {r["predicate"] for r in relationships} <= allowed


def test_the_vague_associate_of_relation_is_never_committed() -> None:
    """INV-011. OFAC publishes 'Associate Of'; DOM-002 rules it produces a ReviewCase, not an edge."""

    document = FIXTURE.read_bytes()
    # The fixture must contain a real `Associate Of` *relation*, not merely the label in the
    # code table, or this test proves nothing. It passed vacuously until one was added.
    assert b'RelationTypeID="1555"' in document
    result = cast(dict[str, Any], extract_sdn(document))
    for relationship in cast(list[dict[str, Any]], result["relationships"]):
        assert relationship["relation_label"] != "Associate Of"
        assert relationship["relation_type_id"] != "1555"
    excluded = cast(list[dict[str, Any]], result["excluded_relationships"])
    associate = [item for item in excluded if item["relation_type_id"] == "1555"]
    assert associate, "the excluded Associate Of relation must be reported, not silently dropped"
    assert "INV-011" in cast(str, associate[0]["reason"])


def test_a_checksum_valid_lei_is_extracted_as_a_joinable_identifier(
    extracted: dict[str, Any],
) -> None:
    """The finding from T010: ~180 SDN entries carry a real LEI. This is what makes joins safe."""

    leis = [
        identifier
        for party in cast(list[dict[str, Any]], extracted["parties"])
        for identifier in cast(list[dict[str, Any]], party["identifiers"])
        if identifier["scheme"] == "LEI"
    ]
    assert leis, "the fixture was selected to contain checksum-valid LEIs"
    for identifier in leis:
        assert is_valid_lei(cast(str, identifier["value"]))


def test_an_lei_shaped_value_that_fails_its_check_digits_is_not_an_lei() -> None:
    """Indian CIN numbers match the character class. The checksum is the test, not the shape."""

    assert is_valid_lei("2138004OMEVX71IU7E09")
    assert not is_valid_lei("U16003DL200PLC140650")
    assert not is_valid_lei("836800L3VBP3FOFDTP68")
    assert not is_valid_lei("TOO SHORT")
    assert not is_valid_lei("")


def test_every_extracted_value_carries_a_span_resolving_in_the_retained_document(
    extracted: dict[str, Any],
) -> None:
    document = FIXTURE.read_bytes()
    for party in cast(list[dict[str, Any]], extracted["parties"]):
        for alias in cast(list[dict[str, Any]], party["aliases"]):
            span = cast(dict[str, int], alias["span"])
            assert document[span["start"]:span["end"]].decode("utf-8") == alias["text"]


def test_extraction_is_deterministic() -> None:
    document = FIXTURE.read_bytes()
    assert extract_sdn(document) == extract_sdn(document)
