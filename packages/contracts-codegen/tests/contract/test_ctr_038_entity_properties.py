"""CTR-038: the inspector payload. Every displayed value carries its evidence."""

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
SCHEMA_PATH = ROOT / "contracts/schema/query_entity_properties.schema.json"

ENTITY = "10000000-0000-4000-8000-000000000038"
NEIGHBOUR = "10000000-0000-4000-8000-000000000039"
EVIDENCE = "20000000-0000-4000-8000-000000000038"
FACT = "30000000-0000-4000-8000-000000000038"
DOCUMENT = "40000000-0000-4000-8000-000000000038"
SOURCE = "50000000-0000-4000-8000-000000000038"
AS_OF = "2026-09-10T00:00:00Z"


def _errors(value: object) -> list[_ValidationError]:
    parsed = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    jsonschema = import_module("jsonschema")
    validator_class = getattr(jsonschema, "Draft202012Validator")
    validator = validator_class(
        cast(dict[str, Any], parsed), format_checker=getattr(jsonschema, "FormatChecker")()
    )
    return list(cast(_Validator, validator).iter_errors(value))


def _property(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "group": "names",
        "key": "legal_name",
        "label": "Legal name",
        "value": "Siemens Aktiengesellschaft",
        "evidence_id": EVIDENCE,
        "valid_from": None,
        "valid_to": None,
    }
    value.update(overrides)
    return value


def _connection(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "fact_id": FACT,
        "version_no": 1,
        "predicate": "DIRECT_PARENT_OF",
        "predicate_label": "Direct parent of",
        "direction": "outbound",
        "neighbour_ref": NEIGHBOUR,
        "neighbour_label": "Siemens Energy AG",
        "neighbour_type": "Company",
        "evidence_ids": [EVIDENCE],
        "valid_from": "2020-01-01",
        "valid_to": None,
        "percentage_unknown_reason": "GLEIF publishes no ownership percentage.",
    }
    value.update(overrides)
    return value


def _group(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "category": "Parents",
        "count": 1,
        "connections": [_connection()],
    }
    value.update(overrides)
    return value


def _result(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "document_type": "ENTITY_PROPERTIES_RESULT",
        "schema_version": "1.0.0",
        "entity_ref": ENTITY,
        "as_of": AS_OF,
        "entity": {
            "entity_ref": ENTITY,
            "entity_type": "Company",
            "identity_state": "resolved",
            "label": "Siemens Aktiengesellschaft",
            "label_evidence_id": EVIDENCE,
            "jurisdiction": "DE",
            "designation_status": "none",
        },
        "properties": [_property()],
        "connection_groups": [_group()],
        "designations": [],
        "unresolved_candidates": [],
        "citations": [
            {
                "source_ref": SOURCE,
                "source_name": "GLEIF Level 1",
                "document_version_ref": DOCUMENT,
                "retrieved_at": AS_OF,
                "evidence_ids": [EVIDENCE],
            }
        ],
        "history": [
            {
                "fact_id": FACT,
                "version_no": 1,
                "predicate": "DIRECT_PARENT_OF",
                "predicate_label": "Direct parent of",
                "status": "accepted",
                "recorded_from": AS_OF,
                "recorded_to": None,
                "evidence_ids": [EVIDENCE],
            }
        ],
    }
    value.update(overrides)
    return value


def test_ctr_038_valid_result_round_trips_through_generated_model() -> None:
    value = _result()
    assert not _errors(value)

    generated = import_module("nodetrust_contracts")
    model = getattr(generated, "QueryEntityProperties")
    round_tripped = model.model_validate(value).model_dump(mode="json", exclude_unset=True)
    assert not _errors(round_tripped)
    assert round_tripped["connection_groups"][0]["category"] == "Parents"


def test_ctr_038_every_displayed_property_carries_evidence() -> None:
    """FR-114. A value with no evidence reference cannot be served, so it cannot be rendered."""

    without = _property()
    without.pop("evidence_id")
    assert _errors(_result(properties=[without]))
    assert _errors(_result(properties=[_property(evidence_id=None)]))


def test_ctr_038_every_connection_carries_evidence_and_a_registry_label() -> None:
    for absent in ("evidence_ids", "predicate_label", "neighbour_label", "neighbour_type"):
        connection = _connection()
        connection.pop(absent)
        assert _errors(_result(connection_groups=[_group(connections=[connection])])), absent

    assert _errors(_result(connection_groups=[_group(connections=[_connection(evidence_ids=[])])]))


def test_ctr_038_connection_groups_use_the_dom_002_taxonomy() -> None:
    assert _errors(_result(connection_groups=[_group(category="Officers")]))
    for category in (
        "Parents",
        "Ownership, Control & Organizational Structure",
        "Leadership & Management",
        "Facilitation & Support",
        "Business Associates",
        "Financial Relationships",
        "Contact Information",
        "Activities",
        "Transactions",
    ):
        assert not _errors(_result(connection_groups=[_group(category=category)])), category


def test_ctr_038_direction_is_explicit_so_an_arrow_can_be_read_either_way() -> None:
    assert not _errors(_result(connection_groups=[_group(connections=[_connection(direction="inbound")])]))
    assert _errors(_result(connection_groups=[_group(connections=[_connection(direction="both")])]))


def test_ctr_038_a_designation_declares_the_basis_it_was_attached_on() -> None:
    """BEH-043. 'name_only' is not a legal basis for an accepted designation."""

    designation = {
        "authority": "OFAC",
        "authority_label": "US Department of the Treasury, OFAC",
        "programme": "UKRAINE-EO13662",
        "listed_on": "2022-02-22",
        "basis": "identifier_confirmed",
        "identifier": "LEI:5299004E5WG7L0LJ1M97",
        "evidence_id": EVIDENCE,
    }
    assert not _errors(_result(designations=[designation]))

    assert _errors(_result(designations=[{**designation, "basis": "name_only"}]))
    assert _errors(_result(designations=[{k: v for k, v in designation.items() if k != "evidence_id"}]))
    assert _errors(_result(designations=[{k: v for k, v in designation.items() if k != "basis"}]))


def test_ctr_038_unresolved_candidates_are_a_first_class_displayed_outcome() -> None:
    """An abstention nobody can see is indistinguishable from a miss."""

    candidate = {
        "label": "SIEMENS LLC",
        "authority": "OFAC",
        "reason": "Name overlap only; no shared identifier confirms this is the same party.",
        "evidence_id": EVIDENCE,
    }
    assert not _errors(_result(unresolved_candidates=[candidate]))

    assert _errors(_result(unresolved_candidates=[{k: v for k, v in candidate.items() if k != "reason"}]))
    # A candidate must never carry a fact_id: it is not a fact.
    assert _errors(_result(unresolved_candidates=[{**candidate, "fact_id": FACT}]))


def test_ctr_038_percentage_exclusivity_holds_on_connections_too() -> None:
    both = _connection(percentage=51.0)
    assert _errors(_result(connection_groups=[_group(connections=[both])]))

    neither = _connection()
    neither.pop("percentage_unknown_reason")
    assert _errors(_result(connection_groups=[_group(connections=[neither])]))
