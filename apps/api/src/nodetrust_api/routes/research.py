"""MVP register-research submission transport."""

from typing import Protocol

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field


class ResearchRequest(BaseModel):
    """One bounded list of company names; raw source data never enters the API."""

    names: list[str] = Field(min_length=1, max_length=100)


class ResearchPort(Protocol):
    def submit_research(self, names: list[str]) -> list[dict[str, str]]: ...


def create_research_router(port: ResearchPort) -> APIRouter:
    router = APIRouter()

    @router.post("/research")
    def research(request: ResearchRequest) -> dict[str, object]:
        names = [name.strip() for name in request.names]
        if any(not name for name in names):
            raise HTTPException(status_code=422, detail={"code": "NAME_REQUIRED"})
        return {"outcomes": port.submit_research(names)}

    return router
