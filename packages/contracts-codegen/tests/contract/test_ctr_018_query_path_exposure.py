"""CTR-018 red contract for interval-safe exposure on PATH results."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

_ROOT = Path(__file__).resolve().parents[4]
_SCHEMA_PATH = _ROOT / "contracts" / "schema" / "query_path.schema.json"
_CITATION_ID = "https://nodetrust.local/schema/citation_chain.schema.json"


def _schema() -> Mapping[str, object]:
    loaded = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(loaded, Mapping)
    return cast(Mapping[str, object], loaded)


def _mapping(value: object, *, name: str) -> Mapping[str, object]:
    assert isinstance(value, Mapping), f"CTR-018 {name} must be an object schema"
    return cast(Mapping[str, object], value)


def _properties(schema: Mapping[str, object], *, name: str) -> Mapping[str, object]:
    return _mapping(schema.get("properties"), name=f"{name}.properties")


def _required(schema: Mapping[str, object], *, name: str) -> set[str]:
    required = schema.get("required")
    assert isinstance(required, list), f"CTR-018 {name}.required must be a list"
    assert all(isinstance(field, str) for field in required)
    return set(cast(list[str], required))


def _result_schema(schema: Mapping[str, object]) -> Mapping[str, object]:
    definitions = _mapping(schema.get("$defs"), name="$defs")
    return _mapping(definitions.get("result"), name="$defs.result")


def _exposure_schema(schema: Mapping[str, object]) -> Mapping[str, object]:
    definitions = _mapping(schema.get("$defs"), name="$defs")
    return _mapping(definitions.get("exposure_derivation"), name="$defs.exposure_derivation")


def test_path_result_requires_a_closed_interval_safe_exposure_derivation() -> None:
    """A PATH_RESULT carries ranges, never a guessed single exposure value."""
    schema = _schema()
    result = _result_schema(schema)
    result_properties = _properties(result, name="$defs.result")

    assert "exposure_derivation" in _required(result, name="$defs.result")
    exposure_ref = _mapping(
        result_properties.get("exposure_derivation"), name="$defs.result.exposure_derivation"
    )
    assert exposure_ref.get("$ref") == "#/$defs/exposure_derivation"

    exposure = _exposure_schema(schema)
    assert exposure.get("type") == "object"
    assert exposure.get("additionalProperties") is False
    assert {"lower", "upper", "status", "contributing_hop_refs"}.issubset(
        _required(exposure, name="$defs.exposure_derivation")
    )

    properties = _properties(exposure, name="$defs.exposure_derivation")
    for bound in ("lower", "upper"):
        bound_schema = _mapping(properties.get(bound), name=f"$defs.exposure_derivation.{bound}")
        assert bound_schema.get("type") == "number"
        assert bound_schema.get("minimum") == 0
        assert bound_schema.get("maximum") == 1

    status_schema = _mapping(properties.get("status"), name="$defs.exposure_derivation.status")
    statuses = status_schema.get("enum")
    assert isinstance(statuses, list)
    assert {"determinate", "indeterminate"}.issubset(set(statuses))

    hop_refs = _mapping(
        properties.get("contributing_hop_refs"), name="$defs.exposure_derivation.contributing_hop_refs"
    )
    assert hop_refs.get("type") == "array"
    hop_ref_item = _mapping(hop_refs.get("items"), name="$defs.exposure_derivation.contributing_hop_refs.items")
    assert hop_ref_item.get("type") == "integer"
    assert hop_ref_item.get("minimum") == 0


def test_indeterminate_exposure_requires_a_nonblank_reason() -> None:
    """Unknown bounds remain visible rather than being presented as zero certainty."""
    exposure = _exposure_schema(_schema())
    properties = _properties(exposure, name="$defs.exposure_derivation")
    assert "reason" in properties

    all_of = exposure.get("allOf")
    assert isinstance(all_of, list), "CTR-018 must condition reason on indeterminate exposure"
    for branch in all_of:
        branch_mapping = _mapping(branch, name="$defs.exposure_derivation.allOf item")
        condition = _mapping(branch_mapping.get("if"), name="indeterminate condition")
        condition_properties = _properties(condition, name="indeterminate condition")
        status = _mapping(condition_properties.get("status"), name="indeterminate condition.status")
        if status.get("const") != "indeterminate":
            continue

        consequence = _mapping(branch_mapping.get("then"), name="indeterminate consequence")
        assert "reason" in _required(consequence, name="indeterminate consequence")
        reason = _mapping(_properties(consequence, name="indeterminate consequence").get("reason"), name="indeterminate reason")
        assert reason.get("type") == "string"
        assert reason.get("minLength") == 1
        break
    else:
        raise AssertionError("CTR-018 indeterminate exposure must require a nonblank reason")


def test_exposure_addition_retains_path_hops_citations_and_cycle_semantics() -> None:
    """Exposure augments PATH_RESULT; it cannot replace traceable route semantics."""
    schema = _schema()
    result = _result_schema(schema)
    assert {"ordered_hops", "weakest_hop", "ambiguities", "cycle"}.issubset(
        _required(result, name="$defs.result")
    )

    result_properties = _properties(result, name="$defs.result")
    hops = _mapping(result_properties.get("ordered_hops"), name="$defs.result.ordered_hops")
    hop_ref = _mapping(hops.get("items"), name="$defs.result.ordered_hops.items")
    assert hop_ref.get("$ref") == "#/$defs/hop"

    definitions = _mapping(schema.get("$defs"), name="$defs")
    hop = _mapping(definitions.get("hop"), name="$defs.hop")
    hop_properties = _properties(hop, name="$defs.hop")
    citation = _mapping(hop_properties.get("citation_chain"), name="$defs.hop.citation_chain")
    assert citation.get("$ref") == _CITATION_ID

    outcome = _mapping(result_properties.get("outcome"), name="$defs.result.outcome")
    outcomes = outcome.get("enum")
    assert isinstance(outcomes, list)
    assert {"determinate", "ambiguous", "cycle_detected"}.issubset(set(outcomes))
