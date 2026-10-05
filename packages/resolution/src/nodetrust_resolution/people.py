"""INV-107: person identity requires an identifier, never a name.

Two directors called "JOHN SMITH" filing at two issuers are two people until something
authoritative says otherwise. Merging them on the strength of a shared string is the single
most consequential error this system could make quietly, because the resulting graph would
connect parties that have nothing to do with each other and every edge would still cite a
real document.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PersonCandidate:
    """One appearance of a person in one source document."""

    name: str
    identifier_scheme: str | None
    identifier: str | None
    source: str

    @property
    def identity_key(self) -> tuple[str, str] | None:
        """The only key on which two appearances may be merged."""

        if self.identifier_scheme is None or self.identifier is None:
            return None
        scheme = self.identifier_scheme.strip()
        value = self.identifier.strip()
        if not scheme or not value:
            return None
        return (scheme, value)


@dataclass(frozen=True, slots=True)
class ResolvedPerson:
    """One person, and the appearances that were merged into them."""

    name: str
    identifier_scheme: str | None
    identifier: str | None
    identity_state: str
    members: tuple[PersonCandidate, ...]


def resolve_people(candidates: Iterable[PersonCandidate]) -> Sequence[ResolvedPerson]:
    """Group appearances into people, merging only on a shared authoritative identifier."""

    ordered = tuple(candidates)
    for candidate in ordered:
        if not candidate.name.strip():
            raise ValueError("a person candidate must carry a name")

    identified: dict[tuple[str, str], list[PersonCandidate]] = {}
    unidentified: list[PersonCandidate] = []
    for candidate in ordered:
        key = candidate.identity_key
        if key is None:
            # Deliberately not grouped with anything, including an identical name.
            unidentified.append(candidate)
        else:
            identified.setdefault(key, []).append(candidate)

    resolved: list[ResolvedPerson] = []
    for (scheme, value), members in sorted(identified.items()):
        resolved.append(
            ResolvedPerson(
                # The first appearance names the person; the rest are retained as aliases.
                name=members[0].name,
                identifier_scheme=scheme,
                identifier=value,
                identity_state="resolved",
                members=tuple(members),
            )
        )
    for candidate in unidentified:
        resolved.append(
            ResolvedPerson(
                name=candidate.name,
                identifier_scheme=None,
                identifier=None,
                identity_state="candidate",
                members=(candidate,),
            )
        )
    return tuple(resolved)
