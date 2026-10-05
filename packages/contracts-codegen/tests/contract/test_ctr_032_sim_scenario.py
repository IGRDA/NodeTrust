"""CTR-032 contract tests for an isolated, deterministic one-day scenario."""

from __future__ import annotations

import copy
import importlib
import json
from collections.abc import Callable, Iterable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Protocol, cast

import pytest

JsonObject = dict[str, object]

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "sim_scenario.schema.json"
WORLD_CLOCK_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "world_clock.schema.json"
SCHEMA_ID = "https://nodetrust.local/schema/sim_scenario.schema.json"
WORLD_CLOCK_ID = "https://nodetrust.local/schema/world_clock.schema.json"

SCENARIO_ID = "10000000-0000-4000-8000-000000000032"
SNAPSHOT_ID = "20000000-0000-4000-8000-000000000032"
SOURCE_ID = "30000000-0000-4000-8000-000000000032"
DOCUMENT_ID = "40000000-0000-4000-8000-000000000032"
ENTITY_ID = "50000000-0000-4000-8000-000000000032"
INJECTION_ID = "60000000-0000-4000-8000-000000000032"
LABEL_ARTIFACT_ID = "70000000-0000-4000-8000-000000000032"

INJECTION_KINDS = (
    "contradiction",
    "ownership_threshold_crossing",
    "retraction",
    "name_change",
    "near_name_collision",
    "source_dark",
    "syndicated_content",
    "announced_not_completed",
)

FORBIDDEN_LABEL_KEYS = (
    "expected_labels",
    "gold_labels",
    "gold_facts",
    "expected_facts",
    "expected_answer",
    "linked_answers",
    "resolved_entities",
    "opensanctions",
)

RUNTIME_CONSTRAINTS: dict[str, JsonObject] = {
    "one-simulated-day": {
        "id": "one-simulated-day",
        "enforced_by": "simulation-loader",
        "operation": "same-utc-calendar-day",
        "date_pointer": "/simulated_date",
        "clock_pointer": "/world_clock/as_of",
        "event_collection": "/injections",
        "event_time_pointer": "/occurs_at",
        "clock_mode": "synthetic",
        "clock_provenance_kind": "scenario",
    },
    "stable-scenario-references": {
        "id": "stable-scenario-references",
        "enforced_by": "simulation-loader",
        "operation": "ordered-unique-closed-references",
        "entity_collection": "/entities",
        "entity_key": "entity_id",
        "document_collection": "/source_snapshot/document_version_ids",
        "injection_collection": "/injections",
        "injection_key": "sequence",
        "injection_id_key": "injection_id",
        "entity_reference_key": "affected_entity_ids",
        "document_reference_key": "document_version_ids",
    },
    "expected-label-isolation": {
        "id": "expected-label-isolation",
        "enforced_by": "simulation-loader-process-boundary",
        "operation": "split-producer-and-evaluator-projections",
        "descriptor_pointer": "/expected_label_source",
        "producer_projection_excludes": ["/expected_label_source"],
        "evaluator_projection_includes": ["/expected_label_source"],
        "required_access_scope": "evaluator_only",
        "forbidden_recursive_keys": list(FORBIDDEN_LABEL_KEYS),
    },
    "scenario-content-address": {
        "id": "scenario-content-address",
        "enforced_by": "simulation-loader",
        "operation": "rfc8785-sha256",
        "digest_pointer": "/scenario_digest",
        "projection_excludes": ["/scenario_digest"],
    },
}

_DELETE = object()


class _ValidationFailure(Protocol):
    absolute_path: Iterable[str | int]
    validator: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationFailure]: ...


def _load_json_object(path: Path, label: str) -> JsonObject:
    assert path.is_file(), f"{label} is missing: {path}"
    decoded: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(decoded, dict), f"{label} root must be an object"
    return cast(JsonObject, decoded)


def _load_schema() -> JsonObject:
    return _load_json_object(SCHEMA_PATH, "CTR_032 schema")


