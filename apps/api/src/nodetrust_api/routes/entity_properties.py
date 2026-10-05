"""CTR-038 entity inspector transport (FR-114)."""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from fastapi import APIRouter
from nodetrust_contracts import QueryEntityProperties


class EntityPropertiesPort(Protocol):
    def entity_properties(
        self,
        entity_ref: UUID,
        *,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QueryEntityProperties: ...


def create_entity_properties_router(port: EntityPropertiesPort) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/entities/{entity_ref}/properties",
        response_model=QueryEntityProperties,
        response_model_exclude_none=True,
    )
    def entity_properties(
        entity_ref: UUID,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QueryEntityProperties:
        """Serve the inspector at an explicit position in both clocks (DOM-003).

        Neither clock has a default; a missing one is a 422 rather than a guess.
        """

        return port.entity_properties(
            entity_ref,
            world_as_of=world_as_of,
            belief_as_of=belief_as_of,
        )

    return router
