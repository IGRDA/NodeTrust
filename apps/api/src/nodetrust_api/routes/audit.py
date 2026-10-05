"""Read-only audit transport for one closed citation chain."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol
from uuid import UUID

from fastapi import APIRouter, HTTPException
from nodetrust_contracts import CitationChain


class AuditPort(Protocol):
    """Return a complete retained citation chain by its public identity."""

    def audit(self, citation_chain_id: UUID) -> CitationChain: ...


class CompletedCitationChainReader(Protocol):
    """Read one already-completed audit chain without a fact-route fallback."""

    def get_completed_citation_chain(
        self, citation_chain_id: str
    ) -> Mapping[str, object] | None: ...


class CitationChainNotReadyError(RuntimeError):
    """A known audit chain has not completed its public read-model projection."""


def create_audit_router(*, audit_port: AuditPort) -> APIRouter:
    """Create a provenance-only route without document or research access."""

    router = APIRouter()

    @router.get("/audit/{citation_chain_id}", response_model=CitationChain)
    def audit(citation_chain_id: UUID) -> CitationChain:
        return audit_port.audit(citation_chain_id)

    return router


def create_audit_export_router(
    *, citation_chain_reader: CompletedCitationChainReader
) -> APIRouter:
    """Expose exactly one completed chain for the operator audit-export flow."""

    router = APIRouter()

    @router.get("/citation-chains/{citation_chain_id}/audit-export")
    def get_audit_export(citation_chain_id: str) -> Mapping[str, object]:
        try:
            chain = citation_chain_reader.get_completed_citation_chain(citation_chain_id)
        except CitationChainNotReadyError:
            raise HTTPException(status_code=409, detail={"code": "CITATION_CHAIN_NOT_READY"}) from None
        if chain is None:
            raise HTTPException(status_code=404, detail={"code": "CITATION_CHAIN_NOT_FOUND"})
        run = chain.get("run")
        run_state = run.get("state", run.get("status")) if isinstance(run, Mapping) else None
        if run_state != "completed":
            raise HTTPException(status_code=409, detail={"code": "CITATION_CHAIN_NOT_READY"})
        return chain

    return router
