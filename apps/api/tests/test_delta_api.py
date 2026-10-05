from __future__ import annotations

from importlib import import_module
from typing import Protocol, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

FROM = "2026-07-01T00:00:00Z"
TO = "2026-08-01T00:00:00Z"
ENTITY_ID = "entity-acme"
SOURCE_TRANSITION_ID = "3f8ad599-30df-4ec7-b6a1-d474bfa24175"
INTERPRETATION_TRANSITION_ID = "f6cf9297-31d7-4712-804b-3ee110cd4683"


class _CreateApp(Protocol):
    def __call__(self, ports: object) -> FastAPI: ...


class _DeltaModel(Protocol):
    def model_dump(
        self,
        *,
        mode: str = "python",
        by_alias: bool | None = None,
    ) -> dict[str, object]: ...


class _QueryDeltaFactory(Protocol):
    def model_validate(self, value: object) -> _DeltaModel: ...


class _DeltaPorts:
    def __init__(self, response: _DeltaModel) -> None:
        self.response = response
        self.requests: list[_DeltaModel] = []

    def delta(self, request: _DeltaModel) -> _DeltaModel:
        self.requests.append(request)
        return self.response


def _load_create_app() -> _CreateApp:
    try:
        module = import_module("nodetrust_api.main")
    except ModuleNotFoundError as exc:
        if exc.name not in {"nodetrust_api", "nodetrust_api.main"}:
            raise
        return lambda _ports: FastAPI()
    candidate = getattr(module, "create_app", None)
    if not callable(candidate):
        pytest.fail("T121 is missing create_app(ports)", pytrace=False)
    return cast("_CreateApp", candidate)


def _load_query_delta() -> _QueryDeltaFactory:
    module = import_module("nodetrust_contracts")
    candidate = getattr(module, "QueryDelta", None)
    if candidate is None:
        pytest.fail("CTR-020 is missing its generated QueryDelta contract", pytrace=False)
    return cast("_QueryDeltaFactory", candidate)


def _scope() -> dict[str, object]:
    return {
        "entity_refs": [ENTITY_ID],
        "predicate_ids": [],
        "jurisdictions": [],
    }


def _query(
    response: dict[str, object],
) -> tuple[TestClient, _DeltaPorts]:
    ports = _DeltaPorts(_load_query_delta().model_validate(response))
    app = _load_create_app()(ports)
    return TestClient(app), ports


def _get_delta(
    client: TestClient,
    *,
    temporal_view: str = "belief",
) -> Response:
    params: list[tuple[str, str | int | float | bool | None]] = [
        ("from", FROM),
        ("to", TO),
        ("temporal_view", temporal_view),
    ]
    return cast(Response, client.get(f"/deltas/{ENTITY_ID}", params=params))


def test_delta_preserves_source_and_interpretation_causes_with_exact_citations() -> None:
    result: dict[str, object] = {
        "kind": "delta_result",
        "from": FROM,
        "to": TO,
        "temporal_view": "belief",
        "scope": _scope(),
        "outcome": "changes",
        "changes": [
            {
                "change_id": SOURCE_TRANSITION_ID,
                "change_type": "created",
                "fact_before": None,
                "fact_after": {"fact_id": "fact-source", "version_no": 1},
                "cause": "new_evidence",
                "evidence_added": ["evidence-appointment"],
                "citations": [
                    {
                        "fact_id": "fact-source",
                        "evidence_id": "evidence-appointment",
                    }
                ],
                "detected_at": "2026-07-08T09:30:00Z",
                "effective_at": "2026-07-03",
                "effective_at_unknown_reason": None,
                "policy_version": "policy-1",
                "extractor_version": "extractor-1",
            },
            {
                "change_id": INTERPRETATION_TRANSITION_ID,
                "change_type": "superseded",
                "fact_before": {"fact_id": "fact-policy", "version_no": 1},
                "fact_after": {"fact_id": "fact-policy", "version_no": 2},
                "cause": "re_evaluation",
                "evidence_added": [],
                "citations": [
                    {
                        "fact_id": "fact-policy",
                        "evidence_id": "evidence-retained",
                    }
                ],
                "detected_at": "2026-07-12T11:00:00Z",
                "effective_at": "2026-06-01",
                "effective_at_unknown_reason": None,
                "policy_version": "policy-2",
                "extractor_version": "extractor-1",
            },
        ],
        "unknowns": [],
        "coverage": {
            "checked_source_ids": ["source-registry"],
            "overdue_source_ids": [],
            "unresolved": [],
        },
    }
    client, ports = _query(result)

    response = _get_delta(client)

    assert response.status_code == 200
    assert response.json() == result
    returned_changes = response.json()["changes"]
    assert [change["change_id"] for change in returned_changes] == [
        SOURCE_TRANSITION_ID,
        INTERPRETATION_TRANSITION_ID,
    ]
    assert [change["effective_at"] for change in returned_changes] == [
        "2026-07-03",
        "2026-06-01",
    ]
    assert len(ports.requests) == 1
    assert ports.requests[0].model_dump(mode="json", by_alias=True) == {
        "kind": "delta_request",
        "from": FROM,
        "to": TO,
        "temporal_view": "belief",
        "scope": _scope(),
    }


