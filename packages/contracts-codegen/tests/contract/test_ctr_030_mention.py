"""CTR-030 contract tests for deterministic, non-adjudicating mentions."""

from __future__ import annotations

import copy
import importlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol, cast

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "mention.schema.json"
SCHEMA_ID = "https://nodetrust.local/schema/mention.schema.json"

MENTION_ID = "10000000-0000-4000-8000-000000000030"
DOCUMENT_VERSION_ID = "20000000-0000-4000-8000-000000000030"
RUN_ID = "30000000-0000-4000-8000-000000000030"

ENTITY_KINDS = (
    "Company",
    "Person",
    "Address",
    "BankAccount",
    "PhoneNumber",
    "RegistrationId",
    "RiskTopic",
    "Jurisdiction",
    "CompanyGroup",
)

_DELETE = object()


class _ValidationError(Protocol):
    @property
    def json_path(self) -> str: ...

    @property
    def message(self) -> str: ...


class _Validator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationError]: ...


class _ValidatorClass(Protocol):
    def check_schema(self, schema: object) -> None: ...

    def __call__(self, schema: object, *, format_checker: object) -> _Validator: ...


class _FormatCheckerClass(Protocol):
    def __call__(self) -> object: ...


def _jsonschema_types() -> tuple[_ValidatorClass, _FormatCheckerClass]:
    """Load the optional test dependency while remaining strict-mypy clean."""
    module = importlib.import_module("jsonschema")
    validator_class = cast(_ValidatorClass, getattr(module, "Draft202012Validator"))
    format_checker_class = cast(_FormatCheckerClass, getattr(module, "FormatChecker"))
    return validator_class, format_checker_class


def _load_schema() -> dict[str, object]:
    assert SCHEMA_PATH.is_file(), (
        "CTR_030 requires contracts/schema/mention.schema.json; T055 is red until the schema exists"
    )
    decoded: object = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(decoded, dict), "CTR_030 schema root must be a JSON object"
    return cast(dict[str, object], decoded)


def _schema_errors(instance: object) -> list[str]:
    schema = _load_schema()
    validator_class, format_checker_class = _jsonschema_types()
    validator_class.check_schema(schema)
    validator = validator_class(schema, format_checker=format_checker_class())
    errors = sorted(validator.iter_errors(instance), key=lambda error: error.json_path)
    return [f"{error.json_path}: {error.message}" for error in errors]


def _mention(
    *,
    surface_text: str = "Acme",
    start_offset: int = 0,
    end_offset: int = 4,
    language: str = "en",
    script: str = "Latn",
    entity_kind: str = "Company",
) -> dict[str, object]:
    return {
        "mention_id": MENTION_ID,
        "document_version_id": DOCUMENT_VERSION_ID,
        "surface_text": surface_text,
        "start_offset": start_offset,
        "end_offset": end_offset,
        "offset_coordinate_system": "unicode_code_point",
        "offset_interval": "half_open",
        "language": language,
        "script": script,
        "candidate_entity_kind": entity_kind,
        "detector": {
            "name": "gliner",
            "version": "0.2.21-model-2026-09",
        },
        "run_id": RUN_ID,
    }


def _changed(
    document: dict[str, object], path: tuple[str, ...], value: object
) -> dict[str, object]:
    assert path
    result = copy.deepcopy(document)
    parent = result
    for component in path[:-1]:
        child = parent.get(component)
        assert isinstance(child, dict), f"fixture path is not an object: {path!r}"
        parent = cast(dict[str, object], child)
    if value is _DELETE:
        parent.pop(path[-1], None)
    else:
        parent[path[-1]] = value
    return result


def _constraint(schema: object, annotation: str, constraint_id: str) -> dict[str, object] | None:
    """Return exactly one well-formed constraint annotation, never raise on junk."""
    if not isinstance(schema, dict):
        return None
    candidates = schema.get(annotation)
    if not isinstance(candidates, list):
        return None
    matches: list[dict[str, object]] = []
    for candidate in candidates:
        if isinstance(candidate, dict) and candidate.get("id") == constraint_id:
            matches.append(cast(dict[str, object], candidate))
    if len(matches) != 1:
        return None
    return matches[0]


