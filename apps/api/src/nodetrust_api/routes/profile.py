"""PROFILE transport route."""

from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from fastapi import FastAPI
from nodetrust_contracts import QueryProfile


class ProfilePort(Protocol):
    """Read accepted knowledge for an entity at a world time."""

    def profile(self, request: QueryProfile) -> QueryProfile: ...


def register_profile_routes(app: FastAPI, ports: ProfilePort) -> None:
    """Bind the PROFILE application port to HTTP."""
    @app.get("/profiles/{entity_id}", response_model=QueryProfile)
    def get_profile(entity_id: UUID, as_of: datetime | None = None) -> QueryProfile:
        # The client has a legitimate no-`as_of` branch meaning "as of now"; requiring the
        # parameter made that branch a guaranteed 422.
        resolved = as_of or datetime.now(UTC)
        request = QueryProfile.model_validate(
            {
                "document_type": "PROFILE_REQUEST",
                "schema_version": "1.0.0",
                "entity_ref": str(entity_id),
                "as_of": resolved,
            }
        )
        return ports.profile(request)

    @app.get("/profile/{entity_id}", response_model=QueryProfile, include_in_schema=False)
    def get_profile_compatibility(entity_id: UUID, as_of: datetime) -> QueryProfile:
        """Keep the singular browser route alongside the established plural API route."""

        return get_profile(entity_id, as_of)
