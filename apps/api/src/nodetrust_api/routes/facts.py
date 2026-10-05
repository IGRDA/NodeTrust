"""Accepted-fact explanation and provenance-gated content routes."""

from typing import Annotated, Protocol
from uuid import UUID

from fastapi import FastAPI, Path
from fastapi.responses import Response
from nodetrust_contracts import CitationChain


class FactExplanationPort(Protocol):
    """Explain an accepted fact through its complete citation chain."""

    def explain_fact(self, fact_id: UUID, version: int | None) -> CitationChain: ...

    def evidence_content(
        self,
        fact_id: UUID,
        *,
        version_no: int,
        evidence_id: UUID,
    ) -> Response: ...


def register_fact_routes(app: FastAPI, ports: FactExplanationPort) -> None:
    """Bind accepted-fact explanations to HTTP."""

    @app.get("/facts/{fact_id}/explanation", response_model=CitationChain)
    def explain_fact(fact_id: UUID, version: int | None = None) -> CitationChain:
        return ports.explain_fact(fact_id, version)

    @app.get(
        "/facts/{fact_id}/versions/{version_no}/evidence/{evidence_id}/content",
        response_class=Response,
    )
    def evidence_content(
        fact_id: UUID,
        version_no: Annotated[int, Path(ge=1)],
        evidence_id: UUID,
    ) -> Response:
        return ports.evidence_content(
            fact_id,
            version_no=version_no,
            evidence_id=evidence_id,
        )