def _offset_errors(mention: object, document_text: object) -> list[str]:
    """Oracle for the cross-record constraints JSON Schema cannot evaluate."""
    if not isinstance(document_text, str):
        return ["document:not-text"]
    if not isinstance(mention, dict):
        return ["mention:not-object"]

    coordinate_system = mention.get("offset_coordinate_system")
    interval = mention.get("offset_interval")
    start = mention.get("start_offset")
    end = mention.get("end_offset")
    surface = mention.get("surface_text")

    if coordinate_system != "unicode_code_point":
        return ["offset:unsupported-coordinate-system"]
    if interval != "half_open":
        return ["offset:unsupported-interval"]
    if isinstance(start, bool) or not isinstance(start, int):
        return ["offset:start-not-integer"]
    if isinstance(end, bool) or not isinstance(end, int):
        return ["offset:end-not-integer"]
    if not isinstance(surface, str):
        return ["surface:not-text"]
    if start < 0:
        return ["offset:start-negative"]
    if end <= start:
        return ["offset:end-not-after-start"]
    if end > len(document_text):
        return ["offset:end-out-of-bounds"]
    if document_text[start:end] != surface:
        return ["surface:slice-mismatch"]
    return []


def _contract_errors(instance: object, document_text: object) -> list[str]:
    errors = _schema_errors(instance)
    if errors:
        return errors
    return _offset_errors(instance, document_text)


def _assert_schema_valid(instance: object) -> None:
    errors = _schema_errors(instance)
    assert not errors, "CTR_030 valid Mention fixture was rejected:\n" + "\n".join(errors)


def _assert_schema_invalid(instance: object) -> None:
    errors = _schema_errors(instance)
    assert errors, f"CTR_030 malformed Mention was accepted: {instance!r}"


def _assert_contract_valid(instance: object, document_text: object) -> None:
    errors = _contract_errors(instance, document_text)
    assert not errors, "CTR_030 valid Mention contract was rejected:\n" + "\n".join(errors)


def _assert_contract_invalid(instance: object, document_text: object) -> None:
    errors = _contract_errors(instance, document_text)
    assert errors, f"CTR_030 inconsistent Mention was accepted: {instance!r}"


RUNTIME_CONSTRAINTS: dict[str, dict[str, object]] = {
    "unicode-code-point-offset-bounds": {
        "id": "unicode-code-point-offset-bounds",
        "enforced_by": "extraction-runtime",
        "operation": "bounded-half-open-range",
        "document_identity_pointer": "/document_version_id",
        "start_pointer": "/start_offset",
        "end_pointer": "/end_offset",
        "coordinate_system_pointer": "/offset_coordinate_system",
        "coordinate_system": "unicode_code_point",
        "interval_pointer": "/offset_interval",
        "interval": "half_open",
        "rule": "0 <= start_offset < end_offset <= unicode_code_point_length(document_text)",
    },
    "surface-slice-equality": {
        "id": "surface-slice-equality",
        "enforced_by": "extraction-runtime",
        "operation": "slice-equals",
        "document_identity_pointer": "/document_version_id",
        "surface_pointer": "/surface_text",
        "start_pointer": "/start_offset",
        "end_pointer": "/end_offset",
        "coordinate_system": "unicode_code_point",
        "interval": "half_open",
        "rule": "surface_text == document_text[start_offset:end_offset]",
    },
}


def test_CTR_030_annotation_lookup_handles_hostile_shapes_without_schema() -> None:
    annotation = "x-nodetrust-runtime-constraints"
    expected = RUNTIME_CONSTRAINTS["surface-slice-equality"]
    valid: object = {annotation: [expected, {"id": "unrelated", "extra": True}]}

    assert _constraint(valid, annotation, "surface-slice-equality") == expected
    assert _constraint(None, annotation, "surface-slice-equality") is None
    assert _constraint({}, annotation, "surface-slice-equality") is None
    assert _constraint({annotation: "wrong"}, annotation, "surface-slice-equality") is None
    assert _constraint({annotation: [None, [], {"id": 3}]}, annotation, "x") is None
    assert (
        _constraint({annotation: [expected, expected]}, annotation, "surface-slice-equality")
        is None
    )


