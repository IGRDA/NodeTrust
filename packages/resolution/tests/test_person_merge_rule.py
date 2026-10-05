"""INV-107: no two people are merged on name alone."""

from __future__ import annotations

from typing import Any, cast

import pytest
from nodetrust_resolution.people import PersonCandidate, resolve_people

DIRECTOR = PersonCandidate(
    name="LEVINSON ARTHUR D", identifier_scheme="CIK", identifier="0001214128", source="edgar"
)
SAME_PERSON_ELSEWHERE = PersonCandidate(
    name="Levinson Arthur D.", identifier_scheme="CIK", identifier="0001214128", source="edgar"
)
DIFFERENT_PERSON_SAME_NAME = PersonCandidate(
    name="LEVINSON ARTHUR D", identifier_scheme="CIK", identifier="0009999999", source="edgar"
)
NO_IDENTIFIER = PersonCandidate(
    name="LEVINSON ARTHUR D", identifier_scheme=None, identifier=None, source="def14a"
)


def _groups(*candidates: PersonCandidate) -> list[list[str]]:
    resolved = resolve_people(candidates)
    return [sorted(member.name for member in group.members) for group in resolved]


def test_two_filings_by_the_same_reporting_owner_cik_merge_to_one_person() -> None:
    resolved = resolve_people((DIRECTOR, SAME_PERSON_ELSEWHERE))
    assert len(resolved) == 1
    assert resolved[0].identifier == "0001214128"


def test_two_identical_names_with_different_ciks_stay_two_people() -> None:
    """The whole point. A shared name is not evidence of a shared person."""

    resolved = resolve_people((DIRECTOR, DIFFERENT_PERSON_SAME_NAME))
    assert len(resolved) == 2


def test_a_person_with_no_identifier_never_merges_into_one_that_has_one() -> None:
    resolved = resolve_people((DIRECTOR, NO_IDENTIFIER))
    assert len(resolved) == 2
    unidentified = [group for group in resolved if group.identifier is None]
    assert len(unidentified) == 1
    assert unidentified[0].identity_state == "candidate", (
        "an unidentified person is a candidate, not a resolved identity"
    )


def test_two_unidentified_people_with_the_same_name_stay_separate() -> None:
    other = PersonCandidate(
        name="LEVINSON ARTHUR D", identifier_scheme=None, identifier=None, source="def14a"
    )
    resolved = resolve_people((NO_IDENTIFIER, other))
    assert len(resolved) == 2, "identical unidentified names must not collapse into one person"


def test_identifiers_from_different_schemes_never_merge() -> None:
    lei_shaped = PersonCandidate(
        name="LEVINSON ARTHUR D", identifier_scheme="LEI", identifier="0001214128", source="gleif"
    )
    resolved = resolve_people((DIRECTOR, lei_shaped))
    assert len(resolved) == 2, "a CIK and an LEI that read alike are not the same identifier"


def test_an_identified_person_keeps_a_resolved_identity_state() -> None:
    resolved = resolve_people((DIRECTOR,))
    assert resolved[0].identity_state == "resolved"


def test_resolution_is_deterministic_and_order_independent() -> None:
    forward = _groups(DIRECTOR, DIFFERENT_PERSON_SAME_NAME, NO_IDENTIFIER)
    backward = _groups(NO_IDENTIFIER, DIFFERENT_PERSON_SAME_NAME, DIRECTOR)
    assert sorted(forward) == sorted(backward)


def test_every_group_retains_the_candidates_it_was_built_from() -> None:
    """A merge must stay reversible: the pre-merge identities are retained."""

    resolved = resolve_people((DIRECTOR, SAME_PERSON_ELSEWHERE))
    members = cast(tuple[Any, ...], resolved[0].members)
    assert {member.name for member in members} == {DIRECTOR.name, SAME_PERSON_ELSEWHERE.name}


def test_a_blank_identifier_is_treated_as_absent_not_as_a_shared_key() -> None:
    blank_a = PersonCandidate(name="A PERSON", identifier_scheme="CIK", identifier="  ", source="x")
    blank_b = PersonCandidate(name="ANOTHER PERSON", identifier_scheme="CIK", identifier="", source="y")
    resolved = resolve_people((blank_a, blank_b))
    assert len(resolved) == 2, "blank identifiers must not collapse unrelated people"


def test_a_candidate_with_no_name_is_refused() -> None:
    with pytest.raises(ValueError):
        resolve_people((PersonCandidate(name="   ", identifier_scheme="CIK", identifier="1", source="x"),))
