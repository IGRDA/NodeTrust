"""Closed request/result boundary for the CTR-017 PROFILE query."""

from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Sequence
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, Protocol, cast

import pytest

JsonObject = dict[str, Any]
PathPart = str | int
ErrorFingerprint = tuple[tuple[str, ...], str, str]

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "query_profile.schema.json"
CONTRACT_REGISTRY_PATH = REPOSITORY_ROOT / "contracts" / "README.md"
FACT_SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "fact.schema.json"
CITATION_SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "citation_chain.schema.json"

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
SCHEMA_ID = "https://nodetrust.local/schema/query_profile.schema.json"
FACT_SCHEMA_ID = "https://nodetrust.local/schema/fact.schema.json"
CITATION_SCHEMA_ID = "https://nodetrust.local/schema/citation_chain.schema.json"
CITATION_ID_REF = f"{CITATION_SCHEMA_ID}#/$defs/uuid"

ENTITY_ID = "10000000-0000-4000-8000-000000000017"
OBJECT_ID = "20000000-0000-4000-8000-000000000017"
FACT_ID = "30000000-0000-4000-8000-000000000017"
EVIDENCE_ID = "40000000-0000-4000-8000-000000000017"
RUN_ID = "50000000-0000-4000-8000-000000000017"
SOURCE_ID = "60000000-0000-4000-8000-000000000017"
CITATION_CHAIN_ID = "70000000-0000-4000-8000-000000000017"

PROFILE_AS_OF_CONSTRAINT: JsonObject = {
    "id": "profile-as-of-selection",
    "operation": "select-active-facts-at-as-of",
    "as_of": "/as_of",
    "facts": "/accepted_facts/*/fact",
    "required_status": "accepted",
    "valid_from": "/accepted_facts/*/fact/valid_from",
    "valid_to": "/accepted_facts/*/fact/valid_to",
}

CITATION_REFERENCE_CONSTRAINT: JsonObject = {
    "id": "profile-citation-reference",
    "operation": "references-existing-citation-chain",
    "references": "/accepted_facts/*/citation_chain_refs",
    "target_contract": "CTR-034",
    "target_schema": CITATION_SCHEMA_ID,
    "target_identity": "/citation_chain_id",
}

EXPECTED_RUNTIME_CONSTRAINTS = (
    PROFILE_AS_OF_CONSTRAINT,
    CITATION_REFERENCE_CONSTRAINT,
)

_DELETE = object()


class _ValidationFailure(Protocol):
    absolute_path: Iterable[str | int]
    validator: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationFailure]: ...


def _load_json_object(path: Path, label: str) -> JsonObject:
    try:
        parsed: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        pytest.fail(f"{label} must be readable JSON: {error}", pytrace=False)
    if not isinstance(parsed, dict):
        pytest.fail(f"{label} root must be a JSON object", pytrace=False)
    return cast(JsonObject, parsed)


def _load_schema() -> JsonObject:
    if not SCHEMA_PATH.is_file():
        pytest.skip(
            "CTR-017 behavioral cases await contracts/schema/query_profile.schema.json; "
            "the explicit schema-presence test records the red boundary"
        )
    return _load_json_object(SCHEMA_PATH, "CTR-017 schema")


def _jsonschema_api() -> tuple[
    Callable[[object], None], Callable[..., object], Callable[[], object]
]:
    module = import_module("jsonschema")
    validator_class = getattr(module, "Draft202012Validator")
    check_schema = cast(Callable[[object], None], getattr(validator_class, "check_schema"))
    validator_factory = cast(Callable[..., object], validator_class)
    format_checker_factory = cast(Callable[[], object], getattr(module, "FormatChecker"))
    return check_schema, validator_factory, format_checker_factory


def _offline_registry() -> object:
    module = import_module("referencing")
    registry_factory = cast(Callable[[], object], getattr(module, "Registry"))
    resource_class = getattr(module, "Resource")
    from_contents = cast(Callable[[object], object], getattr(resource_class, "from_contents"))
    registry = registry_factory()
    for schema_id, path, label in (
        (FACT_SCHEMA_ID, FACT_SCHEMA_PATH, "CTR-005 Fact schema"),
        (CITATION_SCHEMA_ID, CITATION_SCHEMA_PATH, "CTR-034 CitationChain schema"),
    ):
        with_resource = cast(Callable[[str, object], object], getattr(registry, "with_resource"))
        registry = with_resource(schema_id, from_contents(_load_json_object(path, label)))
    return registry


def _validator() -> _SchemaValidator:
    schema = _load_schema()
    check_schema, validator_factory, format_checker_factory = _jsonschema_api()
    check_schema(schema)
    return cast(
        _SchemaValidator,
        validator_factory(
            schema,
            format_checker=format_checker_factory(),
            registry=_offline_registry(),
        ),
    )


def _schema_errors(instance: object) -> set[ErrorFingerprint]:
    return {
        (
            tuple(str(part) for part in error.absolute_path),
            str(error.validator),
            error.message,
        )
        for error in _validator().iter_errors(instance)
    }


