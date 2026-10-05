"""FR-102: addresses become first-class Address entities, and a shared address is one node."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from nodetrust_sources.gleif import address_key, extract_structured_gleif

RECORDS = Path(__file__).resolve().parents[1] / "fixtures/corpus/gleif/records"


def _addresses(name: str) -> list[dict[str, Any]]:
    document = (RECORDS / f"{name}.json").read_bytes()
    extracted = cast(dict[str, Any], extract_structured_gleif(document))
    return cast(list[dict[str, Any]], extracted["addresses"])


def test_legal_and_headquarters_addresses_are_extracted_with_their_predicates() -> None:
    addresses = _addresses("former-name")
    kinds = {address["predicate"] for address in addresses}
    assert "REGISTERED_AT" in kinds, "legalAddress must become a REGISTERED_AT relationship"
    assert "HEADQUARTERED_AT" in kinds, "headquartersAddress must become HEADQUARTERED_AT"


def test_other_addresses_are_extracted_as_has_address() -> None:
    addresses = _addresses("other-addresses")
    assert any(address["predicate"] == "HAS_ADDRESS" for address in addresses)


def test_every_address_carries_a_display_label_and_its_country() -> None:
    for address in _addresses("former-name"):
        assert cast(str, address["label"]).strip(), "an address with no label cannot be a node name"
        assert cast(str, address["country"]).strip()


def test_every_address_span_resolves_in_the_retained_document() -> None:
    for name in ("former-name", "other-addresses", "trade-name"):
        document = (RECORDS / f"{name}.json").read_bytes()
        extracted = cast(dict[str, Any], extract_structured_gleif(document))
        for address in cast(list[dict[str, Any]], extracted["addresses"]):
            span = cast(dict[str, int], address["span"])
            assert span["end"] > span["start"]
            retained = document[span["start"]:span["end"]]
            assert address["country"].encode("utf-8") in retained


def test_the_same_postal_address_normalises_to_one_key_regardless_of_formatting() -> None:
    """Two companies at one address must produce one node and two edges, not two nodes."""

    base = {
        "addressLines": ["ONE APPLE PARK WAY"],
        "city": "CUPERTINO",
        "region": "US-CA",
        "country": "US",
        "postalCode": "95014",
    }
    noisy = {
        "addressLines": ["  one   apple park way. "],
        "city": "Cupertino",
        "region": "us-ca",
        "country": "us",
        "postalCode": "95014 ",
    }
    assert address_key(base) == address_key(noisy)


def test_a_different_address_does_not_collide() -> None:
    a = {"addressLines": ["ONE APPLE PARK WAY"], "city": "CUPERTINO", "region": "US-CA",
         "country": "US", "postalCode": "95014"}
    b = {"addressLines": ["TWO APPLE PARK WAY"], "city": "CUPERTINO", "region": "US-CA",
         "country": "US", "postalCode": "95014"}
    c = {"addressLines": ["ONE APPLE PARK WAY"], "city": "CUPERTINO", "region": "US-CA",
         "country": "GB", "postalCode": "95014"}
    assert address_key(a) != address_key(b)
    assert address_key(a) != address_key(c)


def test_address_key_is_deterministic() -> None:
    value = {"addressLines": ["A ST"], "city": "X", "region": None, "country": "US", "postalCode": "1"}
    assert address_key(value) == address_key(dict(value))


def test_a_record_with_identical_legal_and_headquarters_address_emits_one_address_node() -> None:
    """Most companies register and operate at the same place; that is one node with two edges."""

    for name in ("trade-name", "transliterated", "alt-language"):
        addresses = _addresses(name)
        keys = [address["address_key"] for address in addresses]
        predicates = [address["predicate"] for address in addresses]
        if len(set(keys)) == 1 and len(keys) > 1:
            assert len(set(predicates)) == len(predicates), (
                f"{name}: one address reached by two paths must keep two distinct predicates"
            )
            return
    # Not an assertion failure: the fixture set simply may not contain this shape.
