"""Pure assembly of immutable M1 party-profile snapshots."""

from __future__ import annotations

from dataclasses import dataclass

from .entities import Party, Relationship, _canonical_uuid


@dataclass(frozen=True, slots=True)
class _ProfileSnapshot:
    subject_id: str
    parties: tuple[Party, ...]
    relationships: tuple[Relationship, ...]


def assemble_profile(
    *,
    subject_id: str,
    parties: tuple[Party, ...],
    relationships: tuple[Relationship, ...],
) -> _ProfileSnapshot:
    """Build a closed profile after validating every identity and typed endpoint."""

    canonical_subject_id = _canonical_uuid(subject_id, field_name="subject_id")
    party_snapshot = tuple(parties)
    relationship_snapshot = tuple(relationships)

    if not party_snapshot:
        raise ValueError("parties must contain the profile subject")
    if not all(isinstance(party, Party) for party in party_snapshot):
        raise TypeError("parties must contain only Party values")
    if not all(isinstance(relationship, Relationship) for relationship in relationship_snapshot):
        raise TypeError("relationships must contain only Relationship values")

    parties_by_id = {party.internal_id: party for party in party_snapshot}
    if len(parties_by_id) != len(party_snapshot):
        raise ValueError("party internal_ids must be unique")
    if canonical_subject_id not in parties_by_id:
        raise ValueError("subject_id must identify a party in the profile")

    for relationship in relationship_snapshot:
        for endpoint_name, endpoint in (
            ("source", relationship.source),
            ("target", relationship.target),
        ):
            party = parties_by_id.get(endpoint.internal_id)
            if party is None:
                raise ValueError(f"relationship {endpoint_name} must identify a profile party")
            if party.type is not endpoint.type:
                raise ValueError(f"relationship {endpoint_name} type must match its profile party")

    return _ProfileSnapshot(
        subject_id=canonical_subject_id,
        parties=party_snapshot,
        relationships=relationship_snapshot,
    )
