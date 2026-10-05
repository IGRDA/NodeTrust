"""DELTA transport route."""

from datetime import datetime
from typing import Annotated, Literal, Protocol

from fastapi import FastAPI, Query
from nodetrust_contracts import QueryDelta


class DeltaPort(Protocol):
    """Explain supported changes over a caller-selected interval."""

    def delta(self, request: QueryDelta) -> QueryDelta: ...


def register_delta_routes(app: FastAPI, ports: DeltaPort) -> None:
    """Bind the generated DELTA contract to its HTTP route."""
    @app.get("/deltas/{entity_id}", response_model=QueryDelta)
    def get_delta(
        entity_id: str,
        from_: Annotated[datetime, Query(alias="from")],
        to: Annotated[datetime, Query(alias="to")],
        temporal_view: Literal["world", "belief"],
    ) -> QueryDelta:
        request = QueryDelta.model_validate(
            {
                "kind": "delta_request",
                "from": from_,
                "to": to,
                "temporal_view": temporal_view,
                "scope": {
                    "entity_refs": [entity_id],
                    "predicate_ids": [],
                    "jurisdictions": [],
                },
            }
        )
        return ports.delta(request)