def test_delta_keeps_unknown_world_time_distinct_from_detection_time() -> None:
    result: dict[str, object] = {
        "kind": "delta_result",
        "from": FROM,
        "to": TO,
        "temporal_view": "world",
        "scope": _scope(),
        "outcome": "changes",
        "changes": [
            {
                "change_id": "change-undated",
                "change_type": "created",
                "fact_before": None,
                "fact_after": {"fact_id": "fact-undated", "version_no": 1},
                "cause": "new_evidence",
                "evidence_added": ["evidence-undated"],
                "citations": [
                    {
                        "fact_id": "fact-undated",
                        "evidence_id": "evidence-undated",
                    }
                ],
                "detected_at": "2026-07-19T14:15:00Z",
                "effective_at": None,
                "effective_at_unknown_reason": "source does not disclose an effective date",
                "policy_version": "policy-2",
                "extractor_version": "extractor-1",
            }
        ],
        "unknowns": [
            {
                "path": "/changes/change-undated/effective_at",
                "reason": "source does not disclose an effective date",
            }
        ],
        "coverage": {
            "checked_source_ids": ["source-undated"],
            "overdue_source_ids": ["source-filings"],
            "unresolved": [],
        },
    }
    client, _ = _query(result)

    response = _get_delta(client, temporal_view="world")

    assert response.status_code == 200
    change = response.json()["changes"][0]
    assert change["effective_at"] is None
    assert change["effective_at_unknown_reason"] == ("source does not disclose an effective date")
    assert change["detected_at"] == "2026-07-19T14:15:00Z"
    assert response.json()["coverage"] == result["coverage"]
    assert response.json()["unknowns"] == result["unknowns"]


def test_delta_returns_explicit_no_supported_change_with_open_world_coverage() -> None:
    result: dict[str, object] = {
        "kind": "delta_result",
        "from": FROM,
        "to": TO,
        "temporal_view": "belief",
        "scope": _scope(),
        "outcome": "no_supported_change",
        "changes": [],
        "unknowns": [
            {
                "path": "/coverage/overdue_source_ids/0",
                "reason": "source was not checked during the requested interval",
            }
        ],
        "coverage": {
            "checked_source_ids": ["source-registry"],
            "overdue_source_ids": ["source-filings"],
            "unresolved": [
                {
                    "subject_ref": ENTITY_ID,
                    "reason": "one source remains unchecked",
                }
            ],
        },
    }
    client, _ = _query(result)

    response = _get_delta(client)

    assert response.status_code == 200
    assert response.json() == result
    assert response.json()["outcome"] == "no_supported_change"
    assert response.json()["changes"] == []
    assert response.json()["coverage"]["overdue_source_ids"] == ["source-filings"]


@pytest.mark.parametrize(
    ("missing_name", "params"),
    [
        ("from", [("to", TO), ("temporal_view", "belief")]),
        ("to", [("from", FROM), ("temporal_view", "belief")]),
        ("temporal_view", [("from", FROM), ("to", TO)]),
    ],
)
def test_delta_rejects_a_missing_temporal_selector_before_querying(
    missing_name: str,
    params: list[tuple[str, str]],
) -> None:
    result: dict[str, object] = {
        "kind": "delta_result",
        "from": FROM,
        "to": TO,
        "temporal_view": "belief",
        "scope": _scope(),
        "outcome": "no_supported_change",
        "changes": [],
        "unknowns": [],
        "coverage": {
            "checked_source_ids": ["source-registry"],
            "overdue_source_ids": [],
            "unresolved": [],
        },
    }
    client, ports = _query(result)

    response = client.get(f"/deltas/{ENTITY_ID}", params=dict(params))

    assert response.status_code == 422, missing_name
    assert ports.requests == []


def test_delta_endpoint_uses_the_generated_contract_at_the_port_boundary() -> None:
    result: dict[str, object] = {
        "kind": "delta_result",
        "from": FROM,
        "to": TO,
        "temporal_view": "belief",
        "scope": _scope(),
        "outcome": "no_supported_change",
        "changes": [],
        "unknowns": [],
        "coverage": {
            "checked_source_ids": ["source-registry"],
            "overdue_source_ids": [],
            "unresolved": [],
        },
    }
    client, ports = _query(result)

    response = _get_delta(client)

    assert response.status_code == 200
    assert len(ports.requests) == 1
    request_type = type(ports.requests[0])
    assert request_type.__name__ == "QueryDelta"
    assert request_type.__module__ == "nodetrust_contracts"
