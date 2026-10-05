"""CTR-036 entity-name search transport."""

from datetime import datetime
from typing import Protocol

from fastapi import APIRouter, HTTPException
from nodetrust_contracts import QuerySearch


class SearchPort(Protocol):
    def search(
        self,
        query: str,
        *,
        limit: int,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QuerySearch: ...


def create_search_router(port: SearchPort) -> APIRouter:
    router = APIRouter()

    @router.get("/search", response_model=QuerySearch)
    def search(
        q: str,
        world_as_of: datetime,
        belief_as_of: datetime,
        limit: int = 20,
    ) -> QuerySearch:
        """Rank evidence-backed names at an explicit position in both of DOM-003's clocks.

        Neither clock has a default. Silently defaulting one is how "what was true then" and
        "what we believed then" collapse into a single wrong answer, so a missing clock is a
        422 rather than a guess.
        """

        if not q.strip():
            raise HTTPException(status_code=422, detail={"code": "QUERY_REQUIRED"})
        return port.search(
            q,
            limit=min(max(limit, 1), 100),
            world_as_of=world_as_of,
            belief_as_of=belief_as_of,
        )

    return router
