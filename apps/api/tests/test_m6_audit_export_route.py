"""T473 red composition contract for CLI audit export over completed CTR-034 chains."""

from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module

from fastapi import FastAPI
from fastapi.testclient import TestClient

_CHAIN_ID = "11111111-1111-4111-8111-111111111111"


class _CitationChainReader:
    def __init__(self, value: Mapping[str, object] | None) -> None:
        self.value = value
        self.calls: list[str] = []

    def get_completed_citation_chain(self, citation_chain_id: str) -> Mapping[str, object] | None:
        self.calls.append(citation_chain_id)
        return self.value


def _app(reader: _CitationChainReader) -> FastAPI:
    api = import_module("nodetrust_api")
    factory = getattr(api, "create_audit_export_router", None)
    assert callable(factory), (
        "T473 requires public create_audit_export_router with a completed CitationChain reader"
    )
    app = FastAPI()
    app.include_router(factory(citation_chain_reader=reader))
    return app


def _chain(*, status: str = "completed") -> dict[str, object]:
    return {
        "schema_version": "1.0.0",
        "citation_chain_id": _CHAIN_ID,
        "chain_digest": "a" * 64,
        "assertion": {"fact_id": "22222222-2222-4222-8222-222222222222", "fact_version_no": 3},
        "fact": {"fact_id": "22222222-2222-4222-8222-222222222222", "version_no": 3},
        "run": {"status": status},
    }


def test_audit_export_reads_exactly_one_completed_chain_by_chain_id_and_preserves_fact_version() -> None:
    reader = _CitationChainReader(_chain())
    app = _app(reader)
    client = TestClient(app)

    response = client.get(f"/citation-chains/{_CHAIN_ID}/audit-export")

    assert response.status_code == 200
    assert response.json()["citation_chain_id"] == _CHAIN_ID
    assert response.json()["fact"] == _chain()["fact"]
    assert reader.calls == [_CHAIN_ID]
    fallback = client.get(
        "/facts/22222222-2222-4222-8222-222222222222/versions/3/audit-export"
    )
    assert fallback.status_code == 404
    assert reader.calls == [_CHAIN_ID]


def test_unknown_or_incomplete_chain_is_rejected_after_one_reader_call_without_fallback() -> None:
    for value, expected_status in ((None, 404), (_chain(status="incomplete"), 409)):
        reader = _CitationChainReader(value)
        response = TestClient(_app(reader)).get(f"/citation-chains/{_CHAIN_ID}/audit-export")
        assert response.status_code == expected_status
        assert reader.calls == [_CHAIN_ID]
