"""Executable contract tests for CTR-004 Claim documents."""

from __future__ import annotations

import json
from collections.abc import Iterable
from copy import deepcopy
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, Protocol, cast

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_ROOT = REPOSITORY_ROOT / "contracts" / "schema"

CLAIM_ID = "10000000-0000-4000-8000-000000000001"
SECOND_CLAIM_ID = "10000000-0000-4000-8000-000000000002"
SUBJECT_ID = "20000000-0000-4000-8000-000000000001"
OBJECT_ID = "30000000-0000-4000-8000-000000000001"
EVIDENCE_ID = "40000000-0000-4000-8000-000000000001"
SECOND_EVIDENCE_ID = "40000000-0000-4000-8000-000000000002"
RUN_ID = "50000000-0000-4000-8000-000000000001"
SECOND_RUN_ID = "50000000-0000-4000-8000-000000000002"
SEMANTIC_DIGEST = "a" * 64
SEMANTIC_FIELD_CANDIDATES = (
    "semantic_key",
    "semantic_digest",
    "semantic_claim_key",
    "claim_key",
)


class _ValidationFailure(Protocol):
    """The small jsonschema error surface used by this contract test."""

    absolute_path: Iterable[str | int]
    message: str


class _SchemaValidator(Protocol):
    """Keep strict typing without making runtime packages type dependencies."""

    def iter_errors(self, instance: object) -> Iterable[_ValidationFailure]: ...


class _SchemaRegistry(Protocol):
    def with_resource(self, uri: str, resource: object) -> _SchemaRegistry: ...


