"""CTR-040 richness report transport (BEH-047): served, not composed at request time."""

from __future__ import annotations

from importlib import import_module
from typing import Any, Protocol, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


class _CreateApp(Protocol):
    def __call__(self, ports: object) -> FastAPI: ...


_SNAPSHOT_ID = "a" * 64


def _report(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "document_type": "richness_report",
        "schema_version": "1.0.0",
        "report_id": "37b307a2-ff22-431d-82b3-d5c43974747a",
        "snapshot_id": _SNAPSHOT_ID,
        "dataset_version": "corpus-snapshot:abcdef0123456789",
        "config_hash": "b" * 64,
        "generated_at": "2026-09-11T00:00:00Z",
        "metrics": [
            {
                "name": "entity_count",
                "value": 3,
                "unit": "entities",
                "tier": "T0",
                "quadrant": "②",
                "dimensions": {"family": "entity", "dataset_version": "x", "config_hash": "b" * 64},
            }
        ],
        "violations": [],
        "ratchet_comparison": None,
    }
    value.update(overrides)
    return value


class _Ports:
    def __init__(self, report: dict[str, object] | None = None, error: ValueError | None = None) -> None:
        self._report = report
        self._error = error
        self.calls: list[str] = []

    def describe_snapshot(self, snapshot_id: str) -> dict[str, object]:
        self.calls.append(snapshot_id)
        if self._error is not None:
            raise self._error
        assert self._report is not None
        return self._report


def _client(ports: _Ports) -> TestClient:
    module = import_module("nodetrust_api.main")
    create_app = getattr(module, "create_app", None)
    if not callable(create_app):
        pytest.fail("create_app(ports) is missing", pytrace=False)
    return TestClient(cast("_CreateApp", create_app)(ports))


def test_corpus_snapshot_route_serves_the_richness_report() -> None:
    ports = _Ports(report=_report())
    client = _client(ports)

    response = client.get(f"/corpus-snapshots/{_SNAPSHOT_ID}")

    assert response.status_code == 200, response.text
    body = cast(dict[str, Any], response.json())
    assert ports.calls == [_SNAPSHOT_ID]
    assert body["snapshot_id"] == _SNAPSHOT_ID
    assert body["metrics"][0]["name"] == "entity_count"


def test_corpus_snapshot_route_maps_unknown_snapshot_to_404() -> None:
    ports = _Ports(error=ValueError("snapshot not found"))
    client = _client(ports)

    response = client.get(f"/corpus-snapshots/{_SNAPSHOT_ID}")

    assert response.status_code == 404
    assert response.json()["detail"] == "snapshot not found"


def test_corpus_snapshot_route_is_actually_mounted() -> None:
    """001 left create_watch_target_router defined but never mounted. Assert the mount."""

    client = _client(_Ports(report=_report()))
    paths = {route.path for route in client.app.router.routes if hasattr(route, "path")}  # type: ignore[attr-defined]
    assert "/corpus-snapshots/{snapshot_id}" in paths
