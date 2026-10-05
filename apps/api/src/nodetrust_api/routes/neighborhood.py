"""CTR-037 bounded entity-neighbourhood transport."""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from fastapi import APIRouter, HTTPException
from nodetrust_contracts import QueryNeighborhood


class NeighborhoodPort(Protocol):
    """Closed graph read and evidence operations."""

    def neighborhood(
        self,
        entity_ref: UUID,
        *,
        depth: int,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QueryNeighborhood: ...

    def graph_evidence(self, evidence_id: UUID) -> dict[str, object] | None: ...


def create_neighborhood_router(port: NeighborhoodPort) -> APIRouter:
    router = APIRouter()

    @router.get("/neighborhood/{entity_ref}", response_model=QueryNeighborhood)
    def neighborhood(
        entity_ref: UUID,
        world_as_of: datetime,
        belief_as_of: datetime,
        depth: int = 1,
    ) -> QueryNeighborhood:
        """Return a bounded ego-network at an explicit position in both clocks (DOM-003).

        Neither clock has a default; a missing one is a 422 rather than a guess.
        """

        if depth > 2:
            raise HTTPException(status_code=422, detail={"code": "DEPTH_EXCEEDS_MAXIMUM"})
        if depth < 1:
            raise HTTPException(status_code=422, detail={"code": "DEPTH_REQUIRED"})
        return port.neighborhood(
            entity_ref,
            depth=depth,
            world_as_of=world_as_of,
            belief_as_of=belief_as_of,
        )

    @router.get("/evidence/{evidence_id}")
    def graph_evidence(evidence_id: UUID) -> dict[str, object]:
        evidence = port.graph_evidence(evidence_id)
        if evidence is None:
            raise HTTPException(status_code=404, detail={"code": "EVIDENCE_NOT_FOUND"})
        return evidence

    return router
