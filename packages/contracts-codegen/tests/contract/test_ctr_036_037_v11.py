"""CTR-036/037 at 1.1.0: readable relationship labels and typed entity kinds (ADR-0064)."""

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
SEARCH_SCHEMA = ROOT / "contracts/schema/query_search.schema.json"
NEIGHBORHOOD_SCHEMA = ROOT / "contracts/schema/query_neighborhood.schema.json"

SUBJECT = "10000000-0000-4000-8000-000000000037"
OBJECT = "10000000-0000-4000-8000-000000000038"
EVIDENCE = "20000000-0000-4000-8000-000000000037"
FACT = "30000000-0000-4000-8000-000000000037"
AS_OF = "2026-09-10T00:00:00Z"

CTR_001_KINDS = (
    "Company", "Person", "Address", "BankAccount", "PhoneNumber",
    "RegistrationId", "RiskTopic", "Jurisdiction", "CompanyGroup",
)


def _errors(schema_path: Path, value: object) -> list[_ValidationError]:
    parsed = json.loads(schema_path.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    jsonschema = import_module("jsonschema")
    validator_class = getattr(jsonschema, "Draft202012Validator")
    validator = validator_class(
        cast(dict[str, Any], parsed), format_checker=getattr(jsonschema, "FormatChecker")()
    )
    return list(cast(_Validator, validator).iter_errors(value))


# --------------------------------------------------------------------------- CTR-037


def _node(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "entity_ref": SUBJECT,
        "entity_type": "Company",
        "identity_state": "resolved",
        "label": "Siemens Aktiengesellschaft",
        "label_evidence_id": EVIDENCE,
        "distance": 0,
        "jurisdiction": "DE",
        "designation_status": "none",
    }
    value.update(overrides)
    return value


def _edge(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "fact_id": FACT,
        "version_no": 1,
        "from_entity_ref": SUBJECT,
        "to_entity_ref": OBJECT,
        "predicate": "DIRECT_PARENT_OF",
        "predicate_label": "Direct parent of",
        "predicate_category": "Parents",
        "direction_verb": "is the direct parent of",
        "valid_from": "2020-01-01",
        "valid_to": None,
        "status": "accepted",
        "evidence_ids": [EVIDENCE],
        "percentage_unknown_reason": "GLEIF publishes no ownership percentage.",
    }
    value.update(overrides)
    return value


def _neighborhood(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "document_type": "NEIGHBORHOOD_RESULT",
        "schema_version": "1.1.0",
        "entity_ref": SUBJECT,
        "as_of": AS_OF,
        "depth": 1,
        "nodes": [_node(), _node(entity_ref=OBJECT, label="Siemens Energy AG", distance=1)],
        "edges": [_edge()],
        "truncated": False,
    }
    value.update(overrides)
    return value


def test_ctr_037_valid_result_round_trips_through_generated_model() -> None:
    value = _neighborhood()
    assert not _errors(NEIGHBORHOOD_SCHEMA, value)

    generated = import_module("nodetrust_contracts")
    model = getattr(generated, "QueryNeighborhood")
    # `valid_to` is required *and* nullable here, so the round trip must preserve what was set
    # rather than dropping nulls.
    round_tripped = model.model_validate(value).model_dump(mode="json", exclude_unset=True)
    assert not _errors(NEIGHBORHOOD_SCHEMA, round_tripped)
    assert round_tripped["edges"][0]["predicate_label"] == "Direct parent of"


def test_ctr_037_edge_without_a_readable_label_is_rejected() -> None:
    """INV-106. A client must never have to invent a label from the predicate id."""

    for absent in ("predicate_label", "predicate_category", "direction_verb"):
        edge = _edge()
        edge.pop(absent)
        assert _errors(NEIGHBORHOOD_SCHEMA, _neighborhood(edges=[edge])), absent

    assert _errors(NEIGHBORHOOD_SCHEMA, _neighborhood(edges=[_edge(predicate_label="")]))
    assert _errors(NEIGHBORHOOD_SCHEMA, _neighborhood(edges=[_edge(predicate_label="   ")]))


def test_ctr_037_predicate_category_is_the_dom_002_taxonomy() -> None:
    assert _errors(NEIGHBORHOOD_SCHEMA, _neighborhood(edges=[_edge(predicate_category="Ownership")]))
    assert not _errors(
        NEIGHBORHOOD_SCHEMA,
        _neighborhood(edges=[_edge(predicate_category="Leadership & Management")]),
    )


def test_ctr_037_node_entity_type_is_the_ctr_001_enum() -> None:
    assert _errors(NEIGHBORHOOD_SCHEMA, _neighborhood(nodes=[_node(entity_type="organization")]))
    assert _errors(NEIGHBORHOOD_SCHEMA, _neighborhood(nodes=[_node(entity_type="company")]))
    for kind in CTR_001_KINDS:
        assert not _errors(NEIGHBORHOOD_SCHEMA, _neighborhood(nodes=[_node(entity_type=kind)])), kind


def test_ctr_037_designation_status_is_closed_and_names_abstention() -> None:
    for status in ("none", "designated", "unresolved_candidate"):
        assert not _errors(NEIGHBORHOOD_SCHEMA, _neighborhood(nodes=[_node(designation_status=status)]))
    assert _errors(NEIGHBORHOOD_SCHEMA, _neighborhood(nodes=[_node(designation_status="sanctioned")]))


def test_ctr_037_percentage_exclusivity_survives_the_bump() -> None:
    both = _edge(percentage=51.0)
    assert _errors(NEIGHBORHOOD_SCHEMA, _neighborhood(edges=[both]))

    neither = _edge()
    neither.pop("percentage_unknown_reason")
    assert _errors(NEIGHBORHOOD_SCHEMA, _neighborhood(edges=[neither]))

    only_percentage = _edge(percentage=51.0)
    only_percentage.pop("percentage_unknown_reason")
    assert not _errors(NEIGHBORHOOD_SCHEMA, _neighborhood(edges=[only_percentage]))


# --------------------------------------------------------------------------- CTR-036


def _match(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "entity_ref": SUBJECT,
        "label": "Siemens Aktiengesellschaft",
        "alias_type": "legal_name",
        "script": "Latn",
        "language": "de",
        "valid_from": None,
        "valid_to": None,
        "evidence_id": EVIDENCE,
        "entity_type": "Company",
        "identity_state": "resolved",
        "jurisdiction": "DE",
        "lei": "5299004E5WG7L0LJ1M97",
        "designation_status": "none",
        "score": 1.0,
    }
    value.update(overrides)
    return value


def _search(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "document_type": "SEARCH_RESULT",
        "schema_version": "1.1.0",
        "outcome": "matched",
        "matches": [_match()],
        "kind_counts": {"Company": 1},
    }
    value.update(overrides)
    return value


def test_ctr_036_valid_result_round_trips_through_generated_model() -> None:
    value = _search()
    assert not _errors(SEARCH_SCHEMA, value)

    generated = import_module("nodetrust_contracts")
    model = getattr(generated, "QuerySearch")
    round_tripped = model.model_validate(value).model_dump(mode="json", exclude_unset=True)
    assert not _errors(SEARCH_SCHEMA, round_tripped)
    assert round_tripped["kind_counts"]["Company"] == 1


def test_ctr_036_carries_per_kind_counts_for_grouped_search() -> None:
    """BEH-041. The rail groups by kind, so the kinds and their counts are contract, not UI state."""

    matched = _search()
    matched.pop("kind_counts")
    assert _errors(SEARCH_SCHEMA, matched)

    assert _errors(SEARCH_SCHEMA, _search(kind_counts={"organization": 1}))
    assert _errors(SEARCH_SCHEMA, _search(kind_counts={"Company": -1}))
    assert not _errors(
        SEARCH_SCHEMA,
        _search(
            matches=[_match(), _match(entity_ref=OBJECT, entity_type="Person", label="NAGEL, R.")],
            kind_counts={"Company": 1, "Person": 1},
        ),
    )


def test_ctr_036_match_entity_type_is_the_ctr_001_enum() -> None:
    assert _errors(SEARCH_SCHEMA, _search(matches=[_match(entity_type="organization")]))
    for kind in CTR_001_KINDS:
        assert not _errors(
            SEARCH_SCHEMA, _search(matches=[_match(entity_type=kind)], kind_counts={kind: 1})
        ), kind


def test_ctr_036_no_match_carries_empty_counts_and_no_matches() -> None:
    assert not _errors(
        SEARCH_SCHEMA,
        {
            "document_type": "SEARCH_RESULT",
            "schema_version": "1.1.0",
            "outcome": "no_match",
            "matches": [],
            "kind_counts": {},
        },
    )
    assert _errors(SEARCH_SCHEMA, _search(outcome="no_match"))
