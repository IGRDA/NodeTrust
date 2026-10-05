"""CTR-037: bounded graph responses preserve evidence and structural unknowns."""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast


class _ValidationError(Protocol):
    @property
    def message(self) -> str: ...


class _Validator(Protocol):
    def iter_errors(self, instance: object) -> list[_ValidationError]: ...


ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = ROOT / "contracts/schema/query_neighborhood.schema.json"
SUBJECT_ID = "10000000-0000-4000-8000-000000000037"
OBJECT_ID = "20000000-0000-4000-8000-000000000037"
FACT_ID = "30000000-0000-4000-8000-000000000037"
EVIDENCE_ID = "40000000-0000-4000-8000-000000000037"


def _schema() -> dict[str, Any]:
    parsed = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    return cast(dict[str, Any], parsed)


def _errors(value: object) -> list[_ValidationError]:
    jsonschema = import_module("jsonschema")
    validator_class = getattr(jsonschema, "Draft202012Validator")
    validator = validator_class(_schema(), format_checker=getattr(jsonschema, "FormatChecker")())
    return list(cast(_Validator, validator).iter_errors(value))


def _edge() -> dict[str, object]:
    return {
        "fact_id": FACT_ID,
        "version_no": 1,
        "from_entity_ref": SUBJECT_ID,
        "to_entity_ref": OBJECT_ID,
        "predicate": "DIRECT_PARENT_OF",
        "predicate_label": "Direct parent of",
        "predicate_category": "Parents",
        "direction_verb": "is the direct parent of",
        "valid_from": "2020-01-01",
        "valid_to": "2025-01-01",
        "status": "accepted",
        "evidence_ids": [EVIDENCE_ID],
        "percentage_unknown_reason": "The register did not publish an ownership percentage.",
    }


def _result(edge: dict[str, object]) -> dict[str, object]:
    return {
        "document_type": "NEIGHBORHOOD_RESULT",
        "schema_version": "1.1.0",
        "entity_ref": SUBJECT_ID,
        "as_of": "2026-09-10T00:00:00Z",
        "depth": 1,
        "nodes": [
            {
                "entity_ref": SUBJECT_ID,
                "entity_type": "Company",
                "identity_state": "resolved",
                "label": "Example Subsidiary",
                "label_evidence_id": EVIDENCE_ID,
                "distance": 0,
                "designation_status": "none",
            }
        ],
        "edges": [edge],
        "truncated": False,
    }


def test_ctr_037_valid_unknown_percentage_round_trips_generated_model() -> None:
    value = _result(_edge())
    assert not _errors(value)

    generated = import_module("nodetrust_contracts")
    model = getattr(generated, "QueryNeighborhood")
    round_tripped = model.model_validate(value).model_dump(mode="json", exclude_unset=True)
    assert not _errors(round_tripped)
    assert round_tripped["edges"][0]["percentage_unknown_reason"] == _edge()["percentage_unknown_reason"]


def test_ctr_037_requires_exactly_one_percentage_variant_and_label_evidence() -> None:
    both = _edge()
    both["percentage"] = 50
    assert _errors(_result(both))

    neither = _edge()
    neither.pop("percentage_unknown_reason")
    assert _errors(_result(neither))

    no_label_evidence = _result(_edge())
    nodes = cast(list[dict[str, object]], no_label_evidence["nodes"])
    nodes[0].pop("label_evidence_id")
    assert _errors(no_label_evidence)
