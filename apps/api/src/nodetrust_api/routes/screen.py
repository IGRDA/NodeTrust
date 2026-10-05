"""Thin SCREEN transport preserving every service-returned row."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from fastapi import APIRouter, HTTPException
from nodetrust_contracts import QueryScreen


class ScreenService(Protocol):
    """Screen a bounded list without dropping unresolved inputs."""

    def screen(
        self, *, entity_refs: Sequence[str], as_of: str, topics: Sequence[str]
    ) -> Sequence[Mapping[str, object]]: ...


class QueryScreenPort(Protocol):
    """Return one closed, provenance-complete SCREEN result."""

    def screen(self, request: QueryScreen) -> QueryScreen: ...


def create_screen_router(*, screen_service: ScreenService) -> APIRouter:
    """Create the SCREEN endpoint over a small application service port."""

    router = APIRouter()

    @router.post("/screens")
    def screen(payload: dict[str, object]) -> dict[str, object]:
        entity_refs = _strings(payload.get("entity_refs"), field="entity_refs")
        topics = _strings(payload.get("topics"), field="topics")
        as_of = payload.get("as_of")
        if not isinstance(as_of, str) or not as_of:
            raise HTTPException(status_code=422, detail={"code": "AS_OF_REQUIRED"})
        rows = screen_service.screen(entity_refs=entity_refs, as_of=as_of, topics=topics)
        return {"rows": [dict(row) for row in rows]}

    return router


def create_query_screen_router(*, screen_port: QueryScreenPort) -> APIRouter:
    """Create the generated-contract SCREEN route used by production composition.

    This is intentionally separate from the early M6 watch-target transport above:
    production SCREEN requests and responses are the closed CTR-019 documents, not a
    convenience payload assembled by the HTTP layer.
    """

    router = APIRouter()

    @router.post("/screen", response_model=QueryScreen)
    @router.post("/screens", response_model=QueryScreen)
    def screen(request: QueryScreen) -> QueryScreen:
        return screen_port.screen(request)

    return router


def _strings(value: object, *, field: str) -> tuple[str, ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise HTTPException(status_code=422, detail={"code": f"{field.upper()}_REQUIRED"})
    strings = tuple(item for item in value if isinstance(item, str) and item)
    if len(strings) != len(value):
        raise HTTPException(status_code=422, detail={"code": f"{field.upper()}_INVALID"})
    return strings
