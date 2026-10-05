"""Executable boundary contract for CTR-023 Source records.

Primary-Spec: CTR-023

A Source is an approved origin with explicit eligibility, authority, lineage, legal
metadata, and temporal scope. It is not a fetched page or an extracted fact.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, Protocol, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

JsonObject = dict[str, Any]
ErrorFingerprint = tuple[tuple[str, ...], str, str]
PathPart = str | int

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "source.schema.json"
CONTRACT_REGISTRY_PATH = REPOSITORY_ROOT / "contracts" / "README.md"
DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"

SOURCE_ID = "11111111-1111-4111-8111-111111111111"
SECOND_ORIGIN_ID = "22222222-2222-4222-8222-222222222222"
FIRST_MIRROR_ID = "33333333-3333-4333-8333-333333333333"
SECOND_MIRROR_ID = "44444444-4444-4444-8444-444444444444"
DISCOVERY_ID = "55555555-5555-4555-8555-555555555555"
REFERENCE_ID = "66666666-6666-4666-8666-666666666666"
UNKNOWN_ID = "77777777-7777-4777-8777-777777777777"

CROSS_FIELD_ANNOTATION = "x-nodetrust-cross-field-constraints"
STABLE_ORDERING_ANNOTATION = "x-nodetrust-stable-ordering"

VALIDITY_ORDER: JsonObject = {
    "operation": "date_time_not_before",
    "left": "validity.valid_to",
    "right": "validity.valid_from",
    "when": "both_non_null",
}
ORIGIN_IDENTITY: JsonObject = {
    "operation": "origin_contains_self_only",
    "source": "source_id",
    "derivation": "independence.derivation",
    "origins": "independence.origin_source_ids",
    "when": "origin",
}

STABLE_ORDERING: tuple[JsonObject, ...] = (
    {"path": "predicate_authority", "key": "predicate"},
    {"path": "independence.origin_source_ids", "key": "$value"},
    {"path": "independence.derived_from_source_ids", "key": "$value"},
    {"path": "coverage.jurisdictions", "key": "$value"},
    {"path": "coverage.languages", "key": "$value"},
)

ROOT_FIELDS = frozenset(
    {
        "source_id",
        "source_key",
        "source_version",
        "name",
        "kind",
        "adapter",
        "eligibility",
        "predicate_authority",
        "independence",
        "legal",
        "coverage",
        "validity",
        "status",
    }
)


class _ValidationFailure(Protocol):
    absolute_path: Iterable[str | int]
    validator: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationFailure]: ...


def _parse_rfc3339(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    if (
        re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})",
            value,
        )
        is None
    ):
        return None
    normalized = value[:-1] + "+00:00" if value[-1] in {"Z", "z"} else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except (OverflowError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else None


def _is_rfc3339_datetime(value: object) -> bool:
    return not isinstance(value, str) or _parse_rfc3339(value) is not None


def _load_schema() -> JsonObject:
    if not SCHEMA_PATH.is_file():
        pytest.skip(
            "CTR-023 behavioral cases await contracts/schema/source.schema.json; "
            "the explicit schema-presence test records the red boundary"
        )
    try:
        parsed: object = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        pytest.fail(f"CTR-023 schema must be readable JSON: {error}", pytrace=False)
    if not isinstance(parsed, dict):
        pytest.fail("CTR-023 schema root must be a JSON object", pytrace=False)
    return cast(JsonObject, parsed)


def _jsonschema_api() -> tuple[
    Callable[[object], None], Callable[..., object], Callable[[], object]
]:
    module = import_module("jsonschema")
    validator_class = getattr(module, "Draft202012Validator")
    check_schema = cast(Callable[[object], None], getattr(validator_class, "check_schema"))
    validator_factory = cast(Callable[..., object], validator_class)
    format_checker_factory = cast(Callable[[], object], getattr(module, "FormatChecker"))
    return check_schema, validator_factory, format_checker_factory


def _validator() -> _SchemaValidator:
    schema = _load_schema()
    check_schema, validator_factory, format_checker_factory = _jsonschema_api()
    check_schema(schema)
    format_checker = format_checker_factory()
    checks = cast(
        Callable[[str], Callable[[Callable[[object], bool]], object]],
        getattr(format_checker, "checks"),
    )
    checks("date-time")(_is_rfc3339_datetime)
    return cast(_SchemaValidator, validator_factory(schema, format_checker=format_checker))


def _schema_errors(instance: JsonObject) -> set[ErrorFingerprint]:
    return {
        (
            tuple(str(part) for part in error.absolute_path),
            str(error.validator),
            error.message,
        )
        for error in _validator().iter_errors(instance)
    }


def _object(value: object, label: str) -> JsonObject:
    assert isinstance(value, dict), f"{label} must be an object in the contract fixture"
    return cast(JsonObject, value)


def _array(value: object, label: str) -> list[Any]:
    assert isinstance(value, list), f"{label} must be an array in the contract fixture"
    return value


def _at_path(document: object, path: Sequence[PathPart]) -> object:
    current = document
    for part in path:
        if isinstance(part, int):
            current = _array(current, repr(path))[part]
        else:
            current = _object(current, repr(path))[part]
    return current


def _set_path(document: JsonObject, path: Sequence[PathPart], value: object) -> None:
    assert path
    parent = _at_path(document, path[:-1])
    final = path[-1]
    if isinstance(final, int):
        _array(parent, repr(path))[final] = value
    else:
        _object(parent, repr(path))[final] = value


def _delete_path(document: JsonObject, path: Sequence[PathPart]) -> None:
    assert path
    field = path[-1]
    assert isinstance(field, str)
    del _object(_at_path(document, path[:-1]), repr(path))[field]


_MISSING = object()


def _resolve(document: object, dotted_path: str) -> object:
    current = document
    for part in dotted_path.split("."):
        if not isinstance(current, dict) or part not in current:
            return _MISSING
        current = current[part]
    return current


def _ordering_errors(instance: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    for rule in STABLE_ORDERING:
        dotted_path = cast(str, rule["path"])
        key = cast(str, rule["key"])
        error_path = tuple(dotted_path.split("."))
        raw_values = _resolve(instance, dotted_path)
        if not isinstance(raw_values, list):
            errors.add((error_path, STABLE_ORDERING_ANNOTATION, "ordered value must be an array"))
            continue
        ordering_keys: list[str] = []
        malformed = False
        for value in raw_values:
            candidate = (
                value
                if key == "$value"
                else (value.get(key) if isinstance(value, dict) else _MISSING)
            )
            if not isinstance(candidate, str):
                malformed = True
                break
            ordering_keys.append(candidate)
        if malformed:
            errors.add((error_path, STABLE_ORDERING_ANNOTATION, "ordering keys must be strings"))
            continue
        if len(ordering_keys) != len(set(ordering_keys)):
            errors.add((error_path, STABLE_ORDERING_ANNOTATION, f"duplicate {key} value"))
        if ordering_keys != sorted(ordering_keys):
            errors.add((error_path, STABLE_ORDERING_ANNOTATION, f"must be sorted by {key}"))
    return errors


def _temporal_and_lineage_errors(instance: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    raw_validity = instance.get("validity")
    if not isinstance(raw_validity, dict):
        errors.add((("validity",), CROSS_FIELD_ANNOTATION, "validity must be an object"))
    else:
        valid_from = raw_validity.get("valid_from", _MISSING)
        valid_to = raw_validity.get("valid_to", _MISSING)
        parsed_from = _parse_rfc3339(valid_from)
        parsed_to = _parse_rfc3339(valid_to)
        if valid_from is not None and parsed_from is None:
            errors.add((("validity", "valid_from"), CROSS_FIELD_ANNOTATION, "invalid valid_from"))
        if valid_to is not None and parsed_to is None:
            errors.add((("validity", "valid_to"), CROSS_FIELD_ANNOTATION, "invalid valid_to"))
        if parsed_from is not None and parsed_to is not None and parsed_to < parsed_from:
            errors.add(
                (
                    ("validity", "valid_to"),
                    CROSS_FIELD_ANNOTATION,
                    "valid_to must not precede valid_from",
                )
            )

    raw_independence = instance.get("independence")
    if not isinstance(raw_independence, dict):
        errors.add((("independence",), CROSS_FIELD_ANNOTATION, "independence must be an object"))
    elif raw_independence.get("derivation") == "origin":
        source_id = instance.get("source_id")
        origins = raw_independence.get("origin_source_ids")
        derived = raw_independence.get("derived_from_source_ids")
        if not isinstance(source_id, str) or origins != [source_id] or derived != []:
            errors.add(
                (
                    ("independence", "origin_source_ids"),
                    CROSS_FIELD_ANNOTATION,
                    "an origin must name only itself and have no upstream source",
                )
            )
    return errors


def _runtime_errors(instance: JsonObject) -> set[ErrorFingerprint]:
    """Apply non-JSON-Schema comparisons without trusting instance shape."""
    return _ordering_errors(instance) | _temporal_and_lineage_errors(instance)


def _contract_errors(instance: JsonObject) -> set[ErrorFingerprint]:
    return _schema_errors(instance) | _runtime_errors(instance)


def _format_errors(errors: set[ErrorFingerprint]) -> str:
    return "\n".join(repr(error) for error in sorted(errors))


def _assert_accepted(instance: JsonObject) -> None:
    errors = _contract_errors(instance)
    assert not errors, "CTR-023 unexpectedly rejected a Source:\n" + _format_errors(errors)


def _assert_new_schema_error(
    valid: JsonObject,
    invalid: JsonObject,
    expected_path: Sequence[PathPart] | None = None,
) -> None:
    baseline = _schema_errors(valid)
    assert not baseline, "valid Source fixture has schema errors:\n" + _format_errors(baseline)
    new_errors = _schema_errors(invalid) - baseline
    assert new_errors, "invalid Source introduced no JSON Schema error"
    if expected_path is not None:
        normalized = tuple(str(part) for part in expected_path)
        assert any(path[: len(normalized)] == normalized for path, _, _ in new_errors), (
            f"expected an error at {normalized!r}; got:\n{_format_errors(new_errors)}"
        )


def _assert_new_contract_error(
    valid: JsonObject,
    invalid: JsonObject,
    expected_path: Sequence[PathPart] | None = None,
) -> None:
    baseline = _contract_errors(valid)
    assert not baseline, "valid Source fixture has contract errors:\n" + _format_errors(baseline)
    new_errors = _contract_errors(invalid) - baseline
    assert new_errors, "invalid Source introduced no schema or runtime-contract error"
    if expected_path is not None:
        normalized = tuple(str(part) for part in expected_path)
        assert any(path[: len(normalized)] == normalized for path, _, _ in new_errors), (
            f"expected an error at {normalized!r}; got:\n{_format_errors(new_errors)}"
        )


def _primary_source() -> JsonObject:
    return {
        "source_id": SOURCE_ID,
        "source_key": "gleif",
        "source_version": 1,
        "name": "Global Legal Entity Identifier Foundation",
        "kind": "registry",
        "adapter": {
            "adapter_id": "gleif",
            "adapter_version": "1.0.0",
            "transport": "rest",
        },
        "eligibility": {
            "source_class": "primary",
            "producer_use": "evidence",
            "policy_version": "source-policy-v1",
            "reason": "approved_public_primary",
        },
        "predicate_authority": [
            {"predicate": "IDENTIFIED_BY", "authority": "authoritative"},
            {"predicate": "OWNS", "authority": "authoritative"},
        ],
        "independence": {
            "state": "known",
            "derivation": "origin",
            "independence_group": "registry:gleif",
            "source_family": "gleif",
            "origin_source_ids": [SOURCE_ID],
            "derived_from_source_ids": [],
            "assessment_method": "declared",
            "policy_version": "independence-policy-v1",
            "unknown_reason": None,
        },
        "legal": {
            "access": {
                "classification": "public",
                "content_login_required": False,
                "terms_url": "https://www.gleif.org/en/meta/lei-data-terms-of-use",
            },
            "licence": {
                "state": "known",
                "identifier": "CC0-1.0",
                "name": "Creative Commons CC0 1.0",
                "terms_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                "redistribution": "permitted",
                "retention": "project_lifetime",
                "attribution_required": False,
                "unknown_reason": None,
            },
            "robots": {
                "state": "not_applicable",
                "checked_at": None,
                "user_agent": None,
                "unknown_reason": None,
            },
            "terms": {
                "status": "accepted",
                "url": "https://www.gleif.org/en/meta/lei-data-terms-of-use",
                "version": "2026-01",
                "reviewed_at": "2026-09-08T00:00:00Z",
                "unknown_reason": None,
            },
        },
        "coverage": {
            "jurisdiction_scope": "global",
            "jurisdictions": [],
            "jurisdiction_unknown_reason": None,
            "languages": ["en"],
            "language_unknown_reason": None,
        },
        "validity": {
            "valid_from": "2026-09-08T00:00:00Z",
            "valid_from_unknown_reason": None,
            "valid_to": None,
            "valid_to_state": "open",
            "valid_to_unknown_reason": None,
        },
        "status": {"state": "active", "reason": None},
    }


def _discovery_source() -> JsonObject:
    source = _primary_source()
    source.update(
        {
            "source_id": DISCOVERY_ID,
            "source_key": "tavily-search",
            "name": "Tavily search leads",
            "kind": "search",
            "adapter": {
                "adapter_id": "web-search",
                "adapter_version": "1.0.0",
                "transport": "search",
            },
            "eligibility": {
                "source_class": "discovery",
                "producer_use": "lead_only",
                "policy_version": "source-policy-v1",
                "reason": "search_results_require_underlying_document",
            },
            "predicate_authority": [],
            "independence": {
                "state": "known",
                "derivation": "origin",
                "independence_group": "discovery:tavily",
                "source_family": "tavily",
                "origin_source_ids": [DISCOVERY_ID],
                "derived_from_source_ids": [],
                "assessment_method": "declared",
                "policy_version": "independence-policy-v1",
                "unknown_reason": None,
            },
            "coverage": {
                "jurisdiction_scope": "unknown",
                "jurisdictions": [],
                "jurisdiction_unknown_reason": "search_index_scope_not_declared",
                "languages": [],
                "language_unknown_reason": "search_index_languages_not_declared",
            },
        }
    )
    licence = _object(_object(source["legal"], "legal")["licence"], "licence")
    licence.update(
        {
            "identifier": "custom:tavily-api",
            "name": "Tavily API terms",
            "terms_url": "https://tavily.com/terms",
            "redistribution": "metadata_only",
            "retention": "metadata_only",
            "attribution_required": True,
        }
    )
    return source


def _reference_source() -> JsonObject:
    source = _primary_source()
    source.update(
        {
            "source_id": REFERENCE_ID,
            "source_key": "opensanctions",
            "name": "OpenSanctions reference dataset",
            "kind": "reference_aggregator",
            "adapter": None,
            "eligibility": {
                "source_class": "reference",
                "producer_use": "forbidden",
                "policy_version": "source-policy-v1",
                "reason": "sealed_evaluation_reference_only",
            },
            "predicate_authority": [],
            "independence": {
                "state": "known",
                "derivation": "aggregated",
                "independence_group": "aggregator:opensanctions",
                "source_family": "opensanctions",
                "origin_source_ids": [SOURCE_ID, SECOND_ORIGIN_ID],
                "derived_from_source_ids": [SOURCE_ID, SECOND_ORIGIN_ID],
                "assessment_method": "declared",
                "policy_version": "independence-policy-v1",
                "unknown_reason": None,
            },
            "status": {"state": "ineligible", "reason": "reference_only"},
        }
    )
    licence = _object(_object(source["legal"], "legal")["licence"], "licence")
    licence.update(
        {
            "identifier": "custom:opensanctions",
            "name": "OpenSanctions data licence",
            "terms_url": "https://www.opensanctions.org/docs/about/licensing/",
            "redistribution": "restricted",
            "retention": "restricted",
            "attribution_required": True,
        }
    )
    terms = _object(_object(source["legal"], "legal")["terms"], "terms")
    terms["status"] = "restricted"
    return source


def _mirror_source(source_id: str, source_key: str) -> JsonObject:
    source = _primary_source()
    source.update(
        {
            "source_id": source_id,
            "source_key": source_key,
            "name": f"GLEIF mirror {source_key}",
            "kind": "website",
            "adapter": {
                "adapter_id": "web-fetch",
                "adapter_version": "1.0.0",
                "transport": "html",
            },
            "eligibility": {
                "source_class": "corroborating",
                "producer_use": "evidence",
                "policy_version": "source-policy-v1",
                "reason": "approved_public_mirror",
            },
            "predicate_authority": [{"predicate": "IDENTIFIED_BY", "authority": "corroborating"}],
            "independence": {
                "state": "known",
                "derivation": "mirror",
                "independence_group": "registry:gleif",
                "source_family": "gleif-mirrors",
                "origin_source_ids": [SOURCE_ID],
                "derived_from_source_ids": [SOURCE_ID],
                "assessment_method": "attribution",
                "policy_version": "independence-policy-v1",
                "unknown_reason": None,
            },
        }
    )
    robots = _object(_object(source["legal"], "legal")["robots"], "robots")
    robots.update(
        {
            "state": "respected",
            "checked_at": "2026-09-08T00:00:00Z",
            "user_agent": "NodeTrust/1.0",
        }
    )
    return source


def _unknown_ineligible_source() -> JsonObject:
    source = _primary_source()
    source.update(
        {
            "source_id": UNKNOWN_ID,
            "source_key": "unreviewed-public-web",
            "name": "Unreviewed public website",
            "kind": "website",
            "adapter": None,
            "eligibility": {
                "source_class": "corroborating",
                "producer_use": "forbidden",
                "policy_version": "source-policy-v1",
                "reason": "legal_and_lineage_review_incomplete",
            },
            "predicate_authority": [],
            "independence": {
                "state": "unknown",
                "derivation": "unknown",
                "independence_group": None,
                "source_family": None,
                "origin_source_ids": [],
                "derived_from_source_ids": [],
                "assessment_method": "unknown",
                "policy_version": "independence-policy-v1",
                "unknown_reason": "origin_lineage_not_established",
            },
            "coverage": {
                "jurisdiction_scope": "unknown",
                "jurisdictions": [],
                "jurisdiction_unknown_reason": "jurisdiction_scope_not_reviewed",
                "languages": [],
                "language_unknown_reason": "language_scope_not_reviewed",
            },
            "validity": {
                "valid_from": None,
                "valid_from_unknown_reason": "approval_start_not_recorded",
                "valid_to": None,
                "valid_to_state": "unknown",
                "valid_to_unknown_reason": "eligibility_review_pending",
            },
            "status": {"state": "ineligible", "reason": "review_incomplete"},
        }
    )
    legal = _object(source["legal"], "legal")
    legal["licence"] = {
        "state": "unknown",
        "identifier": None,
        "name": None,
        "terms_url": None,
        "redistribution": "unknown",
        "retention": "unknown",
        "attribution_required": None,
        "unknown_reason": "licence_not_reviewed",
    }
    legal["robots"] = {
        "state": "unknown",
        "checked_at": None,
        "user_agent": None,
        "unknown_reason": "robots_policy_not_checked",
    }
    legal["terms"] = {
        "status": "unknown",
        "url": None,
        "version": None,
        "reviewed_at": None,
        "unknown_reason": "terms_not_reviewed",
    }
    return source


def _iter_references(value: object) -> Iterable[str]:
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "$ref" and isinstance(child, str):
                yield child
            else:
                yield from _iter_references(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_references(child)


def _schema_at(schema: JsonObject, path: Sequence[str]) -> JsonObject:
    current: object = schema
    for part in path:
        assert isinstance(current, dict) and part in current, (
            f"CTR-023 schema must expose {'.'.join(path)}"
        )
        current = current[part]
    assert isinstance(current, dict), f"CTR-023 schema node {'.'.join(path)} must be an object"
    return cast(JsonObject, current)


def test_ctr_023_source_schema_exists_as_the_registered_type_source() -> None:
    assert SCHEMA_PATH.is_file(), (
        "CTR-023 requires contracts/schema/source.schema.json; a runtime Source class cannot "
        "substitute for the missing contract"
    )


def test_ctr_023_contract_registry_names_the_source_schema() -> None:
    registry = CONTRACT_REGISTRY_PATH.read_text(encoding="utf-8")
    matching_lines = [line for line in registry.splitlines() if "source.schema.json" in line]
    assert len(matching_lines) == 1
    assert "CTR-023" in matching_lines[0]


def test_ctr_023_runtime_helpers_are_total_and_fail_closed() -> None:
    valid_sources = (
        _primary_source(),
        _discovery_source(),
        _reference_source(),
        _mirror_source(FIRST_MIRROR_ID, "gleif-mirror-a"),
        _unknown_ineligible_source(),
    )
    for source in valid_sources:
        assert not _runtime_errors(source)

    empty: JsonObject = {}
    wrong_validity = _primary_source()
    wrong_validity["validity"] = []
    wrong_authority = _primary_source()
    wrong_authority["predicate_authority"] = {}
    malformed_authority = _primary_source()
    malformed_authority["predicate_authority"] = [7]
    wrong_independence = _primary_source()
    wrong_independence["independence"] = "independent"
    malformed_time = _primary_source()
    _object(malformed_time["validity"], "validity")["valid_to"] = "tomorrow"
    reversed_time = _primary_source()
    _object(reversed_time["validity"], "validity").update(
        {"valid_to": "2026-09-07T00:00:00Z", "valid_to_state": "known"}
    )
    wrong_origin = _primary_source()
    _object(wrong_origin["independence"], "independence")["origin_source_ids"] = [SECOND_ORIGIN_ID]
    duplicate_authority = _primary_source()
    authorities = _array(duplicate_authority["predicate_authority"], "predicate authority")
    authorities.append(deepcopy(authorities[0]))
    unordered_authority = _primary_source()
    _array(unordered_authority["predicate_authority"], "predicate authority").reverse()

    malformed_cases = (
        empty,
        wrong_validity,
        wrong_authority,
        malformed_authority,
        wrong_independence,
        malformed_time,
        reversed_time,
        wrong_origin,
        duplicate_authority,
        unordered_authority,
    )
    for source in malformed_cases:
        assert _runtime_errors(source)

    assert _parse_rfc3339(None) is None
    assert _parse_rfc3339(7) is None
    assert _parse_rfc3339("") is None
    assert _parse_rfc3339("2026-09-08") is None
    assert _parse_rfc3339("2026-02-30T00:00:00Z") is None
    assert _parse_rfc3339("2026-09-08T00:00:00Z") is not None


@settings(max_examples=35, deadline=None)
@given(
    start_offset=st.integers(min_value=1, max_value=2_000_000_000),
    earlier_by=st.integers(min_value=1, max_value=86_400),
)
def test_ctr_023_runtime_interval_helper_rejects_every_reversed_pair(
    start_offset: int, earlier_by: int
) -> None:
    epoch = datetime(2000, 1, 1, tzinfo=timezone.utc)
    start = epoch + timedelta(seconds=start_offset)
    end = start - timedelta(seconds=earlier_by)
    source = _primary_source()
    _object(source["validity"], "validity").update(
        {
            "valid_from": start.isoformat().replace("+00:00", "Z"),
            "valid_to": end.isoformat().replace("+00:00", "Z"),
            "valid_to_state": "known",
        }
    )
    errors = _runtime_errors(source)
    assert any(path == ("validity", "valid_to") for path, _, _ in errors)


def test_ctr_023_is_an_offline_closed_draft_2020_12_schema() -> None:
    schema = _load_schema()
    check_schema, _, _ = _jsonschema_api()
    check_schema(schema)
    assert schema.get("$schema") == DRAFT_2020_12
    assert schema.get("$id") == "https://nodetrust.local/schema/source.schema.json"
    assert schema.get("title") == "Source"
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False
    properties = schema.get("properties")
    required = schema.get("required")
    assert isinstance(properties, dict)
    assert isinstance(required, list)
    assert set(properties) == ROOT_FIELDS
    assert set(required) == ROOT_FIELDS
    remote_refs = [
        reference for reference in _iter_references(schema) if not reference.startswith("#")
    ]
    assert not remote_refs, f"CTR-023 must validate offline; remote references: {remote_refs!r}"


def test_ctr_023_declares_runtime_ordering_and_origin_constraints() -> None:
    schema = _load_schema()
    constraints = schema.get(CROSS_FIELD_ANNOTATION)
    ordering = schema.get(STABLE_ORDERING_ANNOTATION)
    assert isinstance(constraints, list)
    assert isinstance(ordering, list)
    assert VALIDITY_ORDER in constraints
    assert ORIGIN_IDENTITY in constraints
    assert ordering == list(STABLE_ORDERING)


@pytest.mark.parametrize(
    "source",
    (
        _primary_source(),
        _discovery_source(),
        _reference_source(),
        _mirror_source(FIRST_MIRROR_ID, "gleif-mirror-a"),
        _unknown_ineligible_source(),
    ),
    ids=("primary", "discovery", "reference", "mirror", "explicit-unknown"),
)
def test_ctr_023_accepts_explicit_source_eligibility_classes(source: JsonObject) -> None:
    _assert_accepted(source)


def test_ctr_023_keeps_identity_stable_across_source_versions() -> None:
    first = _primary_source()
    second = deepcopy(first)
    second["source_version"] = 2
    _object(second["adapter"], "adapter")["adapter_version"] = "1.1.0"
    _assert_accepted(first)
    _assert_accepted(second)
    assert first["source_id"] == second["source_id"]
    assert first["source_key"] == second["source_key"]

    properties = _object(_load_schema().get("properties"), "schema properties")
    for field in ("source_id", "source_key", "source_version"):
        assert _object(properties.get(field), field).get("readOnly") is True


@pytest.mark.parametrize(
    ("path", "invalid_value"),
    (
        (("source_id",), "not-a-uuid"),
        (("source_key",), "Open Sanctions"),
        (("source_version",), 0),
        (("source_version",), 1.5),
        (("source_version",), True),
        (("kind",), "social_media_guess"),
        (("adapter", "transport"), "direct-research-mcp"),
        (("predicate_authority", 0, "predicate"), "*"),
        (("predicate_authority", 0, "predicate"), "owns"),
        (("coverage", "jurisdictions"), ["UK"]),
        (("coverage", "languages"), ["not_a_language"]),
        (("validity", "valid_from"), "2026-09-08"),
        (("validity", "valid_to"), "someday"),
        (("legal", "access", "content_login_required"), True),
        (("legal", "access", "classification"), "paywalled"),
        (("legal", "licence", "terms_url"), "not a uri"),
        (("legal", "terms", "reviewed_at"), "yesterday"),
    ),
)
def test_ctr_023_rejects_malformed_identity_policy_and_legal_values(
    path: tuple[PathPart, ...], invalid_value: object
) -> None:
    valid = _primary_source()
    invalid = deepcopy(valid)
    _set_path(invalid, path, invalid_value)
    _assert_new_schema_error(valid, invalid, path)


@pytest.mark.parametrize(
    "path",
    (
        ("source_key",),
        ("name",),
        ("adapter", "adapter_id"),
        ("adapter", "adapter_version"),
        ("eligibility", "policy_version"),
        ("eligibility", "reason"),
        ("predicate_authority", 0, "predicate"),
        ("independence", "independence_group"),
        ("independence", "source_family"),
        ("independence", "policy_version"),
        ("legal", "licence", "name"),
        ("legal", "terms", "version"),
        ("status", "state"),
    ),
)
@pytest.mark.parametrize("blank", ("", "   "))
def test_ctr_023_rejects_blank_identifiers_and_reasons(
    path: tuple[PathPart, ...], blank: str
) -> None:
    valid = _primary_source()
    invalid = deepcopy(valid)
    _set_path(invalid, path, blank)
    _assert_new_schema_error(valid, invalid, path)


@pytest.mark.parametrize(
    "path",
    (
        ("source_id",),
        ("source_key",),
        ("source_version",),
        ("name",),
        ("kind",),
        ("adapter",),
        ("eligibility",),
        ("predicate_authority",),
        ("independence",),
        ("legal",),
        ("coverage",),
        ("validity",),
        ("status",),
        ("adapter", "adapter_id"),
        ("adapter", "adapter_version"),
        ("eligibility", "source_class"),
        ("eligibility", "producer_use"),
        ("eligibility", "policy_version"),
        ("eligibility", "reason"),
        ("independence", "state"),
        ("independence", "derivation"),
        ("independence", "origin_source_ids"),
        ("independence", "derived_from_source_ids"),
        ("independence", "assessment_method"),
        ("independence", "policy_version"),
        ("independence", "independence_group"),
        ("independence", "source_family"),
        ("independence", "unknown_reason"),
        ("predicate_authority", 0, "predicate"),
        ("predicate_authority", 0, "authority"),
        ("legal", "access"),
        ("legal", "access", "classification"),
        ("legal", "access", "content_login_required"),
        ("legal", "access", "terms_url"),
        ("legal", "licence"),
        ("legal", "licence", "state"),
        ("legal", "licence", "identifier"),
        ("legal", "licence", "name"),
        ("legal", "licence", "terms_url"),
        ("legal", "licence", "redistribution"),
        ("legal", "licence", "retention"),
        ("legal", "licence", "attribution_required"),
        ("legal", "licence", "unknown_reason"),
        ("legal", "robots"),
        ("legal", "robots", "state"),
        ("legal", "robots", "checked_at"),
        ("legal", "robots", "user_agent"),
        ("legal", "robots", "unknown_reason"),
        ("legal", "terms"),
        ("legal", "terms", "status"),
        ("legal", "terms", "url"),
        ("legal", "terms", "version"),
        ("legal", "terms", "reviewed_at"),
        ("legal", "terms", "unknown_reason"),
        ("coverage", "jurisdiction_scope"),
        ("coverage", "jurisdictions"),
        ("coverage", "jurisdiction_unknown_reason"),
        ("coverage", "languages"),
        ("coverage", "language_unknown_reason"),
        ("validity", "valid_from"),
        ("validity", "valid_from_unknown_reason"),
        ("validity", "valid_to"),
        ("validity", "valid_to_state"),
        ("validity", "valid_to_unknown_reason"),
        ("status", "state"),
        ("status", "reason"),
    ),
)
def test_ctr_023_requires_each_source_boundary_component(path: tuple[PathPart, ...]) -> None:
    valid = _primary_source()
    invalid = deepcopy(valid)
    _delete_path(invalid, path)
    _assert_new_schema_error(valid, invalid, path[:-1])


@pytest.mark.parametrize(
    ("path", "invalid_value"),
    (
        (("eligibility", "producer_use"), "lead_only"),
        (("eligibility", "source_class"), "reference"),
        (("adapter",), None),
        (("predicate_authority",), []),
        (("status", "state"), "ineligible"),
        (("legal", "licence", "retention"), "restricted"),
        (("legal", "terms", "status"), "restricted"),
    ),
)
def test_ctr_023_rejects_primary_evidence_with_ineligible_policy(
    path: tuple[PathPart, ...], invalid_value: object
) -> None:
    valid = _primary_source()
    invalid = deepcopy(valid)
    _set_path(invalid, path, invalid_value)
    _assert_new_schema_error(valid, invalid, path[:-1])


def test_ctr_023_search_results_are_discovery_leads_never_evidence() -> None:
    valid = _discovery_source()
    invalid = deepcopy(valid)
    _object(invalid["eligibility"], "eligibility")["producer_use"] = "evidence"
    _assert_new_schema_error(valid, invalid, ("eligibility",))

    authority_claim = deepcopy(valid)
    authority_claim["predicate_authority"] = [{"predicate": "OWNS", "authority": "authoritative"}]
    _assert_new_schema_error(valid, authority_claim, ("predicate_authority",))

    primary = _primary_source()
    global_score = deepcopy(primary)
    global_score["global_trust_score"] = 100
    _assert_new_schema_error(primary, global_score, ())


def test_ctr_023_reference_aggregators_have_no_producer_adapter() -> None:
    valid = _reference_source()
    _assert_accepted(valid)

    for producer_use in ("evidence", "lead_only"):
        invalid = deepcopy(valid)
        _object(invalid["eligibility"], "eligibility")["producer_use"] = producer_use
        _assert_new_schema_error(valid, invalid, ("eligibility",))

    registered = deepcopy(valid)
    registered["adapter"] = {
        "adapter_id": "opensanctions",
        "adapter_version": "1.0.0",
        "transport": "rest",
    }
    _assert_new_schema_error(valid, registered, ("adapter",))


@pytest.mark.parametrize(
    "source_key",
    ("opensanctions", "financial-crime-screening-mcp", "prelinked-sanctions-graph"),
)
def test_ctr_023_named_reference_backdoors_cannot_be_producer_sources(
    source_key: str,
) -> None:
    valid = _primary_source()
    invalid = deepcopy(valid)
    invalid["source_key"] = source_key
    invalid["kind"] = "reference_aggregator"
    _assert_new_schema_error(valid, invalid, ())


def test_ctr_023_mirrors_retain_the_origin_independence_group() -> None:
    first = _mirror_source(FIRST_MIRROR_ID, "gleif-mirror-a")
    second = _mirror_source(SECOND_MIRROR_ID, "gleif-mirror-b")
    _assert_accepted(first)
    _assert_accepted(second)
    first_lineage = _object(first["independence"], "independence")
    second_lineage = _object(second["independence"], "independence")
    assert first_lineage["independence_group"] == second_lineage["independence_group"]
    assert first_lineage["origin_source_ids"] == second_lineage["origin_source_ids"]

    for field in (
        "independence_group",
        "source_family",
        "origin_source_ids",
        "derived_from_source_ids",
    ):
        invalid = deepcopy(first)
        del _object(invalid["independence"], "independence")[field]
        _assert_new_schema_error(first, invalid, ("independence",))


def test_ctr_023_unknown_lineage_and_legal_metadata_are_explicit_and_ineligible() -> None:
    valid = _unknown_ineligible_source()
    _assert_accepted(valid)

    for path in (
        ("independence", "unknown_reason"),
        ("legal", "licence", "unknown_reason"),
        ("legal", "robots", "unknown_reason"),
        ("legal", "terms", "unknown_reason"),
        ("coverage", "jurisdiction_unknown_reason"),
        ("coverage", "language_unknown_reason"),
        ("validity", "valid_from_unknown_reason"),
        ("validity", "valid_to_unknown_reason"),
    ):
        invalid = deepcopy(valid)
        _set_path(invalid, path, None)
        _assert_new_schema_error(valid, invalid, path)


def test_ctr_023_validity_distinguishes_open_closed_and_unknown_ends() -> None:
    open_source = _primary_source()
    _assert_accepted(open_source)

    closed_source = _primary_source()
    _object(closed_source["validity"], "validity").update(
        {
            "valid_to": "2026-10-08T00:00:00Z",
            "valid_to_state": "known",
            "valid_to_unknown_reason": None,
        }
    )
    closed_source["status"] = {"state": "retired", "reason": "policy_withdrawn"}
    _assert_accepted(closed_source)

    unknown_source = _unknown_ineligible_source()
    _assert_accepted(unknown_source)

    contradictory = deepcopy(open_source)
    _object(contradictory["validity"], "validity")["valid_to_state"] = "known"
    _assert_new_schema_error(open_source, contradictory, ("validity",))


def test_ctr_023_runtime_rejects_a_reversed_validity_interval() -> None:
    valid = _primary_source()
    invalid = deepcopy(valid)
    _object(invalid["validity"], "validity").update(
        {"valid_to": "2026-09-07T00:00:00Z", "valid_to_state": "known"}
    )
    _assert_new_contract_error(valid, invalid, ("validity", "valid_to"))


@pytest.mark.parametrize("state", ("ineligible", "suspended", "retired"))
def test_ctr_023_non_active_status_requires_a_reason(state: str) -> None:
    valid = _primary_source()
    invalid = deepcopy(valid)
    invalid["status"] = {"state": state, "reason": None}
    _assert_new_schema_error(valid, invalid, ("status",))

    active_with_reason = deepcopy(valid)
    active_with_reason["status"] = {"state": "active", "reason": "secret_exception"}
    _assert_new_schema_error(valid, active_with_reason, ("status",))


@pytest.mark.parametrize(
    "path",
    (
        (),
        ("adapter",),
        ("eligibility",),
        ("predicate_authority", 0),
        ("independence",),
        ("legal",),
        ("legal", "access"),
        ("legal", "licence"),
        ("legal", "robots"),
        ("legal", "terms"),
        ("coverage",),
        ("validity",),
        ("status",),
    ),
)
def test_ctr_023_closes_every_source_contract_object(path: tuple[PathPart, ...]) -> None:
    valid = _primary_source()
    invalid = deepcopy(valid)
    _object(_at_path(invalid, path), repr(path))["uncontracted_field"] = "must-not-pass"
    _assert_new_schema_error(valid, invalid, path)


def test_ctr_023_declares_finite_identity_lineage_and_scope_bounds() -> None:
    schema = _load_schema()
    bounded_nodes = (
        _schema_at(schema, ("properties", "source_key")),
        _schema_at(schema, ("properties", "name")),
        _schema_at(schema, ("properties", "predicate_authority")),
        _schema_at(
            schema,
            (
                "properties",
                "independence",
                "properties",
                "origin_source_ids",
            ),
        ),
        _schema_at(
            schema,
            (
                "properties",
                "independence",
                "properties",
                "derived_from_source_ids",
            ),
        ),
        _schema_at(schema, ("properties", "coverage", "properties", "jurisdictions")),
        _schema_at(schema, ("properties", "coverage", "properties", "languages")),
    )
    for node in bounded_nodes:
        bound = node.get("maxLength", node.get("maxItems"))
        assert isinstance(bound, int) and not isinstance(bound, bool) and 0 < bound <= 10_000

    source_version = _schema_at(schema, ("properties", "source_version"))
    maximum = source_version.get("maximum")
    assert isinstance(maximum, int) and not isinstance(maximum, bool) and maximum > 0


@pytest.mark.parametrize(
    "path",
    (
        ("predicate_authority",),
        ("independence", "origin_source_ids"),
        ("independence", "derived_from_source_ids"),
        ("coverage", "jurisdictions"),
        ("coverage", "languages"),
    ),
)
def test_ctr_023_rejects_duplicate_or_unstable_scope_values(path: tuple[str, ...]) -> None:
    valid = _mirror_source(FIRST_MIRROR_ID, "gleif-mirror-a")
    invalid = deepcopy(valid)
    values = _array(_at_path(invalid, path), repr(path))
    if not values:
        duplicate_value = "GB" if path == ("coverage", "jurisdictions") else SOURCE_ID
        values.extend([duplicate_value, duplicate_value])
    elif isinstance(values[0], dict):
        duplicate = deepcopy(values[0])
        _object(duplicate, "duplicate authority")["authority"] = "authoritative"
        values.append(duplicate)
    else:
        values.append(values[0])
    _assert_new_contract_error(valid, invalid, path)
