"""SCREEN and unresolved watch-target API contract for T187."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

import nodetrust_api
from fastapi.testclient import TestClient


def test_t187_generated_screen_returns_every_unresolved_row() -> None:
    rows = [
        {
            "row_id": "resolved-1",
            "entity_ref": "northwind",
            "resolution_state": "resolved",
            "unresolved": False,
        },
        {
            "row_id": "unresolved-1",
            "entity_ref": "unknown-supplier-a",
            "resolution_state": "unresolved",
            "unresolved": True,
        },
        {
            "row_id": "unresolved-2",
            "entity_ref": "unknown-supplier-b",
            "resolution_state": "unresolved",
            "unresolved": True,
        },
    ]
    client = _client(rows)

    response = client.post(
        "/screens",
        json={
            "entity_refs": ["northwind", "unknown-supplier-a", "unknown-supplier-b"],
            "as_of": "2026-09-09",
            "topics": ["sanctions"],
        },
    )

    assert response.status_code == 200
    payload = cast(Mapping[str, object], response.json())
    assert payload["rows"] == rows
    returned_rows = cast(Sequence[Mapping[str, object]], payload["rows"])
    assert [row["entity_ref"] for row in returned_rows] == [
        "northwind",
        "unknown-supplier-a",
        "unknown-supplier-b",
    ]
    assert [row["row_id"] for row in returned_rows if row["unresolved"]] == [
        "unresolved-1",
        "unresolved-2",
    ]


def test_t187_create_and_list_watch_target_preserves_an_unresolved_reference() -> None:
    client = _client([])
    target = {
        "watch_target_id": "watch-unknown-supplier",
        "entity_ref": "unknown-supplier-a",
        "resolution_state": "unresolved",
        "topics": ["sanctions"],
    }

    created = client.post("/watch-targets", json=target)
    listed = client.get("/watch-targets")

    assert created.status_code == 201
    assert created.json() == target
    assert listed.status_code == 200
    assert listed.json() == {"targets": [target]}


def _client(rows: Sequence[Mapping[str, object]]) -> TestClient:
    factory = getattr(nodetrust_api, "create_m6_screen_api", None)
    assert callable(factory), "T187 requires a public SCREEN/watch-target API factory"
    return TestClient(
        factory(
            screen_service=_ScreenService(rows),
            watch_target_store=_WatchTargetStore(),
        )
    )


class _ScreenService:
    def __init__(self, rows: Sequence[Mapping[str, object]]) -> None:
        self._rows = [dict(row) for row in rows]

    def screen(
        self,
        *,
        entity_refs: Sequence[str],
        as_of: str,
        topics: Sequence[str],
    ) -> list[dict[str, object]]:
        del entity_refs, as_of, topics
        return list(self._rows)


class _WatchTargetStore:
    def __init__(self) -> None:
        self._targets: list[dict[str, object]] = []

    def create(self, target: Mapping[str, object]) -> dict[str, object]:
        created = dict(target)
        self._targets.append(created)
        return created

    def list(self) -> list[dict[str, object]]:
        return list(self._targets)
