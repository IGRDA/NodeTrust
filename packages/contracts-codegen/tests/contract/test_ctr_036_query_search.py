"""CTR-036: evidence-backed entity name search is a closed generated boundary."""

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
SCHEMA_PATH = ROOT / "contracts/schema/query_search.schema.json"
ENTITY_ID = "10000000-0000-4000-8000-000000000036"
EVIDENCE_ID = "20000000-0000-4000-8000-000000000036"


def _schema() -> dict[str, Any]:
    parsed = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    return cast(dict[str, Any], parsed)


def _errors(value: object) -> list[_ValidationError]:
    jsonschema = import_module("jsonschema")
    validator_class = getattr(jsonschema, "Draft202012Validator")
    validator = validator_class(_schema(), format_checker=getattr(jsonschema, "FormatChecker")())
    return list(cast(_Validator, validator).iter_errors(value))


def _match() -> dict[str, object]:
    return {
        "entity_ref": ENTITY_ID,
        "label": "Siemens Aktiengesellschaft",
        "alias_type": "legal_name",
        "script": "Latn",
        "language": "de",
        "valid_from": None,
        "valid_to": None,
        "evidence_id": EVIDENCE_ID,
        "entity_type": "Company",
        "designation_status": "none",
        "identity_state": "resolved",
        "jurisdiction": "DE",
        "lei": "5299004E5WG7L0LJ1M97",
        "score": 1.0,
    }


def test_ctr_036_valid_result_round_trips_through_generated_model() -> None:
    value: dict[str, object] = {
        "document_type": "SEARCH_RESULT",
        "schema_version": "1.1.0",
        "outcome": "matched",
        "matches": [_match()],
        "kind_counts": {"Company": 1},
    }
    assert not _errors(value)

    generated = import_module("nodetrust_contracts")
    model = getattr(generated, "QuerySearch")
    round_tripped = model.model_validate(value).model_dump(mode="json", exclude_none=True)
    assert not _errors(round_tripped)
    assert round_tripped["matches"][0]["evidence_id"] == EVIDENCE_ID


def test_ctr_036_requires_evidence_and_models_no_match_explicitly() -> None:
    without_evidence = _match()
    without_evidence.pop("evidence_id")
    assert _errors(
        {
            "document_type": "SEARCH_RESULT",
            "schema_version": "1.1.0",
            "outcome": "matched",
            "matches": [without_evidence],
            "kind_counts": {"Company": 1},
        }
    )
    assert _errors(
        {
            "document_type": "SEARCH_RESULT",
            "schema_version": "1.1.0",
            "outcome": "no_match",
            "matches": [_match()],
            "kind_counts": {"Company": 1},
        }
    )
    assert not _errors(
        {
            "document_type": "SEARCH_RESULT",
            "schema_version": "1.1.0",
            "outcome": "no_match",
            "matches": [],
            "kind_counts": {},
        }
    )
