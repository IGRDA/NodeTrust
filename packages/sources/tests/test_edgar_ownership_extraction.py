"""FR-104: officers and directors come from structured filings, never from prose."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from nodetrust_sources.edgar import extract_ownership_filing

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/corpus/edgar"


def _extract(name: str) -> tuple[dict[str, Any], bytes]:
    document = (FIXTURES / f"{name}.xml").read_bytes()
    return cast(dict[str, Any], extract_ownership_filing(document)), document


def _relationships(name: str) -> list[dict[str, Any]]:
    extracted, _ = _extract(name)
    return cast(list[dict[str, Any]], extracted["relationships"])


def test_an_officer_filing_yields_an_officer_role_with_its_title() -> None:
    extracted, _ = _extract("form4-officer-with-title")
    people = cast(list[dict[str, Any]], extracted["people"])
    assert [person["name"] for person in people] == ["Newstead Jennifer"]
    assert people[0]["cik"] == "0001780525"

    officer = [r for r in _relationships("form4-officer-with-title") if r["predicate"] == "OFFICER_OF"]
    assert officer, "isOfficer must produce an OFFICER_OF relationship"
    assert officer[0]["role_title"] == "SVP, GC and Government Affairs"
    assert officer[0]["valid_from"] == "2026-09-01"


def test_a_director_only_filing_yields_a_director_role_and_no_officer_role() -> None:
    """`isDirector` is `true` and `isOfficer` is *absent*, not `false`. A `== "1"` test finds nobody."""

    relationships = _relationships("form4-director-only")
    assert [r["predicate"] for r in relationships] == ["DIRECTOR_OF"]
    assert relationships[0]["role_title"] is None


def test_a_person_who_is_both_yields_both_roles() -> None:
    relationships = _relationships("form4-director-and-officer")
    assert {r["predicate"] for r in relationships} == {"DIRECTOR_OF", "OFFICER_OF"}
    officer = next(r for r in relationships if r["predicate"] == "OFFICER_OF")
    assert officer["role_title"] == "CEO"


def test_the_issuer_is_identified_by_its_cik_and_name() -> None:
    extracted, _ = _extract("form4-director-and-officer")
    issuer = cast(dict[str, Any], extracted["issuer"])
    assert issuer["cik"] == "0000320193"
    assert issuer["name"] == "Apple Inc."
    assert issuer["ticker"] == "AAPL"


def test_every_relationship_carries_the_person_and_issuer_it_relates() -> None:
    for name in ("form4-officer-with-title", "form4-director-only", "form4-director-and-officer"):
        for relationship in _relationships(name):
            assert relationship["person_cik"], "a role with no person identifier cannot be committed"
            assert relationship["issuer_cik"]


@pytest.mark.parametrize(
    "name", ["form4-officer-with-title", "form4-director-only", "form4-director-and-officer"]
)
def test_every_span_resolves_to_its_exact_bytes_in_the_retained_filing(name: str) -> None:
    extracted, document = _extract(name)
    people = cast(list[dict[str, Any]], extracted["people"])
    for person in people:
        span = cast(dict[str, int], person["span"])
        assert document[span["start"]:span["end"]].decode("utf-8") == person["name"]
    for relationship in cast(list[dict[str, Any]], extracted["relationships"]):
        span = cast(dict[str, int], relationship["span"])
        assert span["end"] > span["start"]
        assert document[span["start"]:span["end"]]


def test_extraction_is_deterministic_and_calls_no_model() -> None:
    first, _ = _extract("form4-director-and-officer")
    second, _ = _extract("form4-director-and-officer")
    assert first == second
    assert first["extraction_method"] == "edgar-form345-xpath-v1"


def test_a_filing_with_no_reporting_owner_relationship_produces_no_role() -> None:
    """Abstain rather than guess: no declared relationship means no fact."""

    document = b"""<?xml version="1.0"?>
<ownershipDocument>
  <periodOfReport>2026-01-01</periodOfReport>
  <issuer><issuerCik>0000320193</issuerCik><issuerName>Apple Inc.</issuerName></issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerCik>0001</rptOwnerCik><rptOwnerName>NOBODY</rptOwnerName></reportingOwnerId>
  </reportingOwner>
</ownershipDocument>"""
    extracted = cast(dict[str, Any], extract_ownership_filing(document))
    assert extracted["relationships"] == []
    assert len(cast(list[object], extracted["people"])) == 1


def test_a_malformed_filing_is_refused_rather_than_partially_believed() -> None:
    with pytest.raises(ValueError):
        extract_ownership_filing(b"<ownershipDocument><issuer>")