def _offline_registry() -> object:
    module = importlib.import_module("referencing")
    registry_factory = cast(Callable[[], object], getattr(module, "Registry"))
    resource_class = getattr(module, "Resource")
    from_contents = cast(Callable[[object], object], getattr(resource_class, "from_contents"))
    registry = registry_factory()
    with_resource = cast(Callable[[str, object], object], getattr(registry, "with_resource"))
    return with_resource(
        WORLD_CLOCK_ID,
        from_contents(_load_json_object(WORLD_CLOCK_PATH, "CTR_028 WorldClock schema")),
    )


def _validator() -> _SchemaValidator:
    module = importlib.import_module("jsonschema")
    validator_class = getattr(module, "Draft202012Validator")
    check_schema = cast(Callable[[object], None], getattr(validator_class, "check_schema"))
    format_checker_factory = cast(Callable[[], object], getattr(module, "FormatChecker"))
    schema = _load_schema()
    check_schema(schema)
    factory = cast(Callable[..., object], validator_class)
    return cast(
        _SchemaValidator,
        factory(
            schema,
            format_checker=format_checker_factory(),
            registry=_offline_registry(),
        ),
    )


def _schema_errors(instance: object) -> list[str]:
    errors = sorted(
        _validator().iter_errors(instance),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )
    return [
        f"{tuple(str(part) for part in error.absolute_path)!r}: {error.message}" for error in errors
    ]


def _assert_schema_valid(instance: object) -> None:
    errors = _schema_errors(instance)
    assert not errors, "CTR_032 valid SimScenario rejected:\n" + "\n".join(errors)


def _assert_schema_invalid(instance: object) -> None:
    errors = _schema_errors(instance)
    assert errors, f"CTR_032 malformed SimScenario accepted: {instance!r}"


def _scenario() -> JsonObject:
    return {
        "schema_version": "1.0.0",
        "scenario_id": SCENARIO_ID,
        "scenario_version": "m1-one-day-v1",
        "scenario_digest": "a" * 64,
        "simulated_date": "2025-01-15",
        "world_clock": {
            "schema_version": "1.0.0",
            "mode": "synthetic",
            "as_of": "2025-01-15T23:59:59Z",
            "seed": 320032,
            "provenance": {
                "kind": "scenario",
                "reference": SCENARIO_ID,
                "version": "m1-one-day-v1",
            },
        },
        "source_snapshot": {
            "schema_version": "1.0.0",
            "snapshot_id": SNAPSHOT_ID,
            "snapshot_version": "synthetic-snapshot-v1",
            "sha256": "b" * 64,
            "generated_at": "2025-01-14T12:00:00Z",
            "source_ids": [SOURCE_ID],
            "document_version_ids": [DOCUMENT_ID],
        },
        "entities": [
            {
                "entity_id": ENTITY_ID,
                "fixture_ref": "entities/fictional-acme.json",
                "fixture_sha256": "c" * 64,
                "fictional": True,
            }
        ],
        "injections": [
            {
                "injection_id": INJECTION_ID,
                "sequence": 0,
                "kind": "ownership_threshold_crossing",
                "occurs_at": "2025-01-15T09:30:00Z",
                "affected_entity_ids": [ENTITY_ID],
                "document_version_ids": [DOCUMENT_ID],
                "fixture_sha256": "d" * 64,
            }
        ],
        "expected_label_source": {
            "kind": "synthetic_oracle",
            "artifact_id": LABEL_ARTIFACT_ID,
            "schema_version": "1.0.0",
            "sha256": "e" * 64,
            "access_scope": "evaluator_only",
        },
    }


def _changed(document: JsonObject, path: tuple[str | int, ...], value: object) -> JsonObject:
    assert path
    result = copy.deepcopy(document)
    current: object = result
    for component in path[:-1]:
        if isinstance(component, int):
            assert isinstance(current, list)
            current = current[component]
        else:
            assert isinstance(current, dict)
            current = current[component]
    final = path[-1]
    if isinstance(final, int):
        assert isinstance(current, list)
        if value is _DELETE:
            current.pop(final)
        else:
            current[final] = value
    else:
        assert isinstance(current, dict)
        if value is _DELETE:
            current.pop(final, None)
        else:
            current[final] = value
    return result


