"""CTR-003 predicate registry transport (ADR-0064).

The registry is served as data so that every relationship label the product renders is
inspectable, and so no client has to compose one from a predicate id (INV-106).
"""

from typing import Protocol

from fastapi import APIRouter
from nodetrust_contracts import PredicateDefinition
from pydantic import BaseModel


class PredicateRegistryPort(Protocol):
    def list_predicates(self) -> list[dict[str, object]]: ...


class PredicateRegistryResponse(BaseModel):
    """A closed envelope around the registered predicates."""

    predicates: list[PredicateDefinition]


def create_predicates_router(port: PredicateRegistryPort) -> APIRouter:
    router = APIRouter()

    # CTR-003 optionals are absent, not null: emitting `"temporal": null` would be an
    # instance the contract rejects.
    @router.get(
        "/predicates",
        response_model=PredicateRegistryResponse,
        response_model_exclude_none=True,
    )
    def predicates() -> PredicateRegistryResponse:
        return PredicateRegistryResponse.model_validate({"predicates": port.list_predicates()})

    return router