def _assert_valid(instance: object) -> None:
    errors = _schema_errors(instance)
    assert not errors, "CTR-017 valid PROFILE document rejected:\n" + "\n".join(
        f"{path}: {validator}: {message}" for path, validator, message in sorted(errors)
    )


def _assert_invalid(instance: object) -> None:
    assert _schema_errors(instance), f"CTR-017 malformed PROFILE document accepted: {instance!r}"


def _object(value: object, label: str) -> JsonObject:
    assert isinstance(value, dict), f"{label} must be an object in the contract fixture"
    return cast(JsonObject, value)


def _array(value: object, label: str) -> list[Any]:
    assert isinstance(value, list), f"{label} must be an array in the contract fixture"
    return value


def _changed(document: JsonObject, path: Sequence[PathPart], value: object) -> JsonObject:
    assert path
    result = copy.deepcopy(document)
    current: object = result
    for part in path[:-1]:
        current = (
            _array(current, repr(path))[part]
            if isinstance(part, int)
            else _object(current, repr(path))[part]
        )
    final = path[-1]
    if isinstance(final, int):
        target = _array(current, repr(path))
        target.pop(final) if value is _DELETE else target.__setitem__(final, value)
    else:
        target_object = _object(current, repr(path))
        target_object.pop(final, None) if value is _DELETE else target_object.__setitem__(
            final, value
        )
    return result


def _runtime_constraint(schema: object, constraint_id: str) -> JsonObject | None:
    if not isinstance(schema, dict):
        return None
    candidates = schema.get("x-nodetrust-runtime-constraints")
    if not isinstance(candidates, list):
        return None
    matches = [
        cast(JsonObject, candidate)
        for candidate in candidates
        if isinstance(candidate, dict) and candidate.get("id") == constraint_id
    ]
    return matches[0] if len(matches) == 1 else None


def _all_refs(node: object) -> set[str]:
    if isinstance(node, dict):
        refs = {cast(str, node["$ref"])} if isinstance(node.get("$ref"), str) else set()
        for child in node.values():
            refs.update(_all_refs(child))
        return refs
    if isinstance(node, list):
        array_refs: set[str] = set()
        for child in node:
            array_refs.update(_all_refs(child))
        return array_refs
    return set()


def _fact() -> JsonObject:
    return {
        "fact_id": FACT_ID,
        "version_no": 1,
        "subject_id": ENTITY_ID,
        "predicate": "owns",
        "object_id": OBJECT_ID,
        "qualifiers": {
            "percentage": 51.0,
            "percentage_unknown_reason": None,
            "transaction_status": "completed",
        },
        "valid_from": "2025-01-01",
        "valid_to": None,
        "date_unknown_reason": None,
        "recorded_from": "2025-01-02T10:00:00Z",
        "recorded_to": None,
        "status": "accepted",
        "change_op": "create",
        "evidence_ids": [EVIDENCE_ID],
        "independence_groups": ["official-registry"],
        "confidence": 0.9,
        "last_verified_at": "2025-01-15T09:00:00Z",
        "retirement_evidence_id": None,
        "policy_version": "policy-v1",
        "extractor_version": "extractor-v1",
        "taxonomy_version": "taxonomy-v1",
        "run_id": RUN_ID,
    }


def _request() -> JsonObject:
    return {
        "document_type": "PROFILE_REQUEST",
        "schema_version": "1.0.0",
        "entity_ref": ENTITY_ID,
        "as_of": "2025-01-15T23:59:59Z",
    }


def _result() -> JsonObject:
    return {
        "document_type": "PROFILE_RESULT",
        "schema_version": "1.0.0",
        "entity_ref": ENTITY_ID,
        "as_of": "2025-01-15T23:59:59Z",
        "accepted_facts": [
            {
                "fact": _fact(),
                "citation_chain_refs": [CITATION_CHAIN_ID],
            }
        ],
        "unknowns": [
            {
                "field": "registered_address.postal_code",
                "value": None,
                "reason": "not disclosed by checked sources",
            }
        ],
        "coverage": {
            "sources_checked": [SOURCE_ID],
            "sources_overdue": [],
            "unresolved": ["registered_address.postal_code"],
        },
    }


def test_ctr_017_schema_exists_as_the_registered_profile_type_source() -> None:
    assert SCHEMA_PATH.is_file(), (
        "CTR-017 requires contracts/schema/query_profile.schema.json; "
        "T071 remains red until the request/result boundary exists"
    )
    registry = CONTRACT_REGISTRY_PATH.read_text(encoding="utf-8")
    matching = [line for line in registry.splitlines() if "query_profile.schema.json" in line]
    assert len(matching) == 1 and "CTR-017" in matching[0]


def test_ctr_017_is_a_closed_draft_2020_12_request_result_union() -> None:
    schema = _load_schema()
    assert schema.get("$schema") == DRAFT_2020_12
    assert schema.get("$id") == SCHEMA_ID
    assert schema.get("title") == "QueryProfile"
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False
    variants = schema.get("oneOf")
    assert isinstance(variants, list) and len(variants) == 2
    properties = _object(schema.get("properties"), "schema.properties")
    document_type = _object(properties.get("document_type"), "document_type schema")
    assert document_type.get("enum") == ["PROFILE_REQUEST", "PROFILE_RESULT"]
    assert FACT_SCHEMA_ID in _all_refs(schema)
    assert CITATION_ID_REF in _all_refs(schema)