def _constraint(schema: object, constraint_id: str) -> JsonObject | None:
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


def _parse_aware_datetime(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _one_day_errors(scenario: object) -> list[str]:
    if not isinstance(scenario, dict):
        return ["scenario:not-object"]
    simulated_date = scenario.get("simulated_date")
    if not isinstance(simulated_date, str):
        return ["simulated_date:not-string"]
    try:
        expected_day = date.fromisoformat(simulated_date)
    except ValueError:
        return ["simulated_date:invalid"]
    clock = scenario.get("world_clock")
    if not isinstance(clock, dict):
        return ["world_clock:not-object"]
    if clock.get("mode") != "synthetic":
        return ["world_clock:not-synthetic"]
    provenance = clock.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("kind") != "scenario":
        return ["world_clock:wrong-provenance"]
    as_of = _parse_aware_datetime(clock.get("as_of"))
    if as_of is None:
        return ["world_clock:invalid-as-of"]
    if as_of.astimezone(timezone.utc).date() != expected_day:
        return ["world_clock:outside-simulated-day"]
    injections = scenario.get("injections")
    if not isinstance(injections, list):
        return ["injections:not-array"]
    for injection in injections:
        if not isinstance(injection, dict):
            return ["injection:not-object"]
        occurs_at = _parse_aware_datetime(injection.get("occurs_at"))
        if occurs_at is None:
            return ["injection:invalid-time"]
        if occurs_at.astimezone(timezone.utc).date() != expected_day:
            return ["injection:outside-simulated-day"]
    return []


def _reference_errors(scenario: object) -> list[str]:
    if not isinstance(scenario, dict):
        return ["scenario:not-object"]
    entities = scenario.get("entities")
    snapshot = scenario.get("source_snapshot")
    injections = scenario.get("injections")
    if not isinstance(entities, list) or not isinstance(snapshot, dict):
        return ["references:malformed-catalog"]
    if not isinstance(injections, list):
        return ["references:malformed-injections"]
    entity_ids: list[object] = [
        entity.get("entity_id") if isinstance(entity, dict) else None for entity in entities
    ]
    document_ids = snapshot.get("document_version_ids")
    if not isinstance(document_ids, list):
        return ["references:malformed-documents"]
    if len(entity_ids) != len(set(map(str, entity_ids))) or None in entity_ids:
        return ["references:duplicate-or-invalid-entity"]
    if len(document_ids) != len(set(map(str, document_ids))):
        return ["references:duplicate-document"]

    seen_injection_ids: set[object] = set()
    expected_sequence = 0
    for injection in injections:
        if not isinstance(injection, dict):
            return ["references:malformed-injection"]
        injection_id = injection.get("injection_id")
        if injection_id in seen_injection_ids:
            return ["references:duplicate-injection"]
        seen_injection_ids.add(injection_id)
        if injection.get("sequence") != expected_sequence:
            return ["references:unstable-sequence"]
        expected_sequence += 1
        affected = injection.get("affected_entity_ids")
        documents = injection.get("document_version_ids")
        if not isinstance(affected, list) or any(item not in entity_ids for item in affected):
            return ["references:unknown-entity"]
        if not isinstance(documents, list) or any(item not in document_ids for item in documents):
            return ["references:unknown-document"]

    clock = scenario.get("world_clock")
    provenance = clock.get("provenance") if isinstance(clock, dict) else None
    if not isinstance(provenance, dict) or provenance.get("reference") != scenario.get(
        "scenario_id"
    ):
        return ["references:clock-scenario-mismatch"]
    return []


def _find_forbidden_keys(value: object) -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key.lower() in FORBIDDEN_LABEL_KEYS:
                found.append(key)
            found.extend(_find_forbidden_keys(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_find_forbidden_keys(child))
    return found


def _producer_projection(scenario: JsonObject) -> JsonObject:
    return {
        key: copy.deepcopy(value)
        for key, value in scenario.items()
        if key != "expected_label_source"
    }


requires_schema = pytest.mark.skipif(
    not SCHEMA_PATH.is_file(), reason="CTR_032 schema is intentionally absent during RED"
)


def test_CTR_032_runtime_helpers_are_total_and_fail_closed() -> None:
    valid = _scenario()
    assert _one_day_errors(valid) == []
    assert _reference_errors(valid) == []
    assert _one_day_errors(None) == ["scenario:not-object"]
    assert _one_day_errors({}) == ["simulated_date:not-string"]
    assert _reference_errors(None) == ["scenario:not-object"]
    assert _reference_errors({}) == ["references:malformed-catalog"]

    assert _one_day_errors(_changed(valid, ("simulated_date",), "not-a-date")) == [
        "simulated_date:invalid"
    ]
    assert _one_day_errors(_changed(valid, ("world_clock", "mode"), "replay")) == [
        "world_clock:not-synthetic"
    ]
    assert _one_day_errors(_changed(valid, ("world_clock", "as_of"), "2025-01-16T00:00:00Z")) == [
        "world_clock:outside-simulated-day"
    ]
    assert _one_day_errors(
        _changed(valid, ("injections", 0, "occurs_at"), "2025-01-16T00:00:00Z")
    ) == ["injection:outside-simulated-day"]


def test_CTR_032_reference_oracle_rejects_duplicates_gaps_and_unknowns() -> None:
    valid = _scenario()
    duplicate_entity = copy.deepcopy(valid)
    entities = cast(list[object], duplicate_entity["entities"])
    entities.append(copy.deepcopy(entities[0]))
    assert _reference_errors(duplicate_entity) == ["references:duplicate-or-invalid-entity"]

    duplicate_document = copy.deepcopy(valid)
    snapshot = cast(JsonObject, duplicate_document["source_snapshot"])
    documents = cast(list[object], snapshot["document_version_ids"])
    documents.append(documents[0])
    assert _reference_errors(duplicate_document) == ["references:duplicate-document"]

    assert _reference_errors(_changed(valid, ("injections", 0, "sequence"), 1)) == [
        "references:unstable-sequence"
    ]
    assert _reference_errors(
        _changed(
            valid,
            ("injections", 0, "affected_entity_ids"),
            ["80000000-0000-4000-8000-000000000032"],
        )
    ) == ["references:unknown-entity"]
    assert _reference_errors(
        _changed(
            valid,
            ("injections", 0, "document_version_ids"),
            ["90000000-0000-4000-8000-000000000032"],
        )
    ) == ["references:unknown-document"]


def test_CTR_032_producer_projection_cannot_observe_expected_labels() -> None:
    scenario = _scenario()
    producer_payload = _producer_projection(scenario)
    assert "expected_label_source" not in producer_payload
    assert _find_forbidden_keys(producer_payload) == []

    leaked = copy.deepcopy(producer_payload)
    leaked["nested"] = {"gold_facts": [{"subject": ENTITY_ID}]}
    assert _find_forbidden_keys(leaked) == ["gold_facts"]

    for malformed in (None, {}, {"x-nodetrust-runtime-constraints": "wrong"}):
        assert _constraint(malformed, "expected-label-isolation") is None
    exact = RUNTIME_CONSTRAINTS["expected-label-isolation"]
    assert (
        _constraint({"x-nodetrust-runtime-constraints": [exact]}, "expected-label-isolation")
        == exact
    )
    assert (
        _constraint(
            {"x-nodetrust-runtime-constraints": [exact, exact]},
            "expected-label-isolation",
        )
        is None
    )


def test_CTR_032_registered_schema_exists() -> None:
    assert SCHEMA_PATH.is_file(), "CTR_032 requires contracts/schema/sim_scenario.schema.json"


@requires_schema
def test_CTR_032_schema_is_closed_draft_2020_12_and_reuses_world_clock() -> None:
    schema = _load_schema()
    assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
    assert schema.get("$id") == SCHEMA_ID
    assert schema.get("title") == "SimScenario"
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False
    properties = schema.get("properties")
    assert isinstance(properties, dict)
    world_clock = properties.get("world_clock")
    assert isinstance(world_clock, dict)
    assert world_clock.get("$ref") == WORLD_CLOCK_ID
    definitions = schema.get("$defs")
    assert not isinstance(definitions, dict) or "world_clock" not in definitions
    _validator()


@requires_schema
def test_CTR_032_declares_exact_runtime_constraints() -> None:
    schema = _load_schema()
    for constraint_id, expected in RUNTIME_CONSTRAINTS.items():
        assert _constraint(schema, constraint_id) == expected


@requires_schema
def test_CTR_032_accepts_a_complete_one_day_synthetic_scenario() -> None:
    valid = _scenario()
    _assert_schema_valid(valid)
    assert _one_day_errors(valid) == []
    assert _reference_errors(valid) == []


@requires_schema
@pytest.mark.parametrize("kind", INJECTION_KINDS)
def test_CTR_032_accepts_each_governed_injection_kind(kind: str) -> None:
    _assert_schema_valid(_changed(_scenario(), ("injections", 0, "kind"), kind))


@requires_schema
@pytest.mark.parametrize(
    "instance",
    [None, True, 1, "scenario", [], [None], {}],
    ids=["null", "boolean", "number", "string", "empty-array", "array", "empty-object"],
)
def test_CTR_032_rejects_non_object_or_empty_scenarios(instance: object) -> None:
    _assert_schema_invalid(instance)


@requires_schema
@pytest.mark.parametrize(
    "path",
    [
        ("schema_version",),
        ("scenario_id",),
        ("scenario_version",),
        ("scenario_digest",),
        ("simulated_date",),
        ("world_clock",),
        ("source_snapshot",),
        ("source_snapshot", "schema_version"),
        ("source_snapshot", "snapshot_id"),
        ("source_snapshot", "snapshot_version"),
        ("source_snapshot", "sha256"),
        ("source_snapshot", "generated_at"),
        ("source_snapshot", "source_ids"),
        ("source_snapshot", "document_version_ids"),
        ("entities",),
        ("entities", 0, "entity_id"),
        ("entities", 0, "fixture_ref"),
        ("entities", 0, "fixture_sha256"),
        ("entities", 0, "fictional"),
        ("injections",),
        ("injections", 0, "injection_id"),
        ("injections", 0, "sequence"),
        ("injections", 0, "kind"),
        ("injections", 0, "occurs_at"),
        ("injections", 0, "affected_entity_ids"),
        ("injections", 0, "document_version_ids"),
        ("injections", 0, "fixture_sha256"),
        ("expected_label_source",),
        ("expected_label_source", "kind"),
        ("expected_label_source", "artifact_id"),
        ("expected_label_source", "schema_version"),
        ("expected_label_source", "sha256"),
        ("expected_label_source", "access_scope"),
    ],
    ids=lambda path: ".".join(map(str, path)),
)
def test_CTR_032_requires_all_identity_provenance_injection_and_label_descriptors(
    path: tuple[str | int, ...],
) -> None:
    _assert_schema_invalid(_changed(_scenario(), path, _DELETE))


@requires_schema
@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schema_version",), "latest"),
        (("scenario_id",), "not-a-uuid"),
        (("scenario_version",), ""),
        (("scenario_version",), " " * 4),
        (("scenario_version",), "x" * 129),
        (("scenario_digest",), "A" * 64),
        (("scenario_digest",), "a" * 63),
        (("simulated_date",), "2025-01-15T00:00:00Z"),
        (("world_clock", "mode"), "replay"),
        (("world_clock", "provenance", "kind"), "recording"),
        (("source_snapshot", "schema_version"), "latest"),
        (("source_snapshot", "snapshot_id"), "not-a-uuid"),
        (("source_snapshot", "snapshot_version"), ""),
        (("source_snapshot", "sha256"), "b" * 63),
        (("source_snapshot", "generated_at"), "2025-01-14"),
        (("source_snapshot", "source_ids"), []),
        (("source_snapshot", "document_version_ids"), []),
        (("entities",), []),
        (("entities", 0, "entity_id"), "not-a-uuid"),
        (("entities", 0, "fixture_ref"), ""),
        (("entities", 0, "fixture_ref"), " " * 4),
        (("entities", 0, "fixture_ref"), "x" * 1025),
        (("entities", 0, "fixture_sha256"), "C" * 64),
        (("entities", 0, "fictional"), False),
        (("injections",), []),
        (("injections", 0, "injection_id"), "not-a-uuid"),
        (("injections", 0, "sequence"), -1),
        (("injections", 0, "sequence"), True),
        (("injections", 0, "kind"), "uncontrolled_event"),
        (("injections", 0, "occurs_at"), "2025-01-15"),
        (("injections", 0, "affected_entity_ids"), []),
        (("injections", 0, "document_version_ids"), []),
        (("injections", 0, "fixture_sha256"), "d" * 65),
        (("expected_label_source", "kind"), "sealed_gold"),
        (("expected_label_source", "artifact_id"), "not-a-uuid"),
        (("expected_label_source", "schema_version"), "latest"),
        (("expected_label_source", "sha256"), "E" * 64),
        (("expected_label_source", "access_scope"), "producer"),
    ],
    ids=lambda item: str(item),
)
def test_CTR_032_rejects_unbounded_nondeterministic_or_leaky_values(
    path: tuple[str | int, ...], value: object
) -> None:
    _assert_schema_invalid(_changed(_scenario(), path, value))


