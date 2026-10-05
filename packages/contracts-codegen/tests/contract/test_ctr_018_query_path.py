"""CTR-018 red contract for the closed PATH request/result boundary."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import cast

import pytest

_ROOT = Path(__file__).resolve().parents[4]
_SCHEMA_PATH = _ROOT / "contracts" / "schema" / "query_path.schema.json"
_SCHEMA_ID = "https://nodetrust.local/schema/query_path.schema.json"
_CITATION_ID = "https://nodetrust.local/schema/citation_chain.schema.json"


def _schema() -> Mapping[str, object]:
    if not _SCHEMA_PATH.is_file():
        pytest.skip("CTR-018 request/result assertions await query_path.schema.json")
    loaded = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(loaded, Mapping)
    return cast(Mapping[str, object], loaded)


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


def _property_names(node: object) -> set[str]:
    if not isinstance(node, Mapping):
        return set()
    result: set[str] = set()
    properties = node.get("properties")
    if isinstance(properties, Mapping):
        result.update(key for key in properties if isinstance(key, str))
    for value in node.values():
        result.update(_property_names(value))
    return result


def test_ctr_018_schema_exists_as_the_registered_path_type_source() -> None:
    assert _SCHEMA_PATH.is_file(), (
        "CTR-018 requires contracts/schema/query_path.schema.json before PATH can cross an API or CLI boundary"
    )


def test_path_request_and_result_are_a_closed_temporal_union() -> None:
    schema = _schema()
    assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
    assert schema.get("$id") == _SCHEMA_ID
    assert schema.get("additionalProperties") is False
    values = _values(schema)
    assert {"PATH_REQUEST", "PATH_RESULT", "world", "belief"}.issubset(values)
    assert {"source_entity_ref", "target_entity_ref", "as_of", "temporal_view"}.issubset(
        _property_names(schema)
    )


def test_path_result_requires_ordered_hops_and_explicit_weakest_hop() -> None:
    names = _property_names(_schema())
    assert {"ordered_hops", "weakest_hop", "predicate", "direction", "valid_from", "valid_to"}.issubset(names)


def test_path_result_represents_ambiguity_and_cycle_without_inventing_a_path() -> None:
    values = _values(_schema())
    assert {"ambiguous", "cycle_detected"}.issubset(values)
    names = _property_names(_schema())
    assert {"outcome", "ambiguities", "cycle"}.issubset(names)


def test_every_path_hop_cites_the_closed_citation_chain_contract() -> None:
    values = _values(_schema())
    assert any(value.startswith(_CITATION_ID) for value in values), (
        "CTR-018 ordered hops must reference CTR-034 CitationChain rather than free-form citations"
    )