def test_ctr_017_accepts_request_and_supported_or_unknown_profile_results() -> None:
    _assert_valid(_request())
    _assert_valid(_result())

    supported_only = _result()
    supported_only["unknowns"] = []
    _object(supported_only["coverage"], "coverage")["unresolved"] = []
    _assert_valid(supported_only)

    unknown_only = _result()
    unknown_only["accepted_facts"] = []
    _assert_valid(unknown_only)


@pytest.mark.parametrize(
    ("path", "value"),
    (
        (("document_type",), "PROFILE_RESULT"),
        (("schema_version",), _DELETE),
        (("schema_version",), "1"),
        (("entity_ref",), _DELETE),
        (("entity_ref",), "not-a-uuid"),
        (("as_of",), _DELETE),
        (("as_of",), "2025-01-15"),
        (("as_of",), "not-a-timestamp"),
        (("unexpected",), True),
    ),
)
def test_ctr_017_rejects_malformed_profile_requests(
    path: tuple[PathPart, ...],
    value: object,
) -> None:
    _assert_invalid(_changed(_request(), path, value))


@pytest.mark.parametrize(
    ("path", "value"),
    (
        (("accepted_facts", 0, "fact", "status"), "retired"),
        (("accepted_facts", 0, "fact", "confidence"), _DELETE),
        (("accepted_facts", 0, "fact", "confidence"), None),
        (("accepted_facts", 0, "fact", "confidence"), -0.01),
        (("accepted_facts", 0, "fact", "confidence"), 1.01),
        (("accepted_facts", 0, "citation_chain_refs"), []),
        (("accepted_facts", 0, "citation_chain_refs"), ["not-a-uuid"]),
        (
            ("accepted_facts", 0, "citation_chain_refs"),
            [CITATION_CHAIN_ID, CITATION_CHAIN_ID],
        ),
        (("accepted_facts", 0, "unexpected"), True),
        (("accepted_facts", 0, "fact", "unexpected"), True),
    ),
)
def test_ctr_017_returns_only_confident_accepted_facts_with_citation_references(
    path: tuple[PathPart, ...],
    value: object,
) -> None:
    _assert_invalid(_changed(_result(), path, value))


@pytest.mark.parametrize(
    ("path", "value"),
    (
        (("unknowns", 0, "field"), _DELETE),
        (("unknowns", 0, "field"), "   "),
        (("unknowns", 0, "value"), _DELETE),
        (("unknowns", 0, "value"), 0),
        (("unknowns", 0, "value"), False),
        (("unknowns", 0, "reason"), _DELETE),
        (("unknowns", 0, "reason"), "   "),
        (("unknowns", 0, "unexpected"), True),
        (("unknowns",), [_result()["unknowns"][0], _result()["unknowns"][0]]),
    ),
)
def test_ctr_017_preserves_unknowns_as_null_with_an_explicit_reason(
    path: tuple[PathPart, ...],
    value: object,
) -> None:
    _assert_invalid(_changed(_result(), path, value))


@pytest.mark.parametrize(
    ("path", "value"),
    (
        (("coverage",), _DELETE),
        (("coverage", "sources_checked"), _DELETE),
        (("coverage", "sources_overdue"), _DELETE),
        (("coverage", "unresolved"), _DELETE),
        (("coverage", "sources_checked"), [SOURCE_ID, SOURCE_ID]),
        (("coverage", "sources_checked"), ["not-a-uuid"]),
        (("coverage", "sources_overdue"), ["not-a-uuid"]),
        (("coverage", "unresolved"), ["   "]),
        (("coverage", "unexpected"), True),
    ),
)
def test_ctr_017_coverage_is_explicit_closed_and_non_fabricating(
    path: tuple[PathPart, ...],
    value: object,
) -> None:
    _assert_invalid(_changed(_result(), path, value))


def test_ctr_017_rejects_empty_or_cross_variant_results() -> None:
    empty_result = _result()
    empty_result["accepted_facts"] = []
    empty_result["unknowns"] = []
    _assert_invalid(empty_result)

    for field in ("accepted_facts", "unknowns", "coverage"):
        _assert_invalid(_changed(_result(), (field,), _DELETE))
    _assert_invalid(_changed(_result(), ("unexpected",), True))
    _assert_invalid(_changed(_request(), ("accepted_facts",), []))


def test_ctr_017_declares_only_bound_as_of_and_citation_runtime_constraints() -> None:
    schema = _load_schema()
    raw_constraints = schema.get("x-nodetrust-runtime-constraints")
    assert isinstance(raw_constraints, list)
    assert len(raw_constraints) == len(EXPECTED_RUNTIME_CONSTRAINTS)
    for expected in EXPECTED_RUNTIME_CONSTRAINTS:
        constraint_id = cast(str, expected["id"])
        assert _runtime_constraint(schema, constraint_id) == expected