def test_CTR_030_offset_oracle_audits_empty_wrong_malformed_and_unicode() -> None:
    ascii_mention = _mention()
    non_bmp_text = "😀Acme!"
    non_bmp_mention = _mention(surface_text="Acme", start_offset=1, end_offset=5)
    combining_text = "Cafe\u0301 Holdings"
    combining_mention = _mention(
        surface_text="Cafe\u0301", start_offset=0, end_offset=5, language="fr"
    )

    assert _offset_errors(ascii_mention, "Acme") == []
    assert _offset_errors(non_bmp_mention, non_bmp_text) == []
    assert _offset_errors(combining_mention, combining_text) == []
    assert _offset_errors(None, "Acme") == ["mention:not-object"]
    assert _offset_errors(ascii_mention, None) == ["document:not-text"]
    assert _offset_errors({}, "") == ["offset:unsupported-coordinate-system"]
    assert _offset_errors(_changed(ascii_mention, ("start_offset",), True), "Acme") == [
        "offset:start-not-integer"
    ]
    assert _offset_errors(_changed(ascii_mention, ("end_offset",), "4"), "Acme") == [
        "offset:end-not-integer"
    ]
    assert _offset_errors(_changed(ascii_mention, ("start_offset",), -1), "Acme") == [
        "offset:start-negative"
    ]
    assert _offset_errors(_changed(ascii_mention, ("end_offset",), 0), "Acme") == [
        "offset:end-not-after-start"
    ]
    assert _offset_errors(ascii_mention, "") == ["offset:end-out-of-bounds"]

    utf16_offsets = _mention(surface_text="Acme", start_offset=2, end_offset=6)
    normalized_surface = _mention(
        surface_text="Caf\u00e9", start_offset=0, end_offset=5, language="fr"
    )
    assert _offset_errors(utf16_offsets, non_bmp_text) == ["surface:slice-mismatch"]
    assert _offset_errors(normalized_surface, combining_text) == ["surface:slice-mismatch"]


def test_CTR_030_schema_is_registered_closed_draft_2020_12() -> None:
    schema = _load_schema()
    validator_class, _ = _jsonschema_types()

    assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
    assert schema.get("$id") == SCHEMA_ID
    assert schema.get("title") == "Mention"
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False
    validator_class.check_schema(schema)


def test_CTR_030_declares_exact_runtime_offset_contract() -> None:
    schema = _load_schema()
    for constraint_id, expected in RUNTIME_CONSTRAINTS.items():
        assert _constraint(schema, "x-nodetrust-runtime-constraints", constraint_id) == expected, (
            f"CTR_030 missing exact runtime constraint {constraint_id!r}"
        )


@pytest.mark.parametrize(
    (
        "document_text",
        "surface_text",
        "start_offset",
        "end_offset",
        "language",
        "script",
        "entity_kind",
    ),
    [
        ("Acme", "Acme", 0, 4, "en", "Latn", "Company"),
        ("CEO Анна", "Анна", 4, 8, "ru", "Cyrl", "Person"),
        ("北京银行", "银行", 2, 4, "zh-Hans", "Hans", "Company"),
        ("شركة أمل", "أمل", 5, 8, "ar", "Arab", "Company"),
        ("😀Acme!", "Acme", 1, 5, "en", "Latn", "Company"),
        ("Cafe\u0301 Holdings", "Cafe\u0301", 0, 5, "fr", "Latn", "Company"),
        ("Acme PLC", "PLC", 5, 8, "en-GB", "Latn", "Company"),
        ("№ 42", "№", 0, 1, "und", "Zyyy", "RegistrationId"),
    ],
    ids=[
        "zero-and-end-boundary",
        "cyrillic",
        "han",
        "arabic",
        "non-bmp-prefix",
        "combining-code-point",
        "document-end",
        "explicit-undetermined-language",
    ],
)
def test_CTR_030_valid_multilingual_code_point_boundaries(
    document_text: str,
    surface_text: str,
    start_offset: int,
    end_offset: int,
    language: str,
    script: str,
    entity_kind: str,
) -> None:
    mention = _mention(
        surface_text=surface_text,
        start_offset=start_offset,
        end_offset=end_offset,
        language=language,
        script=script,
        entity_kind=entity_kind,
    )
    _assert_contract_valid(mention, document_text)


@pytest.mark.parametrize("entity_kind", ENTITY_KINDS)
def test_CTR_030_accepts_each_mvp_candidate_entity_kind(entity_kind: str) -> None:
    _assert_contract_valid(_mention(entity_kind=entity_kind), "Acme")


@pytest.mark.parametrize(
    "instance",
    [None, True, 1, "mention", [], [None], {}],
    ids=["null", "boolean", "number", "string", "empty-array", "array", "empty-object"],
)
def test_CTR_030_rejects_non_object_or_empty_mentions(instance: object) -> None:
    _assert_schema_invalid(instance)


