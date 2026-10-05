"""T038 acceptance for thin temporal workspace and research-status HTTP routes."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi.testclient import TestClient
from nodetrust_api.main import create_app
from nodetrust_api.runtime import PostgresAcceptedKnowledgePorts
from nodetrust_contracts import (
    QueryEntityProperties,
    QueryNeighborhood,
    QuerySearch,
    RunEnvelope,
)

ENTITY_ID = uuid5(NAMESPACE_URL, "T038 temporal entity")
EVIDENCE_ID = uuid5(NAMESPACE_URL, "T038 entity label evidence")
WORLD_AS_OF_TEXT = "2025-06-01T12:15:00+02:00"
BELIEF_AS_OF_TEXT = "2026-09-11T09:30:00+00:00"
WORLD_AS_OF = datetime.fromisoformat(WORLD_AS_OF_TEXT)
BELIEF_AS_OF = datetime.fromisoformat(BELIEF_AS_OF_TEXT)
RESEARCH_NAME = "Example Holdings plc"


@dataclass(slots=True)
class _TemporalPorts:
    calls: list[tuple[object, ...]] = field(default_factory=list)

    def search(
        self,
        query: str,
        *,
        limit: int,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QuerySearch:
        self.calls.append(("search", query, limit, world_as_of, belief_as_of))
        return QuerySearch.model_validate(
            {
                "document_type": "SEARCH_RESULT",
                "schema_version": "1.1.0",
                "as_of": belief_as_of,
                "outcome": "no_match",
                "matches": [],
                "kind_counts": {},
            }
        )

    def neighborhood(
        self,
        entity_ref: UUID,
        *,
        depth: int,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QueryNeighborhood:
        self.calls.append(("neighborhood", entity_ref, depth, world_as_of, belief_as_of))
        return QueryNeighborhood.model_validate(
            {
                "document_type": "NEIGHBORHOOD_RESULT",
                "schema_version": "1.1.0",
                "entity_ref": str(entity_ref),
                "as_of": belief_as_of,
                "depth": depth,
                "temporal_view": "belief",
                "nodes": [],
                "edges": [],
                "truncated": False,
            }
        )

    def entity_properties(
        self,
        entity_ref: UUID,
        *,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QueryEntityProperties:
        self.calls.append(("entity_properties", entity_ref, world_as_of, belief_as_of))
        return QueryEntityProperties.model_validate(
            {
                "document_type": "ENTITY_PROPERTIES_RESULT",
                "schema_version": "1.0.0",
                "entity_ref": str(entity_ref),
                "as_of": belief_as_of,
                "entity": {
                    "entity_ref": str(entity_ref),
                    "entity_type": "Company",
                    "identity_state": "resolved",
                    "label": "Example Holdings plc",
                    "label_evidence_id": str(EVIDENCE_ID),
                    "jurisdiction": "GB",
                    "designation_status": "none",
                },
                "properties": [],
                "connection_groups": [],
                "designations": [],
                "unresolved_candidates": [],
                "citations": [],
                "history": [],
            }
        )


@dataclass(slots=True)
class _Mailbox:
    payloads: list[dict[str, object]] = field(default_factory=list)
    calls: list[dict[str, object]] = field(default_factory=list)

    @property
    def run_id(self) -> UUID | None:
        if not self.payloads:
            return None
        candidate = self.payloads[-1].get("run_id")
        try:
            return UUID(cast(str, candidate))
        except (TypeError, ValueError):
            return None

    def publish(
        self,
        *,
        message_type: str,
        payload: bytes,
        producer_id: str,
        target_actor: str,
        entity_id: str,
        ordering_key: str,
    ) -> object:
        decoded = json.loads(payload)
        assert isinstance(decoded, dict)
        self.payloads.append(cast(dict[str, object], decoded))
        self.calls.append(
            {
                "message_type": message_type,
                "producer_id": producer_id,
                "target_actor": target_actor,
                "entity_id": entity_id,
                "ordering_key": ordering_key,
            }
        )
        return object()


@dataclass(slots=True)
class _TerminalStorage:
    mailbox: _Mailbox
    run_reads: list[UUID] = field(default_factory=list)

    def get_completed_run_envelope(self, run_id: UUID) -> RunEnvelope | None:
        self.run_reads.append(run_id)
        if run_id != self.mailbox.run_id:
            return None
        return _terminal_run(run_id)


@dataclass(slots=True)
class _NoActiveRuns:
    run_reads: list[UUID] = field(default_factory=list)

    def get_run(self, run_id: UUID) -> None:
        self.run_reads.append(run_id)
        return None


def _terminal_run(run_id: UUID) -> RunEnvelope:
    return RunEnvelope.model_validate(
        {
            "schema_version": "1.0.0",
            "run_id": str(run_id),
            "attempt_number": 1,
            "predecessor_run_id": None,
            "config_hash": "a" * 64,
            "code_commit": "b" * 40,
            "execution": {"mode": "synthetic"},
            "state": {
                "state": "failed",
                "failures": [
                    {
                        "category": "source_refused",
                        "code": "SOURCE_NOT_FOUND",
                        "stage": "research",
                        "detail": "No approved source matched this company name.",
                        "retryable": False,
                        "coverage_impact": {"failed": 1, "unresolved": 0},
                        "next_options": [
                            {
                                "action": "investigate_source",
                                "description": "Check another approved source.",
                                "requires_authorization": False,
                            }
                        ],
                    }
                ],
            },
            "semantic_projection": None,
            "source_snapshot": {
                "snapshot_id": "t038-research-request",
                "digest_algorithm": "sha256",
                "digest": "c" * 64,
            },
            "recording_sets": {
                "source": {
                    "recording_set_id": "t038-source-none",
                    "digest_algorithm": "sha256",
                    "digest": "d" * 64,
                    "recording_count": 0,
                },
                "model": {
                    "recording_set_id": "t038-model-none",
                    "digest_algorithm": "sha256",
                    "digest": "e" * 64,
                    "recording_count": 0,
                },
            },
            "coverage": {
                "status": "incomplete",
                "scope_total": 1,
                "checked": 0,
                "failed": 1,
                "unresolved": 0,
                "open_questions": [],
            },
            "budget": {
                "limits": {
                    "max_tokens_in": 1,
                    "max_tokens_out": 1,
                    "max_cost_usd": 1,
                    "max_tool_calls": 1,
                    "max_wall_seconds": 1,
                    "max_fetches_per_source": 1,
                },
                "usage": {
                    "tokens_in": 0,
                    "tokens_out": 0,
                    "cost_usd": 0,
                    "tool_calls": 0,
                    "wall_seconds": 0,
                    "peak_fetches_per_source": 0,
                },
                "status": "within_budget",
                "exhausted_dimensions": [],
            },
            "artifacts": [],
            "telemetry": {
                "trace_id": "f" * 32,
                "provider_request_ids": [],
                "measured_cost_usd": 0,
                "measured_latency_ms": 1,
            },
            "started_at": "2026-09-11T09:00:00Z",
            "finished_at": "2026-09-11T09:00:01Z",
            "recorded_from": "2026-09-11T09:00:00Z",
            "recorded_to": "2026-09-11T09:00:01Z",
        }
    )


def test_workspace_routes_propagate_both_clocks_without_collapsing_them() -> None:
    ports = _TemporalPorts()
    parameters = {
        "world_as_of": WORLD_AS_OF_TEXT,
        "belief_as_of": BELIEF_AS_OF_TEXT,
    }
    with TestClient(
        create_app(cast(Any, ports)),
        raise_server_exceptions=False,
    ) as client:
        search = client.get(
            "/search",
            params={"q": "Example", "limit": 7, **parameters},
        )
        neighborhood = client.get(
            f"/neighborhood/{ENTITY_ID}",
            params={"depth": 2, **parameters},
        )
        properties = client.get(
            f"/entities/{ENTITY_ID}/properties",
            params=parameters,
        )
        missing_belief = client.get(
            "/search",
            params={"q": "Example", "world_as_of": WORLD_AS_OF_TEXT},
        )
        missing_world = client.get(
            f"/neighborhood/{ENTITY_ID}",
            params={"depth": 2, "belief_as_of": BELIEF_AS_OF_TEXT},
        )
        missing_both = client.get(f"/entities/{ENTITY_ID}/properties")

    assert [search.status_code, neighborhood.status_code, properties.status_code] == [
        200,
        200,
        200,
    ]
    assert [missing_belief.status_code, missing_world.status_code, missing_both.status_code] == [
        422,
        422,
        422,
    ]
    assert ports.calls == [
        ("search", "Example", 7, WORLD_AS_OF, BELIEF_AS_OF),
        ("neighborhood", ENTITY_ID, 2, WORLD_AS_OF, BELIEF_AS_OF),
        ("entity_properties", ENTITY_ID, WORLD_AS_OF, BELIEF_AS_OF),
    ]


def test_research_returns_one_closed_run_identity_and_terminal_poll_is_stable() -> None:
    mailbox = _Mailbox()
    storage = _TerminalStorage(mailbox)
    active_runs = _NoActiveRuns()
    adapter = PostgresAcceptedKnowledgePorts(
        storage_read_port=cast(Any, storage),
        run_submission_port=cast(Any, active_runs),
        mvp_mailbox=cast(Any, mailbox),
    )

    with TestClient(create_app(adapter), raise_server_exceptions=False) as client:
        submitted = client.post("/research", json={"names": [f"  {RESEARCH_NAME}  "]})

        assert submitted.status_code == 200, submitted.text
        body = cast(dict[str, Any], submitted.json())
        outcomes = cast(list[dict[str, object]], body.get("outcomes"))
        assert len(outcomes) == 1
        outcome = outcomes[0]
        assert set(outcome) == {"name", "outcome", "run_id"}, (
            "each research outcome must be closed and carry its pollable run identity"
        )
        assert outcome["name"] == RESEARCH_NAME
        assert outcome["outcome"] == "queued"
        run_id = UUID(cast(str, outcome["run_id"]))

        first_poll = client.get(f"/runs/{run_id}")
        second_poll = client.get(f"/runs/{run_id}")

    assert mailbox.payloads == [{"name": RESEARCH_NAME, "run_id": str(run_id)}]
    assert len(mailbox.calls) == 1
    assert first_poll.status_code == 200, first_poll.text
    assert second_poll.status_code == 200, second_poll.text
    assert first_poll.json() == second_poll.json()
    terminal = RunEnvelope.model_validate(first_poll.json())
    assert terminal.run_id == run_id
    assert terminal.state.state == "failed"
    assert storage.run_reads == [run_id, run_id]
    assert active_runs.run_reads == []
