"""FastAPI application assembly for NodeTrust's accepted-knowledge boundary."""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from fastapi import APIRouter, FastAPI
from fastapi.responses import Response
from nodetrust_contracts import (
    CitationChain,
    M1ArtifactAssemblyBundle,
    QueryAsk,
    QueryDelta,
    QueryEntityProperties,
    QueryNeighborhood,
    QueryPath,
    QueryProfile,
    QueryScreen,
    QuerySearch,
    RunEnvelope,
)

from nodetrust_api.routes.ask import create_ask_router
from nodetrust_api.routes.audit import create_audit_export_router
from nodetrust_api.routes.corpus_snapshots import create_corpus_snapshot_router
from nodetrust_api.routes.delta import register_delta_routes
from nodetrust_api.routes.entity_properties import create_entity_properties_router
from nodetrust_api.routes.facts import register_fact_routes
from nodetrust_api.routes.neighborhood import create_neighborhood_router
from nodetrust_api.routes.path import create_path_router
from nodetrust_api.routes.predicates import create_predicates_router
from nodetrust_api.routes.profile import register_profile_routes
from nodetrust_api.routes.research import create_research_router
from nodetrust_api.routes.runs import register_run_routes
from nodetrust_api.routes.screen import create_query_screen_router
from nodetrust_api.routes.search import create_search_router


class AcceptedKnowledgePorts(Protocol):
    """Application operations exposed by the M1 HTTP transport."""

    def list_predicates(self) -> list[dict[str, object]]: ...

    def entity_properties(
        self,
        entity_ref: UUID,
        *,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QueryEntityProperties: ...

    def profile(self, request: QueryProfile) -> QueryProfile: ...

    def start_run(self, request: QueryProfile) -> RunEnvelope: ...

    def get_run(self, run_id: UUID) -> RunEnvelope: ...

    def get_m1_artifact_assembly_bundle(self, run_id: UUID) -> M1ArtifactAssemblyBundle: ...

    def explain_fact(self, fact_id: UUID, version: int | None) -> CitationChain: ...

    def get_completed_citation_chain(
        self, citation_chain_id: str
    ) -> dict[str, object] | None: ...

    def evidence_content(
        self,
        fact_id: UUID,
        *,
        version_no: int,
        evidence_id: UUID,
    ) -> Response: ...

    def delta(self, request: QueryDelta) -> QueryDelta: ...

    def path(self, request: QueryPath) -> QueryPath: ...

    def screen(self, request: QueryScreen) -> QueryScreen: ...

    def ask(self, request: QueryAsk) -> QueryAsk: ...

    def search(
        self,
        query: str,
        *,
        limit: int,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QuerySearch: ...

    def neighborhood(
        self,
        entity_ref: UUID,
        *,
        depth: int,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QueryNeighborhood: ...

    def graph_evidence(self, evidence_id: UUID) -> dict[str, object] | None: ...

    def submit_research(self, names: list[str]) -> list[dict[str, str]]: ...

    def describe_snapshot(self, snapshot_id: str) -> dict[str, object]: ...


def create_app(ports: AcceptedKnowledgePorts) -> FastAPI:
    """Create an API whose behavior is supplied entirely through application ports."""
    app = FastAPI(title="NodeTrust API", version="0.1.0")
    register_profile_routes(app, ports)
    register_run_routes(app, ports)
    register_fact_routes(app, ports)
    register_delta_routes(app, ports)
    _mount_routes(app, create_path_router(path_port=ports))
    _mount_routes(app, create_query_screen_router(screen_port=ports))
    _mount_routes(app, create_ask_router(ask_port=ports))
    _mount_routes(app, create_predicates_router(port=ports))
    _mount_routes(app, create_entity_properties_router(port=ports))
    _mount_routes(app, create_search_router(port=ports))
    _mount_routes(app, create_neighborhood_router(port=ports))
    _mount_routes(app, create_research_router(port=ports))
    _mount_routes(app, create_audit_export_router(citation_chain_reader=ports))
    _mount_routes(app, create_corpus_snapshot_router(port=ports))
    return app


def _mount_routes(app: FastAPI, router: APIRouter) -> None:
    """Mount transport routes as concrete application routes.

    FastAPI's deferred router inclusion hides the route objects from the application's
    public route table in the pinned runtime.  These are already fully bound thin
    routes, so mounting them directly preserves their generated response models for
    both dispatch and the API's inspection surface.
    """

    app.router.routes.extend(router.routes)


def main() -> None:
    """Run the production API composition root."""

    from nodetrust_api.runtime import serve

    serve()


__all__ = ["AcceptedKnowledgePorts", "create_app", "main"]
