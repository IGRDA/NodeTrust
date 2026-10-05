"""FR-105: the proxy pass adds only what it can prove, and abstains loudly otherwise."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from nodetrust_sources.edgar_proxy import extract_proxy_directors

ISSUER = {"cik": "0000320193", "name": "Apple Inc."}
REAL_PROXY_EXCERPT = (
    Path(__file__).resolve().parents[1] / "fixtures/corpus/edgar/proxy/aapl-def14a-excerpt.htm"
)

# A modern nominee-summary table: the day-job "Occupation" column never says "director", but
# the table's own "Director Since" column is a specific, standard SEC convention that no other
# kind of table carries. Real filings look exactly like this; `WELL_FORMED` above (an
# old-fashioned "Position" column that spells out the role) is a different, older convention.
NOMINEE_SUMMARY_TABLE = b"""<html><body>
<p>Election of Directors</p>
<table>
  <tr><th>Name</th><th>Occupation</th><th>Age</th><th>Director Since</th></tr>
  <tr><td>Wanda Austin</td><td>Retired President and CEO, The Aerospace Corporation</td><td>65</td><td>2015</td></tr>
  <tr><td>Andrea Jung</td><td>President and CEO, Grameen America</td><td>66</td><td>2008</td></tr>
</table>
</body></html>"""

WELL_FORMED = b"""<html><body>
<p>Election of Directors</p>
<table>
  <tr><th>Name</th><th>Age</th><th>Position</th></tr>
  <tr><td>Arthur D. Levinson</td><td>75</td><td>Chair of the Board</td></tr>
  <tr><td>Tim Cook</td><td>65</td><td>Chief Executive Officer and Director</td></tr>
</table>
</body></html>"""

NO_HEADER = b"""<html><body><table>
  <tr><td>Arthur D. Levinson</td><td>75</td><td>Chair of the Board</td></tr>
</table></body></html>"""

AMBIGUOUS = b"""<html><body>
<p>Election of Directors</p>
<table>
  <tr><th>Name</th><th>Other</th></tr>
  <tr><td>See page 42</td><td>&nbsp;</td></tr>
  <tr><td></td><td>Chair</td></tr>
