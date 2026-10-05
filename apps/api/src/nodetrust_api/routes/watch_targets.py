"""Thin watch-target persistence transport for SCREEN follow-up work."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from fastapi import APIRouter


class WatchTargetStore(Protocol):
    """Retain unresolved targets for later bounded research."""

    def create(self, target: Mapping[str, object]) -> Mapping[str, object]: ...

    def list(self) -> Sequence[Mapping[str, object]]: ...


def create_watch_target_router(*, watch_target_store: WatchTargetStore) -> APIRouter:
    """Create/list opaque schema-bound targets without resolving an ambiguity."""

    router = APIRouter()

    @router.post("/watch-targets", status_code=201)
    def create(target: dict[str, object]) -> dict[str, object]:
        return dict(watch_target_store.create(target))

    @router.get("/watch-targets")
    def list_targets() -> dict[str, object]:
        return {"targets": [dict(target) for target in watch_target_store.list()]}

    return router
