"""T474 red storage-port contract for completed CTR-034 CitationChain lookup."""

from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module
from typing import Any

import pytest

_CHAIN_ID = "11111111-1111-4111-8111-111111111111"


class _IndexedCitationChainStore:
    def __init__(self, record: Mapping[str, object] | None) -> None:
        self.record = record
        self.calls: list[str] = []

    def lookup_completed_citation_chain(self, citation_chain_id: str) -> Mapping[str, object] | None:
        self.calls.append(citation_chain_id)
        return self.record

    def scan_fact_versions(self) -> None:
        raise AssertionError("CTR-034 lookup must use its authoritative citation-chain index, never a fact scan")


def _reader(index: _IndexedCitationChainStore) -> Any:
    storage = import_module("nodetrust_storage")
    reader_type = getattr(storage, "CitationChainReadRepository", None)
    assert callable(reader_type), "T474 requires public CitationChainReadRepository(index=...)"
    return reader_type(index=index)


def _chain(*, status: str = "completed") -> dict[str, object]:
    return {
        "schema_version": "1.0.0",
        "citation_chain_id": _CHAIN_ID,
        "chain_digest": "a" * 64,
        "fact": {"fact_id": "22222222-2222-4222-8222-222222222222", "version_no": 3},
        "run": {"status": status},
    }


def test_chain_uuid_lookup_returns_exactly_one_completed_authoritative_chain_without_fact_scan() -> None:
    index = _IndexedCitationChainStore(_chain())
    result = _reader(index).get_completed_citation_chain(_CHAIN_ID)

    assert result == _chain()
    assert index.calls == [_CHAIN_ID]


def test_unknown_chain_is_none_but_incomplete_chain_is_not_publicly_readable() -> None:
    unknown = _IndexedCitationChainStore(None)
    assert _reader(unknown).get_completed_citation_chain(_CHAIN_ID) is None
    assert unknown.calls == [_CHAIN_ID]

    incomplete = _IndexedCitationChainStore(_chain(status="incomplete"))
    storage = import_module("nodetrust_storage")
    error_type = getattr(storage, "CitationChainNotCompletedError", None)
    assert isinstance(error_type, type), "T474 requires a distinct incomplete-chain public error"
    with pytest.raises(error_type):
        _reader(incomplete).get_completed_citation_chain(_CHAIN_ID)
    assert incomplete.calls == [_CHAIN_ID]
