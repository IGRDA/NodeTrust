"""ASK transport route over the generated CTR-021 contract."""

from __future__ import annotations

from typing import Protocol

from fastapi import APIRouter
from nodetrust_contracts import QueryAsk


class AskPort(Protocol):
    """Answer only through the accepted-knowledge ASK boundary."""

    def ask(self, request: QueryAsk) -> QueryAsk: ...


def create_ask_router(*, ask_port: AskPort) -> APIRouter:
    """Create the thin ASK router; grounding remains below transport."""

    router = APIRouter()

    @router.post("/ask", response_model=QueryAsk)
    @router.post("/asks", response_model=QueryAsk)
    def ask(request: QueryAsk) -> QueryAsk:
        return ask_port.ask(request)

    return router