@requires_schema
@pytest.mark.parametrize(
    "path",
    [
        (),
        ("source_snapshot",),
        ("entities", 0),
        ("injections", 0),
        ("expected_label_source",),
    ],
    ids=["root", "source-snapshot", "entity", "injection", "label-descriptor"],
)
def test_CTR_032_closes_every_scenario_object(path: tuple[str | int, ...]) -> None:
    _assert_schema_invalid(_changed(_scenario(), (*path, "unexpected"), True))


@requires_schema
@pytest.mark.parametrize("field", FORBIDDEN_LABEL_KEYS)
def test_CTR_032_never_embeds_expected_answers_or_reference_data(field: str) -> None:
    root_leak = _scenario()
    root_leak[field] = [{"entity_id": ENTITY_ID, "expected": True}]
    _assert_schema_invalid(root_leak)

    descriptor_leak = _scenario()
    descriptor = cast(JsonObject, descriptor_leak["expected_label_source"])
    descriptor[field] = [{"entity_id": ENTITY_ID, "expected": True}]
    _assert_schema_invalid(descriptor_leak)


@requires_schema
def test_CTR_032_arrays_are_bounded_and_exact_duplicates_fail() -> None:
    oversized_entities = _scenario()
    entity = cast(list[object], oversized_entities["entities"])[0]
    oversized_entities["entities"] = [copy.deepcopy(entity) for _ in range(257)]
    _assert_schema_invalid(oversized_entities)

    oversized_injections = _scenario()
    injection = cast(list[object], oversized_injections["injections"])[0]
    oversized_injections["injections"] = [copy.deepcopy(injection) for _ in range(1025)]
    _assert_schema_invalid(oversized_injections)

    for path in (
        ("source_snapshot", "source_ids"),
        ("source_snapshot", "document_version_ids"),
        ("entities",),
        ("injections",),
        ("injections", 0, "affected_entity_ids"),
        ("injections", 0, "document_version_ids"),
    ):
        duplicate = _scenario()
        current: object = duplicate
        for component in path:
            if isinstance(component, int):
                assert isinstance(current, list)
                current = current[component]
            else:
                assert isinstance(current, dict)
                current = current[component]
        assert isinstance(current, list)
        current.append(copy.deepcopy(current[0]))
        _assert_schema_invalid(duplicate)
