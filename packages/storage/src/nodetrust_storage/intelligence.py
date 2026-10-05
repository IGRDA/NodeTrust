"""Country policy configuration and temporal evidence reads; no accepted-fact writes."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

import psycopg
from nodetrust_contracts import CountryRiskPolicy, EntityIntelligence
from nodetrust_domain.country_risk import country_signals
from psycopg.types.json import Jsonb


class NeighborhoodReader(Protocol):
    def get_neighborhood(
        self,
        entity_id: UUID,
        *,
        depth: int,
        world_as_of: datetime | None = None,
        belief_as_of: datetime | None = None,
    ) -> Mapping[str, object] | None: ...


class IntelligenceStore:
    def __init__(self, dsn: str, reader: NeighborhoodReader) -> None:
        self._dsn = dsn
        self._reader = reader

    def policy(self, revision: int | None = None) -> CountryRiskPolicy:
        with psycopg.connect(self._dsn) as connection:
            row = connection.execute(
                "SELECT revision, created_at, ratings FROM public.api_country_risk_policy "
                "WHERE (%s::integer IS NULL OR revision = %s) ORDER BY revision DESC LIMIT 1",
                (revision, revision),
            ).fetchone()
        if row is None:
            raise LookupError("Country policy revision not found")
        return CountryRiskPolicy(revision=row[0], created_at=row[1], ratings=row[2])

    def update_policy(self, policy: CountryRiskPolicy) -> CountryRiskPolicy:
        ratings = [rating.model_dump() for rating in policy.ratings]
        if len({r["country_code"] for r in ratings}) != len(ratings):
            raise ValueError("Each country can have only one rating")
        if any(not str(r["reason"]).strip() for r in ratings):
            raise ValueError("Each rating needs a reason")
        try:
            with psycopg.connect(self._dsn) as connection:
                row = connection.execute(
                    "SELECT public.update_country_risk_policy(%s, %s)",
                    (policy.revision, Jsonb(ratings)),
                ).fetchone()
        except psycopg.errors.SerializationFailure as error:
            raise ValueError("Country policy changed; reload before saving") from error
        assert row is not None
        return self.policy(row[0])

    def entity(
        self,
        entity_ref: UUID,
        *,
        world_as_of: datetime,
        belief_as_of: datetime,
        policy_revision: int | None = None,
    ) -> EntityIntelligence:
        from typing import cast

        graph = self._reader.get_neighborhood(
            entity_ref, depth=2, world_as_of=world_as_of, belief_as_of=belief_as_of
        )
        if graph is None:
            raise LookupError("Entity not found")
        policy = self.policy(policy_revision)
        signals = country_signals(
            str(entity_ref),
            cast(Sequence[Mapping[str, Any]], graph["nodes"]),
            cast(Sequence[Mapping[str, Any]], graph["edges"]),
            [r.model_dump() for r in policy.ratings],
        )
        return EntityIntelligence.model_validate(
            {
                "entity_ref": str(entity_ref),
                "policy_revision": policy.revision,
                "signals": signals,
                "path_depth": 2,
                "coverage_notice": "Country ratings are user policy, not sanctions findings. Indirect connections are limited to two recorded relationship hops; they do not transfer risk or establish complete coverage.",
            }
        )


def create_intelligence_store(dsn: str) -> IntelligenceStore:
    """Compose configuration and scoped evidence reads within the owning package."""
    from .api_port import create_api_read_port

    return IntelligenceStore(dsn, create_api_read_port(dsn))
