"""CTR-019 red contract for SCREEN request, row, and result wire values."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import cast

import pytest

_ROOT = Path(__file__).resolve().parents[4]
_SCHEMA = _ROOT / "contracts" / "schema" / "query_screen.schema.json"
_SCHEMA_ID = "https://nodetrust.local/schema/query_screen.schema.json"
_CITATION_ID = "https://nodetrust.local/schema/citation_chain.schema.json"


def _schema() -> Mapping[str, object]:
    if not _SCHEMA.is_file():
        pytest.skip("CTR-019 row-level contract assertions await query_screen.schema.json")
    value = json.loads(_SCHEMA.read_text(encoding="utf-8"))
    assert isinstance(value, Mapping)
    return cast(Mapping[str, object], value)


def _values(node: object) -> set[str]:
    if isinstance(node, Mapping):
        mapping_values = {item for item in node.values() if isinstance(item, str)}
        for item in node.values():
            mapping_values.update(_values(item))
        return mapping_values
    if isinstance(node, Iterable) and not isinstance(node, (str, bytes)):
        iterable_values: set[str] = set()
        for item in node:
            iterable_values.update(_values(item))
        return iterable_values
    return set()


def _names(node: object) -> set[str]:
    if not isinstance(node, Mapping):
        return set()
    output: set[str] = set()
    properties = node.get("properties")
    if isinstance(properties, Mapping):
        output.update(key for key in properties if isinstance(key, str))
    for item in node.values():
        output.update(_names(item))
    return output


def test_ctr_019_schema_exists_as_the_only_screen_type_source() -> None:
    assert _SCHEMA.is_file(), "CTR-019 requires contracts/schema/query_screen.schema.json"


def test_screen_has_closed_request_row_and_result_variants() -> None:
    schema = _schema()
    assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
    assert schema.get("$id") == _SCHEMA_ID
    assert schema.get("additionalProperties") is False
    assert {"SCREEN_REQUEST", "SCREEN_RESULT"}.issubset(_values(schema))
    assert {"entity_refs", "as_of", "topics", "rows"}.issubset(_names(schema))


def test_screen_rows_preserve_input_normalization_and_duplicate_outcomes() -> None:
    names = _names(_schema())
    values = _values(_schema())
    assert {"input", "normalized_input", "duplicate_of", "outcome"}.issubset(names)
    assert {"resolved", "unresolved", "duplicate", "malformed"}.issubset(values)


def test_screen_rows_have_priority_exposure_coverage_and_citations() -> None:
    schema = _schema()
    names = _names(schema)
    assert {"priority", "exposure", "coverage", "citations"}.issubset(names)
    assert any(value.startswith(_CITATION_ID) for value in _values(schema)), (
        "CTR-019 citations must reference CTR-034 CitationChain rather than free-form support"
    )
