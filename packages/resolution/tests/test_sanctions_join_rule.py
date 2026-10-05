"""BEH-043: a designation attaches on an identifier, never on a name."""

from __future__ import annotations

from typing import Any, cast

from nodetrust_resolution.sanctions import (
    CorpusCompany,
    SanctionedParty,
    join_sanctions,
)

APPLE = CorpusCompany(entity_ref="e-apple", lei="HWUPKR0MPOU8FGXBT394", name="Apple Inc.")
OTHER = CorpusCompany(entity_ref="e-other", lei="253400V1H6ART1UQ0N98", name="Some Bank AG")

MATCHING = SanctionedParty(
    profile_id="1", name="SOME BANK AG", lei="253400V1H6ART1UQ0N98",
    programme="UKRAINE-EO13662", listed_on="2022-02-22",
)
NAME_ONLY = SanctionedParty(
    profile_id="2", name="Apple Inc.", lei=None, programme="SDGT", listed_on="2020-01-01",
)
UNRELATED = SanctionedParty(
    profile_id="3", name="Nothing In Common Ltd", lei=None, programme="SDGT", listed_on="2020-01-01",
)


def test_an_exact_identifier_merges_the_designation_into_the_company() -> None:
    result = join_sanctions([MATCHING], corpus=[APPLE, OTHER])
    assert len(result.designations) == 1
    designation = result.designations[0]
    assert designation.entity_ref == "e-other"
    assert designation.basis == "identifier_confirmed"
    assert designation.identifier == "LEI:253400V1H6ART1UQ0N98"


def test_a_name_only_overlap_produces_an_unresolved_candidate_and_no_designation() -> None:
    """The rule that must not be relaxed. A shared name is not a shared party."""

    result = join_sanctions([NAME_ONLY], corpus=[APPLE, OTHER])
    assert result.designations == ()
    assert len(result.unresolved) == 1
    candidate = result.unresolved[0]
    assert candidate.entity_ref == "e-apple"
    assert candidate.label == "Apple Inc."
    assert "identifier" in candidate.reason.lower()


def test_a_name_only_overlap_produces_no_edge_of_any_kind() -> None:
    result = join_sanctions([NAME_ONLY], corpus=[APPLE])
    assert result.designations == ()
    assert not hasattr(result.unresolved[0], "fact_id"), "a candidate is not a fact"


def test_an_sdn_party_matching_nothing_stays_its_own_node() -> None:
    result = join_sanctions([UNRELATED], corpus=[APPLE, OTHER])
    assert result.designations == ()
    assert result.unresolved == ()
    assert result.unjoined == ("3",), "an unmatched party remains in its own subgraph"


def test_case_and_punctuation_differences_still_only_produce_a_candidate() -> None:
    noisy = SanctionedParty(
        profile_id="4", name="APPLE, INC.", lei=None, programme="SDGT", listed_on="2020-01-01"
    )
    result = join_sanctions([noisy], corpus=[APPLE])
    assert result.designations == ()
    assert len(result.unresolved) == 1


def test_an_lei_that_fails_its_check_digits_is_not_an_identifier_match() -> None:
    forged = SanctionedParty(
        profile_id="5", name="Some Bank AG", lei="U16003DL200PLC140650",
        programme="X", listed_on="2020-01-01",
    )
    result = join_sanctions([forged], corpus=[OTHER])
    assert result.designations == (), "a shape-matching non-LEI must never confirm an identity"


def test_the_designation_retains_its_programme_and_date() -> None:
    designation = join_sanctions([MATCHING], corpus=[OTHER]).designations[0]
    assert designation.programme == "UKRAINE-EO13662"
    assert designation.listed_on == "2022-02-22"


def test_joining_is_deterministic() -> None:
    parties = [MATCHING, NAME_ONLY, UNRELATED]
    first = join_sanctions(parties, corpus=[APPLE, OTHER])
    second = join_sanctions(list(reversed(parties)), corpus=[OTHER, APPLE])
    assert sorted(d.entity_ref for d in first.designations) == sorted(
        d.entity_ref for d in second.designations
    )
    assert sorted(u.label for u in first.unresolved) == sorted(u.label for u in second.unresolved)


def test_every_unresolved_candidate_is_retrievable_for_display() -> None:
    """An abstention nobody can see is indistinguishable from a miss."""

    result = join_sanctions([NAME_ONLY], corpus=[APPLE])
    candidate = cast(Any, result.unresolved[0])
    assert candidate.authority == "OFAC"
    assert candidate.programme == "SDGT"
    assert candidate.profile_id == "2"
