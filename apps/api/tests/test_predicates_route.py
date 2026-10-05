"""ADR-0064: the label registry is served as data, so it can be inspected and cannot drift."""

from __future__ import annotations

from importlib import import_module
from typing import Any, Protocol, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


class _CreateApp(Protocol):
    def __call__(self, ports: object) -> FastAPI: ...


def _predicate(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "predicate_id": "DIRECT_PARENT_OF",
        "category": "Parents",
        "display_label": "Direct parent of",
        "direction_verb": "is the direct parent of",
        "subject_types": ["Company"],
        "object_types": ["Company"],
        "symmetric": False,
        "required_qualifiers": ["percentage_unknown_reason"],
        "optional_qualifiers": [],
        "authority_ranking": ["registry", "filing"],
        "creation_bar": "single_authoritative",
        "retirement_bar": "positive_evidence_only",
        "propagates_exposure": "by_percentage",
        "taxonomy_version": "2026.09.1",
    }
    value.update(overrides)
    return value


class _Ports:
    def __init__(self, predicates: list[dict[str, object]]) -> None:
        self._predicates = predicates
        self.calls = 0

    def list_predicates(self) -> list[dict[str, object]]:
        self.calls += 1
        return self._predicates


def _client(predicates: list[dict[str, object]]) -> tuple[TestClient, _Ports]:
    module = import_module("nodetrust_api.main")
    create_app = getattr(module, "create_app", None)
    if not callable(create_app):
        pytest.fail("create_app(ports) is missing", pytrace=False)
    ports = _Ports(predicates)
    return TestClient(cast("_CreateApp", create_app)(ports)), ports


def test_predicates_route_serves_the_registry_as_ctr_003_instances() -> None:
    client, ports = _client([_predicate(), _predicate(
        predicate_id="DIRECTOR_OF",
        category="Leadership & Management",
        display_label="Director of",
        direction_verb="is a director of",
        subject_types=["Person"],
        required_qualifiers=[],
        propagates_exposure="not_at_all",
    )])
    response = client.get("/predicates")
    assert response.status_code == 200, response.text
    body = cast(dict[str, Any], response.json())
    predicates = cast(list[dict[str, Any]], body["predicates"])
    assert ports.calls == 1
    assert {p["predicate_id"] for p in predicates} == {"DIRECT_PARENT_OF", "DIRECTOR_OF"}
    labels = {p["predicate_id"]: p["display_label"] for p in predicates}
    assert labels["DIRECT_PARENT_OF"] == "Direct parent of"
    assert labels["DIRECTOR_OF"] == "Director of"


def test_predicates_route_output_validates_against_ctr_003() -> None:
    """The route may not invent a shape the contract does not describe."""

    import json
    from pathlib import Path

    import jsonschema

    schema_path = Path(__file__).resolve().parents[3] / "contracts/schema/predicate.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    client, _ = _client([_predicate()])
    body = cast(dict[str, Any], client.get("/predicates").json())
    for predicate in cast(list[object], body["predicates"]):
        jsonschema.Draft202012Validator(schema).validate(predicate)


def test_predicates_route_is_actually_mounted() -> None:
    """001 left create_watch_target_router defined but never mounted. Assert the mount."""

    client, _ = _client([_predicate()])
    paths = {route.path for route in client.app.router.routes if hasattr(route, "path")}  # type: ignore[attr-defined]
    assert "/predicates" in paths
