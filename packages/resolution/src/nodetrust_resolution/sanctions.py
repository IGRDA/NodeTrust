"""BEH-043: sanctions attach on identifiers, and abstention is a displayed outcome.

An OFAC entry and a corpus company are the same party only when a stable identifier says so.
A shared name is not evidence: "Apple Inc." appears in registers all over the world, and a
designation attached on that basis would be both wrong and fully cited, which is the worst
combination this system can produce.

Name overlaps are not discarded either. They become `UnresolvedCandidate`s that the inspector
displays, because an abstention nobody can see is indistinguishable from having missed
something.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from nodetrust_domain import is_valid_lei


@dataclass(frozen=True, slots=True)
class CorpusCompany:
    entity_ref: str
    lei: str | None
    name: str


@dataclass(frozen=True, slots=True)
class SanctionedParty:
    profile_id: str
    name: str
    lei: str | None
    programme: str | None
    listed_on: str | None


@dataclass(frozen=True, slots=True)
class Designation:
    entity_ref: str
    profile_id: str
    authority: str
    programme: str | None
    listed_on: str | None
    basis: str
    identifier: str


@dataclass(frozen=True, slots=True)
class UnresolvedCandidate:
    """A recorded name overlap that is deliberately *not* a fact."""

    entity_ref: str
    profile_id: str
    label: str
    authority: str
    programme: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class JoinResult:
    designations: tuple[Designation, ...]
    unresolved: tuple[UnresolvedCandidate, ...]
    unjoined: tuple[str, ...]


def _normalise(name: str) -> str:
    folded = "".join(character if character.isalnum() else " " for character in name.upper())
    return " ".join(folded.split())


def join_sanctions(
    parties: Iterable[SanctionedParty], *, corpus: Sequence[CorpusCompany]
) -> JoinResult:
    """Attach designations on identifier matches; record name overlaps as candidates."""

    by_lei = {
        company.lei: company
        for company in corpus
        if company.lei is not None and is_valid_lei(company.lei)
    }
    by_name: dict[str, list[CorpusCompany]] = {}
    for company in corpus:
        by_name.setdefault(_normalise(company.name), []).append(company)

    designations: list[Designation] = []
    unresolved: list[UnresolvedCandidate] = []
    unjoined: list[str] = []

    for party in sorted(parties, key=lambda item: item.profile_id):
        # An identifier is only an identifier if it validates. A shape-matching national
        # company number must never confirm an identity.
        if party.lei is not None and is_valid_lei(party.lei) and party.lei in by_lei:
            company = by_lei[party.lei]
            designations.append(
                Designation(
                    entity_ref=company.entity_ref,
                    profile_id=party.profile_id,
                    authority="OFAC",
                    programme=party.programme,
                    listed_on=party.listed_on,
                    basis="identifier_confirmed",
                    identifier=f"LEI:{party.lei}",
                )
            )
            continue

        overlaps = by_name.get(_normalise(party.name), [])
        if not overlaps:
            unjoined.append(party.profile_id)
            continue
        for company in sorted(overlaps, key=lambda item: item.entity_ref):
            unresolved.append(
                UnresolvedCandidate(
                    entity_ref=company.entity_ref,
                    profile_id=party.profile_id,
                    label=company.name,
                    authority="OFAC",
                    programme=party.programme,
                    reason=(
                        "Name overlap only. No shared stable identifier confirms that this "
                        "designated party is the same party as this company, so no designation "
                        "is attached and no edge is drawn."
                    ),
                )
            )

    return JoinResult(
        designations=tuple(designations),
        unresolved=tuple(unresolved),
        unjoined=tuple(unjoined),
    )
