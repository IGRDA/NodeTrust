"""Contract tests for CTR-006 evidence spans."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import datetime
from importlib import import_module
from pathlib import Path
from typing import Any, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

JsonObject = dict[str, Any]
ErrorFingerprint = tuple[tuple[str, ...], str, str]

_REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
_SCHEMA_PATH = _REPOSITORY_ROOT / "contracts/schema/evidence.schema.json"
_SCHEMA = cast(JsonObject, json.loads(_SCHEMA_PATH.read_text(encoding="utf-8")))

_jsonschema = import_module("jsonschema")
Draft202012Validator = _jsonschema.Draft202012Validator
FormatChecker = _jsonschema.FormatChecker
Draft202012Validator.check_schema(_SCHEMA)


def _is_rfc3339_datetime(value: object) -> bool:
    if not isinstance(value, str):
        return True
    if (
        re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})",
            value,
        )
        is None
    ):
        return False
    normalized = value[:-1] + "+00:00" if value[-1] in {"Z", "z"} else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return False
    return parsed.tzinfo is not None


_FORMAT_CHECKER = FormatChecker()
_FORMAT_CHECKER.checks("date-time")(_is_rfc3339_datetime)
_VALIDATOR = Draft202012Validator(_SCHEMA, format_checker=_FORMAT_CHECKER)

_HALF_OPEN_CONSTRAINT = {
    "operation": "greater_than",
    "left": "end_offset",
    "right": "start_offset",
}


def _original_evidence() -> JsonObject:
    return {
        "evidence_id": "c1a60aad-a275-4dd7-9e80-520b3db64017",
        "document_version_id": "fb836b7a-80cc-4de3-b06b-7e93831cf83c",
        "start_offset": 12,
        "end_offset": 19,
        "quoted_text": "Acme SA",
        "original_language": "en",
        "original_script": "Latn",
        "translated_text": None,
        "translation_provenance": None,
        "entailment": {
            "verdict": "entailed",
            "unsupported_qualifiers": [],
            "judge_provider": "google",
            "judge_model": "gemini-2.5-flash",
            "judge_prompt_version": "entailment-v3",
            "judged_at": "2026-09-08T00:00:00Z",
            "judged_against": "original",
        },
        "independence_group": "registry:ch:00001234",
        "derives_from_evidence_id": None,
        "source_authority_rank": 1,
    }


def _translated_evidence(*, judged_against: str = "translation") -> JsonObject:
    evidence = _original_evidence()
    evidence.update(
        {
            "start_offset": 102,
            "end_offset": 148,
            "quoted_text": "Камаз внёс 160 210 540 руб. в уставный капитал",
            "original_language": "ru",
            "original_script": "Cyrl",
            "translated_text": ("Kamaz contributed RUB 160,210,540 to the authorized capital"),
            "translation_provenance": {
                "translator": "translation-service",
                "version": "2026-08-31",
                "at": "2026-09-08T00:00:00Z",
            },
        }
    )
    _entailment(evidence)["judged_against"] = judged_against
    return evidence


def _entailment(evidence: JsonObject) -> JsonObject:
    entailment = evidence["entailment"]
    assert isinstance(entailment, dict)
    return cast(JsonObject, entailment)


def _translation_provenance(evidence: JsonObject) -> JsonObject:
    provenance = evidence["translation_provenance"]
    assert isinstance(provenance, dict)
    return cast(JsonObject, provenance)


def _schema_error_fingerprints(instance: JsonObject) -> set[ErrorFingerprint]:
    return {
        (
            tuple(str(part) for part in error.absolute_path),
            str(error.validator),
            error.message,
        )
        for error in _VALIDATOR.iter_errors(instance)
    }


def _declared_cross_field_constraints() -> list[JsonObject]:
    constraints = _SCHEMA.get("x-nodetrust-cross-field-constraints")
    if not isinstance(constraints, list):
        return []
    return [cast(JsonObject, item) for item in constraints if isinstance(item, dict)]


def _contract_error_fingerprints(instance: JsonObject) -> set[ErrorFingerprint]:
    """Apply Draft 2020-12 plus declared cross-field contract constraints."""
    errors = _schema_error_fingerprints(instance)
    if _HALF_OPEN_CONSTRAINT in _declared_cross_field_constraints():
        start_offset = instance.get("start_offset")
        end_offset = instance.get("end_offset")
        if (
            isinstance(start_offset, int)
            and not isinstance(start_offset, bool)
            and isinstance(end_offset, int)
            and not isinstance(end_offset, bool)
            and end_offset <= start_offset
        ):
            errors.add(
                (
                    ("end_offset",),
                    "x-nodetrust-cross-field-constraints",
                    "end_offset must be greater than start_offset",
                )
            )
    return errors


def _assert_accepted(instance: JsonObject) -> None:
    errors = _contract_error_fingerprints(instance)
    assert not errors, "Expected valid CTR-006 evidence; errors were:\n" + "\n".join(
        sorted(repr(error) for error in errors)
    )


def _assert_variant_rejected_for_its_change(
    valid_instance: JsonObject, invalid_variant: JsonObject
) -> None:
    """Prevent an unrelated baseline schema defect from masking a missing rule."""
    baseline_errors = _contract_error_fingerprints(valid_instance)
    variant_errors = _contract_error_fingerprints(invalid_variant)
    new_errors = variant_errors - baseline_errors
    assert new_errors, (
        "CTR-006-invalid variant introduced no contract error; baseline errors were "
        f"{sorted(baseline_errors)!r}"
    )


def test_ctr_006_accepts_exact_original_and_translated_evidence() -> None:
    _assert_accepted(_original_evidence())
    _assert_accepted(_translated_evidence())
    _assert_accepted(_translated_evidence(judged_against="original"))


def test_ctr_006_declares_half_open_offsets_as_machine_readable_constraint() -> None:
    assert _HALF_OPEN_CONSTRAINT in _declared_cross_field_constraints(), (
        "CTR-006 must declare end_offset > start_offset for runtime/codegen enforcement; "
        "Draft 2020-12 cannot compare sibling numeric values by itself"
    )


@settings(max_examples=40, deadline=None)
@given(
    start_offset=st.integers(min_value=0, max_value=1_000_000),
    other_offset=st.integers(min_value=0, max_value=1_000_000),
)
def test_ctr_006_rejects_every_non_half_open_nonnegative_offset_pair(
    start_offset: int, other_offset: int
) -> None:
    valid = _original_evidence()
    valid["start_offset"] = start_offset
    valid["end_offset"] = start_offset + 1

    invalid = deepcopy(valid)
    invalid["end_offset"] = min(start_offset, other_offset)

    _assert_variant_rejected_for_its_change(valid, invalid)


def test_ctr_006_requires_quoted_span_integrity_fields() -> None:
    valid = _original_evidence()
    for field_name in (
        "evidence_id",
        "document_version_id",
        "start_offset",
        "end_offset",
        "quoted_text",
    ):
        invalid = deepcopy(valid)
        del invalid[field_name]
        _assert_variant_rejected_for_its_change(valid, invalid)

    for empty_value in ("", "   "):
        empty_quote = deepcopy(valid)
        empty_quote["quoted_text"] = empty_value
        _assert_variant_rejected_for_its_change(valid, empty_quote)


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("start_offset", -1),
        ("end_offset", -1),
        ("start_offset", 1.5),
        ("end_offset", 2.5),
        ("start_offset", True),
        ("end_offset", False),
    ],
)
def test_ctr_006_rejects_malformed_offsets(field_name: str, invalid_value: object) -> None:
    valid = _original_evidence()
    invalid = deepcopy(valid)
    invalid[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(valid, invalid)


@pytest.mark.parametrize("field_name", ["evidence_id", "document_version_id"])
def test_ctr_006_rejects_malformed_span_identifiers(field_name: str) -> None:
    valid = _original_evidence()
    invalid = deepcopy(valid)
    invalid[field_name] = "not-a-uuid"
    _assert_variant_rejected_for_its_change(valid, invalid)


def test_ctr_006_requires_immutable_judge_provider_identity() -> None:
    entailment_schema = _SCHEMA.get("properties", {}).get("entailment", {})
    assert isinstance(entailment_schema, dict)
    required = entailment_schema.get("required")
    properties = entailment_schema.get("properties")
    assert isinstance(required, list)
    assert isinstance(properties, dict)
    assert "judge_provider" in required

    provider_schema = properties.get("judge_provider")
    assert isinstance(provider_schema, dict)
    assert provider_schema.get("type") == "string"
    assert provider_schema.get("readOnly") is True


def test_ctr_006_rejects_missing_judge_provider_identity() -> None:
    valid = _original_evidence()
    invalid = deepcopy(valid)
    del _entailment(invalid)["judge_provider"]
    _assert_variant_rejected_for_its_change(valid, invalid)


@pytest.mark.parametrize(
    "field_name",
    ["judge_provider", "judge_model", "judge_prompt_version"],
)
@pytest.mark.parametrize("empty_value", ["", "   "])
def test_ctr_006_rejects_empty_judge_provenance_identifiers(
    field_name: str, empty_value: str
) -> None:
    valid = _original_evidence()
    invalid = deepcopy(valid)
    _entailment(invalid)[field_name] = empty_value
    _assert_variant_rejected_for_its_change(valid, invalid)


def test_ctr_006_rejects_malformed_judgement_timestamp() -> None:
    valid = _original_evidence()
    invalid = deepcopy(valid)
    _entailment(invalid)["judged_at"] = "8 September 2026"
    _assert_variant_rejected_for_its_change(valid, invalid)


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("verdict", "probably"),
        ("judged_against", "both"),
    ],
)
def test_ctr_006_rejects_values_outside_entailment_enums(
    field_name: str, invalid_value: str
) -> None:
    valid = _original_evidence()
    invalid = deepcopy(valid)
    _entailment(invalid)[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(valid, invalid)


@pytest.mark.parametrize("unsupported_qualifiers", [None, [], ["   "]])
def test_ctr_006_partially_entailed_verdict_names_unsupported_qualifiers(
    unsupported_qualifiers: list[str] | None,
) -> None:
    valid = _original_evidence()
    valid_entailment = _entailment(valid)
    valid_entailment["verdict"] = "partially_entailed"
    valid_entailment["unsupported_qualifiers"] = ["ownership percentage"]

    invalid = deepcopy(valid)
    invalid_entailment = _entailment(invalid)
    if unsupported_qualifiers is None:
        del invalid_entailment["unsupported_qualifiers"]
    else:
        invalid_entailment["unsupported_qualifiers"] = unsupported_qualifiers
    _assert_variant_rejected_for_its_change(valid, invalid)


def test_ctr_006_translation_text_requires_complete_provenance() -> None:
    valid = _translated_evidence()

    missing_provenance = deepcopy(valid)
    missing_provenance["translation_provenance"] = None
    _assert_variant_rejected_for_its_change(valid, missing_provenance)

    for field_name in ("translator", "version", "at"):
        incomplete_provenance = deepcopy(valid)
        del _translation_provenance(incomplete_provenance)[field_name]
        _assert_variant_rejected_for_its_change(valid, incomplete_provenance)


def test_ctr_006_translation_provenance_requires_translated_text() -> None:
    valid = _original_evidence()
    invalid = deepcopy(valid)
    invalid["translation_provenance"] = {
        "translator": "translation-service",
        "version": "2026-08-31",
        "at": "2026-09-08T00:00:00Z",
    }
    _assert_variant_rejected_for_its_change(valid, invalid)


def test_ctr_006_translation_judgement_requires_translation_and_provenance() -> None:
    valid = _original_evidence()
    invalid = deepcopy(valid)
    _entailment(invalid)["judged_against"] = "translation"
    _assert_variant_rejected_for_its_change(valid, invalid)


@pytest.mark.parametrize("field_name", ["original_language", "original_script"])
def test_ctr_006_translation_requires_original_language_and_script(
    field_name: str,
) -> None:
    valid = _translated_evidence()
    invalid = deepcopy(valid)
    invalid[field_name] = None
    _assert_variant_rejected_for_its_change(valid, invalid)


def test_ctr_006_translation_retains_nonempty_original_quote() -> None:
    valid = _translated_evidence()
    invalid = deepcopy(valid)
    invalid["quoted_text"] = ""
    _assert_variant_rejected_for_its_change(valid, invalid)


@pytest.mark.parametrize(
    ("field_name", "empty_value"),
    [
        ("translated_text", ""),
        ("translated_text", "   "),
        ("original_language", ""),
        ("original_language", "   "),
        ("original_script", ""),
        ("original_script", "   "),
    ],
)
def test_ctr_006_rejects_empty_translation_fields(field_name: str, empty_value: str) -> None:
    valid = _translated_evidence()
    invalid = deepcopy(valid)
    invalid[field_name] = empty_value
    _assert_variant_rejected_for_its_change(valid, invalid)


@pytest.mark.parametrize("field_name", ["translator", "version"])
@pytest.mark.parametrize("empty_value", ["", "   "])
def test_ctr_006_rejects_empty_translation_provenance_identifiers(
    field_name: str, empty_value: str
) -> None:
    valid = _translated_evidence()
    invalid = deepcopy(valid)
    _translation_provenance(invalid)[field_name] = empty_value
    _assert_variant_rejected_for_its_change(valid, invalid)


def test_ctr_006_rejects_malformed_translation_timestamp() -> None:
    valid = _translated_evidence()
    invalid = deepcopy(valid)
    _translation_provenance(invalid)["at"] = "yesterday"
    _assert_variant_rejected_for_its_change(valid, invalid)


@pytest.mark.parametrize(
    ("container_name", "extra_field"),
    [
        ("root", "uncontracted_root_field"),
        ("entailment", "uncontracted_entailment_field"),
        ("translation", "uncontracted_translation_field"),
    ],
)
def test_ctr_006_closes_every_evidence_object(container_name: str, extra_field: str) -> None:
    valid = _translated_evidence()
    invalid = deepcopy(valid)
    if container_name == "root":
        invalid[extra_field] = "must-not-pass"
    elif container_name == "entailment":
        _entailment(invalid)[extra_field] = "must-not-pass"
    else:
        _translation_provenance(invalid)[extra_field] = "must-not-pass"
    _assert_variant_rejected_for_its_change(valid, invalid)
