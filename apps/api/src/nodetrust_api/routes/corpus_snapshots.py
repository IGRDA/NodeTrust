"""CTR-040 richness report transport (BEH-047).

A snapshot is closed once, by `commit_corpus_snapshot`, over a fixed set of retained
document versions. Serving it here — rather than composing the panel from live tables —
keeps the report reproducible: the same `snapshot_id` always names the same closed
inventory, so re-running `nodetrust data report` against it can never move.
"""

from typing import Protocol

from fastapi import APIRouter, HTTPException
from nodetrust_contracts import RichnessReport


class CorpusSnapshotPort(Protocol):
    def describe_snapshot(self, snapshot_id: str) -> dict[str, object]: ...


def create_corpus_snapshot_router(port: CorpusSnapshotPort) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/corpus-snapshots/{snapshot_id}",
        response_model=RichnessReport,
    )
    def corpus_snapshot(snapshot_id: str) -> RichnessReport:
        try:
            report = port.describe_snapshot(snapshot_id)
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        return RichnessReport.model_validate(report)

    return router
