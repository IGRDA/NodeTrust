"""PATH transport route over the generated CTR-018 contract."""

from __future__ import annotations

from typing import Protocol

from fastapi import APIRouter
from nodetrust_contracts import QueryPath


class PathPort(Protocol):
    """Find a cited, time-scoped relationship path in accepted knowledge."""

    def path(self, request: QueryPath) -> QueryPath: ...


def create_path_router(*, path_port: PathPort) -> APIRouter:
    """Create the standalone PATH router used by the application composition root."""

    router = APIRouter()

    @router.post("/paths", response_model=QueryPath)
    def find_path(request: QueryPath) -> QueryPath:
        return path_port.path(request)

    @router.get("/path", response_model=QueryPath)
    def get_path(
        source_entity_ref: str,
        target_entity_ref: str,
        as_of: str,
        temporal_view: str = "world",
    ) -> QueryPath:
        """Offer the read-only query form used by the web route."""

        return path_port.path(
            QueryPath.model_validate(
                {
                    "document_type": "PATH_REQUEST",
                    "schema_version": "1.0.0",
                    "source_entity_ref": source_entity_ref,
                    "target_entity_ref": target_entity_ref,
                    "as_of": as_of,
                    "temporal_view": temporal_view,
                }
            )
        )

    return router