@pytest.mark.parametrize(
    "path",
    [
        ("mention_id",),
        ("document_version_id",),
        ("surface_text",),
        ("start_offset",),
        ("end_offset",),
        ("offset_coordinate_system",),
        ("offset_interval",),
        ("language",),
        ("script",),
        ("candidate_entity_kind",),
        ("detector",),
        ("detector", "name"),
        ("detector", "version"),
        ("run_id",),
    ],
    ids=lambda path: ".".join(path),
)
def test_CTR_030_requires_identity_surface_offsets_and_provenance(
    path: tuple[str, ...],
) -> None:
    _assert_schema_invalid(_changed(_mention(), path, _DELETE))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("mention_id",), "not-a-uuid"),
        (("document_version_id",), ""),
        (("surface_text",), ""),
        (("surface_text",), " \t "),
        (("surface_text",), "x" * 1_025),
        (("start_offset",), -1),
        (("start_offset",), False),
        (("start_offset",), "0"),
        (("start_offset",), 9_223_372_036_854_775_808),
        (("end_offset",), -1),
        (("end_offset",), True),
        (("end_offset",), 1.5),
        (("end_offset",), 9_223_372_036_854_775_808),
        (("offset_coordinate_system",), "utf16_code_unit"),
        (("offset_coordinate_system",), "utf8_byte"),
        (("offset_coordinate_system",), ""),
        (("offset_interval",), "closed"),
        (("offset_interval",), "inclusive_end"),
        (("language",), None),
        (("language",), ""),
        (("language",), " "),
        (("language",), "en_US"),
        (("language",), "English!"),
        (("script",), None),
        (("script",), ""),
        (("script",), "latn"),
        (("script",), "Latin"),
        (("candidate_entity_kind",), ""),
        (("candidate_entity_kind",), "Vessel"),
        (("candidate_entity_kind",), "COMPANY"),
        (("detector", "name"), ""),
        (("detector", "name"), " " * 4),
        (("detector", "name"), "x" * 129),
        (("detector", "version"), ""),
        (("detector", "version"), "x" * 129),
        (("run_id",), "not-a-uuid"),
    ],
    ids=lambda value: str(value),
)
def test_CTR_030_schema_rejects_blank_malformed_wrong_unit_and_unbounded_values(
    path: tuple[str, ...], value: object
) -> None:
    _assert_schema_invalid(_changed(_mention(), path, value))


@pytest.mark.parametrize(
    ("document_text", "mention"),
    [
        ("Acme", _mention(end_offset=0, surface_text="Acme")),
        ("Acme", _mention(start_offset=3, end_offset=3, surface_text="m")),
        ("Acme", _mention(start_offset=3, end_offset=2, surface_text="m")),
        ("Acme", _mention(end_offset=5, surface_text="Acme")),
        ("Acme", _mention(surface_text="ACME")),
        (
            "Cafe\u0301 Holdings",
            _mention(surface_text="Caf\u00e9", end_offset=5, language="fr"),
        ),
        ("😀Acme!", _mention(surface_text="Acme", start_offset=2, end_offset=6)),
    ],
    ids=[
        "zero-width",
        "equal-offsets",
        "reversed-offsets",
        "end-past-document",
        "surface-case-changed",
        "normalization-changed",
        "utf16-offset-confusion",
    ],
)
def test_CTR_030_runtime_contract_rejects_invalid_bounds_or_slice(
    document_text: str, mention: dict[str, object]
) -> None:
    _assert_contract_invalid(mention, document_text)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("resolved_entity_id",), "40000000-0000-4000-8000-000000000030"),
        (("merge_decision",), "merge"),
        (("fact_id",), "50000000-0000-4000-8000-000000000030"),
        (("authority",), "registry"),
        (("confidence",), 0.99),
        (("qualifiers",), {}),
        (("normalized_text",), "acme"),
        (("document_text",), "Acme"),
        (("language_defaulted",), True),
        (("offset_unit",), "unicode_code_point"),
        (("detector", "unexpected"), True),
    ],
    ids=lambda value: str(value),
)
def test_CTR_030_is_closed_and_contains_no_adjudication_or_guessing(
    path: tuple[str, ...], value: object
) -> None:
    _assert_schema_invalid(_changed(_mention(), path, value))