def _load_schema(filename: str) -> dict[str, Any]:
    parsed: object = json.loads((SCHEMA_ROOT / filename).read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise TypeError(f"{filename} must contain a JSON object")
    return cast(dict[str, Any], parsed)


CLAIM_SCHEMA = _load_schema("claim.schema.json")
FACT_SCHEMA = _load_schema("fact.schema.json")

FACT_SCHEMA_ID = FACT_SCHEMA.get("$id")
if not isinstance(FACT_SCHEMA_ID, str):
    raise TypeError("fact.schema.json must declare a string $id")

jsonschema_module = import_module("jsonschema")
draft_validator_class = getattr(jsonschema_module, "Draft202012Validator")
validator_factory = cast(Callable[..., object], draft_validator_class)
check_schema = cast(Callable[[object], None], getattr(draft_validator_class, "check_schema"))
format_checker_factory = cast(Callable[[], object], getattr(jsonschema_module, "FormatChecker"))

referencing_module = import_module("referencing")
registry_factory = cast(Callable[[], _SchemaRegistry], getattr(referencing_module, "Registry"))
resource_class = getattr(referencing_module, "Resource")
resource_from_contents = cast(Callable[[object], object], getattr(resource_class, "from_contents"))

SCHEMA_REGISTRY = registry_factory().with_resource(
    FACT_SCHEMA_ID,
    resource_from_contents(FACT_SCHEMA),
)
CLAIM_VALIDATOR = cast(
    _SchemaValidator,
    validator_factory(
        CLAIM_SCHEMA,
        registry=SCHEMA_REGISTRY,
        format_checker=format_checker_factory(),
    ),
)


def _semantic_field() -> str:
    properties = CLAIM_SCHEMA.get("properties")
    assert isinstance(properties, dict), "CTR-004 must declare object properties"
    present = [name for name in SEMANTIC_FIELD_CANDIDATES if name in properties]
    assert len(present) == 1, (
        f"CTR-004 requires exactly one execution-neutral semantic claim key; found {present!r}"
    )
    return present[0]


def _candidate_semantic_field() -> str:
    """Use the declared vocabulary, or the task's canonical fallback while red."""
    properties = CLAIM_SCHEMA.get("properties")
    if isinstance(properties, dict):
        present = [name for name in SEMANTIC_FIELD_CANDIDATES if name in properties]
        if len(present) == 1:
            return present[0]
    return "semantic_key"


def _valid_claim(*, unknown_valid_from: bool = False) -> dict[str, Any]:
    claim: dict[str, Any] = {
        "claim_id": CLAIM_ID,
        "subject_ref": {
            "kind": "resolved",
            "entity_id": SUBJECT_ID,
            "mention_text": None,
            "mention_id": None,
            "script": None,
        },
        "predicate": "owns",
        "object_ref": {
            "kind": "resolved",
            "entity_id": OBJECT_ID,
            "mention_text": None,
            "mention_id": None,
            "script": None,
        },
        "qualifiers": {
            "percentage": 51.0,
            "percentage_unknown_reason": None,
        },
        "valid_from": None if unknown_valid_from else "2025-01-02",
        "valid_to": None,
        "date_unknown_reason": "not_disclosed" if unknown_valid_from else None,
        "fact_or_inference": "fact",
        "evidence_ids": [EVIDENCE_ID, SECOND_EVIDENCE_ID],
        "extractor_provider": "openai",
        "extractor_model": "gpt-5-mini",
        "extractor_version": "extractor-2026-09-08",
        "prompt_version": "claim-extraction-v1",
        "run_id": RUN_ID,
        _candidate_semantic_field(): SEMANTIC_DIGEST,
    }
    return claim


def _errors(instance: dict[str, Any]) -> list[_ValidationFailure]:
    return sorted(
        CLAIM_VALIDATOR.iter_errors(instance),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )


def _format_errors(errors: list[_ValidationFailure]) -> str:
    return "\n".join(
        f"{'.'.join(str(part) for part in error.absolute_path) or '<root>'}: {error.message}"
        for error in errors
    )


def _assert_valid(instance: dict[str, Any]) -> None:
    errors = _errors(instance)
    assert not errors, _format_errors(errors)


def _assert_invalid_at(instance: dict[str, Any], path: tuple[str, ...]) -> None:
    errors = _errors(instance)
    assert errors, "CTR-004 unexpectedly accepted an invalid Claim"
    error_paths = [tuple(str(part) for part in error.absolute_path) for error in errors]
    assert any(error_path[: len(path)] == path for error_path in error_paths), (
        f"expected a validation error at {path!r}, got {error_paths!r}\n{_format_errors(errors)}"
    )


def test_ctr_004_accepts_a_complete_claim_with_an_offline_qualifier_ref() -> None:
    """The Claim schema resolves Fact qualifiers without fetching a remote schema."""
    check_schema(CLAIM_SCHEMA)
    _assert_valid(_valid_claim())


def test_ctr_004_requires_provider_and_semantic_identity_beside_run_identity() -> None:
    properties = CLAIM_SCHEMA.get("properties")
    required = CLAIM_SCHEMA.get("required")
    assert isinstance(properties, dict)
    assert isinstance(required, list)
    assert "extractor_provider" in properties
    assert "extractor_provider" in required

    semantic_field = _semantic_field()
    assert semantic_field in required
    assert "run_id" in required
    assert semantic_field != "run_id"


@pytest.mark.parametrize(
    "field",
    ("extractor_provider", "extractor_model", "extractor_version"),
)
def test_ctr_004_rejects_missing_or_blank_extractor_provenance(field: str) -> None:
    claim = _valid_claim()
    _assert_valid(claim)

    missing = deepcopy(claim)
    del missing[field]
    _assert_invalid_at(missing, ())

    blank = deepcopy(claim)
    blank[field] = ""
    _assert_invalid_at(blank, (field,))


@pytest.mark.parametrize(
    ("evidence_ids", "expected_path"),
    (
        ([], ("evidence_ids",)),
        ([EVIDENCE_ID, EVIDENCE_ID], ("evidence_ids",)),
        (["not-a-uuid"], ("evidence_ids", "0")),
    ),
)
def test_ctr_004_rejects_inexact_evidence_references(
    evidence_ids: list[str],
    expected_path: tuple[str, ...],
) -> None:
    claim = _valid_claim()
    _assert_valid(claim)
    claim["evidence_ids"] = evidence_ids
    _assert_invalid_at(claim, expected_path)


@pytest.mark.parametrize(
    ("container_name", "unexpected_field"),
    (
        ("subject_ref", "resolved_by_guess"),
        ("object_ref", "source_url"),
        ("qualifiers", "unregistered_qualifier"),
    ),
)
def test_ctr_004_closes_nested_contract_objects(
    container_name: str,
    unexpected_field: str,
) -> None:
    claim = _valid_claim()
    _assert_valid(claim)
    nested = claim[container_name]
    assert isinstance(nested, dict)
    nested[unexpected_field] = "must-not-pass"
    _assert_invalid_at(claim, (container_name,))


def test_ctr_004_closes_the_claim_object() -> None:
    claim = _valid_claim()
    _assert_valid(claim)
    claim["adjudicated_fact_id"] = OBJECT_ID
    _assert_invalid_at(claim, ())


def test_ctr_004_semantic_identity_is_stable_across_execution_provenance() -> None:
    semantic_field = _semantic_field()
    first_execution = _valid_claim()
    second_execution = deepcopy(first_execution)
    second_execution.update(
        {
            "claim_id": SECOND_CLAIM_ID,
            "run_id": SECOND_RUN_ID,
            "extractor_provider": "google",
            "extractor_model": "gemini-2.5-flash",
            "extractor_version": "extractor-2026-09-09",
            "prompt_version": "claim-extraction-v2",
        }
    )

    _assert_valid(first_execution)
    _assert_valid(second_execution)
    assert first_execution[semantic_field] == second_execution[semantic_field]


@pytest.mark.parametrize("bad_semantic_key", ("", RUN_ID))
def test_ctr_004_rejects_empty_or_run_shaped_semantic_identity(
    bad_semantic_key: str,
) -> None:
    claim = _valid_claim()
    _assert_valid(claim)
    semantic_field = _semantic_field()
    claim[semantic_field] = bad_semantic_key
    _assert_invalid_at(claim, (semantic_field,))


def test_ctr_004_accepts_an_explicit_unknown_valid_from() -> None:
    _assert_valid(_valid_claim(unknown_valid_from=True))


@pytest.mark.parametrize(
    ("valid_from", "unknown_reason", "expected_path"),
    (
        ("2025-02-30", None, ("valid_from",)),
        (None, None, ()),
        ("2025-01-02", "source_ambiguous", ()),
        (None, "we forgot", ("date_unknown_reason",)),
    ),
)
def test_ctr_004_rejects_malformed_or_ambiguous_valid_from_states(
    valid_from: str | None,
    unknown_reason: str | None,
    expected_path: tuple[str, ...],
) -> None:
    claim = _valid_claim()
    _assert_valid(claim)
    claim["valid_from"] = valid_from
    claim["date_unknown_reason"] = unknown_reason
    _assert_invalid_at(claim, expected_path)
