"""CTR-021 red contract for ASK grounded answers and explicit abstention."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import cast

import pytest

_ROOT = Path(__file__).resolve().parents[4]
_SCHEMA = _ROOT / "contracts" / "schema" / "query_ask.schema.json"
_SCHEMA_ID = "https://nodetrust.local/schema/query_ask.schema.json"
_CITATION_ID = "https://nodetrust.local/schema/citation_chain.schema.json"


def _schema() -> Mapping[str, object]:
    if not _SCHEMA.is_file():
        pytest.skip("CTR-021 assertion-level checks await query_ask.schema.json")
    value = json.loads(_SCHEMA.read_text(encoding="utf-8"))
    assert isinstance(value, Mapping)
    return cast(Mapping[str, object], value)


def _values(node: object) -> set[str]:
    if isinstance(node, Mapping):
        mapping_values = {value for value in node.values() if isinstance(value, str)}
        for value in node.values():
            mapping_values.update(_values(value))
        return mapping_values
    if isinstance(node, Iterable) and not isinstance(node, (str, bytes)):
        iterable_values: set[str] = set()
        for value in node:
            iterable_values.update(_values(value))
        return iterable_values
    return set()


def _names(node: object) -> set[str]:
    if not isinstance(node, Mapping):
        return set()
    result: set[str] = set()
    properties = node.get("properties")
    if isinstance(properties, Mapping):
        result.update(key for key in properties if isinstance(key, str))
    for value in node.values():
        result.update(_names(value))
    return result


def test_ctr_021_schema_exists_as_the_only_ask_type_source() -> None:
    assert _SCHEMA.is_file(), "CTR-021 requires contracts/schema/query_ask.schema.json"


def test_ask_is_a_closed_request_result_union_with_temporal_question_scope() -> None:
    schema = _schema()
    assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
    assert schema.get("$id") == _SCHEMA_ID
    assert schema.get("additionalProperties") is False
    assert {"ASK_REQUEST", "ASK_RESULT"}.issubset(_values(schema))
    assert {"question", "as_of", "scope"}.issubset(_names(schema))


def test_ask_assertions_are_grounded_by_fact_evidence_and_citation_chain() -> None:
    schema = _schema()
    names = _names(schema)
    assert {"assertions", "fact_ids", "evidence_ids", "citations"}.issubset(names)
    assert any(value.startswith(_CITATION_ID) for value in _values(schema)), (
        "CTR-021 citations must use the closed CTR-034 CitationChain contract"
    )


def test_ask_abstention_exposes_missing_knowledge_and_follow_up_without_an_answer() -> None:
    names = _names(_schema())
    values = _values(_schema())
    assert {"outcome", "abstention_reason", "missing_knowledge", "follow_up"}.issubset(names)
    assert "abstain" in values
