"""Thin transport for versioned user country policy and evidenced connections."""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from nodetrust_contracts import CountryRiskPolicy, EntityIntelligence


class IntelligencePort(Protocol):
    def policy(self, revision: int | None = None) -> CountryRiskPolicy: ...
    def update_policy(self, policy: CountryRiskPolicy) -> CountryRiskPolicy: ...
    def entity(
        self,
        entity_ref: UUID,
        *,
        world_as_of: datetime,
        belief_as_of: datetime,
        policy_revision: int | None = None,
    ) -> EntityIntelligence: ...


def create_intelligence_router(port: IntelligencePort) -> APIRouter:
    router = APIRouter()

    @router.get("/country-risk-policy", response_model=CountryRiskPolicy)
    def policy(revision: int | None = Query(default=None, ge=1)) -> CountryRiskPolicy:
        try:
            return port.policy(revision)
        except LookupError as error:
            raise HTTPException(404, str(error)) from error

    @router.put("/country-risk-policy", response_model=CountryRiskPolicy)
    def update_policy(body: CountryRiskPolicy) -> CountryRiskPolicy:
        try:
            return port.update_policy(body)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @router.get("/entities/{entity_ref}/intelligence", response_model=EntityIntelligence)
    def entity(
        entity_ref: UUID,
        world_as_of: datetime,
        belief_as_of: datetime,
        policy_revision: int | None = Query(default=None, ge=1),
    ) -> EntityIntelligence:
        try:
            return port.entity(
                entity_ref,
                world_as_of=world_as_of,
                belief_as_of=belief_as_of,
                policy_revision=policy_revision,
            )
        except LookupError as error:
            raise HTTPException(404, str(error)) from error

    return router