</table></body></html>"""

PROSE_ONLY = b"""<html><body>
<p>Mr. Levinson has served as Chair of the Board since 2011 and is a director of the Company.</p>
</body></html>"""


def _roles(document: bytes) -> list[dict[str, Any]]:
    extracted = cast(dict[str, Any], extract_proxy_directors(document, issuer=ISSUER))
    return cast(list[dict[str, Any]], extracted["relationships"])


def test_a_well_formed_director_table_yields_director_roles() -> None:
    roles = _roles(WELL_FORMED)
    assert {role["person_name"] for role in roles} == {"Arthur D. Levinson", "Tim Cook"}
    assert all(role["predicate"] == "DIRECTOR_OF" for role in roles)
    assert all(role["issuer_cik"] == "0000320193" for role in roles)


def test_a_table_with_no_recognisable_header_produces_nothing() -> None:
    assert _roles(NO_HEADER) == []


def test_an_unparseable_row_produces_no_fact_rather_than_a_guess() -> None:
    """The headline behaviour. A row that does not resolve to a confident triple is dropped."""

    assert _roles(AMBIGUOUS) == []


def test_prose_is_never_a_source_of_a_role() -> None:
    """FR-105 accepts structured table sections only. A sentence is not a table."""

    assert _roles(PROSE_ONLY) == []


def test_every_emitted_role_carries_a_span_resolving_in_the_retained_filing() -> None:
    """The span covers the whole row, not just the name: a name alone does not entail a role
    (proven live — see `experiments/results/006-live-agent-canary.md`), so the retained span
    must at minimum still contain the exact name it names, verbatim, at that offset.
    """

    extracted = cast(dict[str, Any], extract_proxy_directors(WELL_FORMED, issuer=ISSUER))
    for role in cast(list[dict[str, Any]], extracted["relationships"]):
        span = cast(dict[str, int], role["span"])
        retained = WELL_FORMED[span["start"]:span["end"]].decode("utf-8")
        assert role["person_name"] in retained
        assert retained.startswith("<tr>")
        assert retained.endswith("</tr>")


def test_people_from_the_proxy_carry_no_identifier_and_stay_candidates() -> None:
    """INV-107. A proxy table gives a name, not a CIK, so these never merge with Form 4 people."""

    extracted = cast(dict[str, Any], extract_proxy_directors(WELL_FORMED, issuer=ISSUER))
    for person in cast(list[dict[str, Any]], extracted["people"]):
        assert person["identifier"] is None
        assert person["identity_state"] == "candidate"


def test_extraction_is_deterministic() -> None:
    assert extract_proxy_directors(WELL_FORMED, issuer=ISSUER) == extract_proxy_directors(
        WELL_FORMED, issuer=ISSUER
    )


def test_a_name_cell_that_is_not_a_person_name_is_rejected() -> None:
    document = b"""<html><body><p>Election of Directors</p><table>
      <tr><th>Name</th><th>Position</th></tr>
      <tr><td>TOTAL</td><td>Chair</td></tr>
      <tr><td>1,234,567</td><td>Director</td></tr>
      <tr><td>Continued on next page</td><td>Director</td></tr>
    </table></body></html>"""
    assert _roles(document) == []


def test_a_director_since_column_establishes_the_role_without_needing_the_word_director() -> None:
    """The real gap this closed: an occupation cell rarely repeats "director" by itself."""

    roles = _roles(NOMINEE_SUMMARY_TABLE)
    assert {role["person_name"] for role in roles} == {"Wanda Austin", "Andrea Jung"}
    assert all(role["predicate"] == "DIRECTOR_OF" for role in roles)
    # "Occupation" is not a recognised role header (it names a day job, not a title), so the
    # nominee-table signal alone supplies the fallback role rather than misreading that column.
    assert all(role["role_title"] == "Director" for role in roles)


def test_a_director_since_column_still_carries_a_recognised_role_column_when_present() -> None:
    document = b"""<html><body><p>Election of Directors</p><table>
      <tr><th>Name</th><th>Position</th><th>Director Since</th></tr>
      <tr><td>Wanda Austin</td><td>Lead Independent Director</td><td>2015</td></tr>
    </table></body></html>"""
    roles = _roles(document)
    assert len(roles) == 1
    assert roles[0]["role_title"] == "Lead Independent Director"


def test_the_span_carries_the_role_evidence_not_only_the_name() -> None:
    """The change this drove: a name-only span cannot entail "is a director"; the row can."""

    roles = _roles(NOMINEE_SUMMARY_TABLE)
    austin = next(role for role in roles if role["person_name"] == "Wanda Austin")
    span = cast(dict[str, int], austin["span"])
    retained = NOMINEE_SUMMARY_TABLE[span["start"]:span["end"]].decode("utf-8")
    assert "Wanda Austin" in retained
    assert "Director Since" not in retained  # the row, not the shared header
    assert "2015" in retained  # the row's own director-since value is still in scope


def test_a_director_since_column_still_requires_a_recognisable_person_name() -> None:
    document = b"""<html><body><p>Board of Directors</p><table>
      <tr><th>Name</th><th>Director Since</th></tr>
      <tr><td>TOTAL</td><td>&nbsp;</td></tr>
    </table></body></html>"""
    assert _roles(document) == []


def test_a_real_retained_def14a_excerpt_yields_the_nominees_it_actually_lists() -> None:
    """Apple's own 2026 proxy (FY2026 filing), retained byte-for-byte. Real content, not a mock."""

    document = REAL_PROXY_EXCERPT.read_bytes()
    extracted = cast(dict[str, Any], extract_proxy_directors(document, issuer=ISSUER))
    roles = cast(list[dict[str, Any]], extracted["relationships"])
    assert {role["person_name"] for role in roles} == {
        "Tim Cook", "Wanda Austin", "Alex Gorsky", "Andrea Jung", "Monica Lozano", "Ron Sugar",
        "Sue Wagner",
    }
    assert all(role["predicate"] == "DIRECTOR_OF" for role in roles)
    for role in roles:
        span = cast(dict[str, int], role["span"])
        retained = document[span["start"]:span["end"]].decode("utf-8")
        assert role["person_name"] in retained
        assert "Director Since" not in retained  # the row itself, not the shared header
