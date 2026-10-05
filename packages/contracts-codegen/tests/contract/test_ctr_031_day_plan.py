"""Executable boundary contract for CTR-031 DayPlan and DayResult records.

Primary-Spec: CTR-031

The orchestrator receives one bounded, actor-owned day plan and returns an explicit
state snapshot. Cross-record transitions, ownership joins, and budget arithmetic are
runtime contracts; JSON Schema remains responsible for the closed record shapes.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from copy import deepcopy
from datetime import date, datetime
from importlib import import_module
from pathlib import Path
from typing import AbstractSet, Any, Callable, Protocol, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

JsonObject = dict[str, Any]
ErrorFingerprint = tuple[tuple[str, ...], str, str]
PathPart = str | int

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "day_plan.schema.json"
WORLD_CLOCK_SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "world_clock.schema.json"
CONTRACT_REGISTRY_PATH = REPOSITORY_ROOT / "contracts" / "README.md"

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
SCHEMA_ID = "https://nodetrust.local/schema/day_plan.schema.json"
WORLD_CLOCK_SCHEMA_ID = "https://nodetrust.local/schema/world_clock.schema.json"
RESEARCH_TASK_SCHEMA_ID = "https://nodetrust.local/schema/research_task.schema.json"

RUNTIME_CONSTRAINTS = "x-nodetrust-runtime-constraints"
STABLE_ORDERING_ANNOTATION = "x-nodetrust-stable-ordering"

PLAN_ID = "11111111-1111-4111-8111-111111111111"
RUN_ID = "22222222-2222-4222-8222-222222222222"
RESULT_ID = "33333333-3333-4333-8333-333333333333"
FIRST_ACTOR_ID = "44444444-4444-4444-8444-444444444444"
SECOND_ACTOR_ID = "55555555-5555-4555-8555-555555555555"
FIRST_AGGREGATE_ID = "66666666-6666-4666-8666-666666666666"
SECOND_AGGREGATE_ID = "77777777-7777-4777-8777-777777777777"
FIRST_TASK_ID = "88888888-8888-4888-8888-888888888888"
SECOND_TASK_ID = "99999999-9999-4999-8999-999999999999"
CHECKPOINT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CONFIG_HASH = "b" * 64

DAY_STATES = (
    "PLANNED",
    "RUNNING",
    "PARTIAL",
    "INTERRUPTED",
    "CHECKPOINTING",
    "COMPLETED",
)

BUDGET_DIMENSIONS = (
    "source_requests",
    "model_requests",
    "tokens",
    "cost_microusd",
    "wall_seconds",
)

STABLE_ORDERING: tuple[JsonObject, ...] = (
    {"path": "/actors", "key": "aggregate_id", "key_type": "string"},
    {"path": "/tasks", "key": "ordinal", "key_type": "integer"},
    {"path": "/semaphores/per_source", "key": "source_key", "key_type": "string"},
)

STATE_TRANSITION_CONSTRAINT: JsonObject = {
    "id": "day-state-transition",
    "operation": "allowed_transition",
    "record_tag": "/document_type",
    "state": "/status/state",
    "stable_fields": [
        "/day_plan_id",
        "/run_id",
        "/config_hash",
        "/plan_date",
        "/world_clock",
        "/actors",
        "/tasks",
        "/budget/allocated",
        "/semaphores",
    ],
    "transitions": {
        "PLANNED": ["RUNNING"],
        "RUNNING": ["PARTIAL", "INTERRUPTED", "CHECKPOINTING"],
        "PARTIAL": [],
        "INTERRUPTED": [],
        "CHECKPOINTING": ["INTERRUPTED", "COMPLETED"],
        "COMPLETED": [],
    },
}

ACTOR_OWNERSHIP_CONSTRAINT: JsonObject = {
    "id": "one-actor-per-aggregate",
    "operation": "owned_reference",
    "owners": "/actors",
    "owner_key": "actor_id",
    "unique_owner_scope": "aggregate_id",
    "references": "/tasks",
    "reference_key": "owner_actor_id",
    "same_field": "aggregate_id",
    "max_in_flight_per_aggregate": 1,
}

BUDGET_CONSERVATION_CONSTRAINT: JsonObject = {
    "id": "remaining-budget",
    "operation": "componentwise_sum",
    "total": "/budget/allocated",
    "used": "/budget/consumed",
    "remaining": "/budget/remaining",
    "fields": list(BUDGET_DIMENSIONS),
}

ONE_DAY_CONSTRAINT: JsonObject = {
    "id": "one-day-as-of",
    "operation": "date_contains_datetime",
    "date": "/plan_date",
    "datetime": "/world_clock/as_of",
}

COMPLETION_CHECKPOINT_CONSTRAINT: JsonObject = {
    "id": "completed-requires-verified-recovery-checkpoint",
    "operation": "verified_reference_required",
    "when": {"path": "/status/state", "equals": "COMPLETED"},
    "reference": "/status/recovery_checkpoint/checkpoint_id",
    "verification": "/status/recovery_checkpoint/verification_state",
    "required_verification": "verified",
    "target_contract": "CTR-026",
}

DISTINCT_IDENTITY_CONSTRAINT: JsonObject = {
    "id": "distinct-day-identities",
    "operation": "all_distinct",
    "paths": ["/day_plan_id", "/day_result_id", "/run_id"],
    "when_present": True,
}

EXPECTED_RUNTIME_CONSTRAINTS = (
    STATE_TRANSITION_CONSTRAINT,
    ACTOR_OWNERSHIP_CONSTRAINT,
    BUDGET_CONSERVATION_CONSTRAINT,
    ONE_DAY_CONSTRAINT,
    COMPLETION_CHECKPOINT_CONSTRAINT,
    DISTINCT_IDENTITY_CONSTRAINT,
)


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
            "CTR-031 behavioral cases await contracts/schema/day_plan.schema.json; "
            "the explicit schema-presence test records the red boundary"
        )
    return _load_json_object(SCHEMA_PATH, "CTR-031 schema")


def _load_world_clock_schema() -> JsonObject:
    if not WORLD_CLOCK_SCHEMA_PATH.is_file():
        pytest.fail("CTR-031 requires the registered CTR-028 WorldClock schema", pytrace=False)
    return _load_json_object(WORLD_CLOCK_SCHEMA_PATH, "CTR-028 WorldClock schema")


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
    with_resource = cast(Callable[[str, object], object], getattr(registry, "with_resource"))
    return with_resource(
        WORLD_CLOCK_SCHEMA_ID,
        from_contents(_load_world_clock_schema()),
    )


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
    assert path and isinstance(path[-1], str)
    del _object(_at_path(document, path[:-1]), repr(path))[path[-1]]


_MISSING = object()


def _pointer_value(document: object, pointer: str) -> object:
    if not pointer.startswith("/") or "~" in pointer:
        return _MISSING
    current = document
    for part in pointer[1:].split("/"):
        if not isinstance(current, dict) or part not in current:
            return _MISSING
        current = current[part]
    return current


def _parse_date(value: object) -> date | None:
    if not isinstance(value, str) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _parse_rfc3339(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    if (
        re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})",
            value,
        )
        is None
    ):
        return None
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except (OverflowError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else None


def _stable_ordering_errors(document: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    for rule in STABLE_ORDERING:
        pointer = cast(str, rule["path"])
        key = cast(str, rule["key"])
        key_type = cast(str, rule["key_type"])
        path = tuple(pointer[1:].split("/"))
        raw_values = _pointer_value(document, pointer)
        if not isinstance(raw_values, list):
            errors.add((path, STABLE_ORDERING_ANNOTATION, "ordered value must be an array"))
            continue
        keys: list[str | int] = []
        malformed = False
        for raw_value in raw_values:
            candidate = raw_value.get(key) if isinstance(raw_value, dict) else _MISSING
            if key_type == "integer":
                if not isinstance(candidate, int) or isinstance(candidate, bool):
                    malformed = True
                    break
            elif not isinstance(candidate, str):
                malformed = True
                break
            keys.append(candidate)
        if malformed:
            errors.add((path, STABLE_ORDERING_ANNOTATION, "ordering keys have the wrong type"))
            continue
        if len(keys) != len(set(keys)):
            errors.add((path, STABLE_ORDERING_ANNOTATION, f"duplicate {key}"))
        if keys != sorted(keys):
            errors.add((path, STABLE_ORDERING_ANNOTATION, f"must be sorted by {key}"))
    return errors


def _ownership_errors(document: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    raw_actors = document.get("actors")
    raw_tasks = document.get("tasks")
    if not isinstance(raw_actors, list):
        errors.add((("actors",), RUNTIME_CONSTRAINTS, "actors must be an array"))
        actors: list[object] = []
    else:
        actors = raw_actors
    if not isinstance(raw_tasks, list):
        errors.add((("tasks",), RUNTIME_CONSTRAINTS, "tasks must be an array"))
        tasks: list[object] = []
    else:
        tasks = raw_tasks

    owners: dict[str, str] = {}
    aggregate_ids: list[str] = []
    for index, raw_actor in enumerate(actors):
        path = ("actors", str(index))
        if not isinstance(raw_actor, dict):
            errors.add((path, RUNTIME_CONSTRAINTS, "actor must be an object"))
            continue
        actor_id = raw_actor.get("actor_id")
        aggregate_id = raw_actor.get("aggregate_id")
        if not isinstance(actor_id, str) or not isinstance(aggregate_id, str):
            errors.add((path, RUNTIME_CONSTRAINTS, "actor identity must be explicit"))
            continue
        if actor_id in owners:
            errors.add((path, RUNTIME_CONSTRAINTS, "actor_id must be unique"))
        owners[actor_id] = aggregate_id
        aggregate_ids.append(aggregate_id)
        if raw_actor.get("max_in_flight") != 1:
            errors.add((path, RUNTIME_CONSTRAINTS, "aggregate actor must serialize work"))
    if len(aggregate_ids) != len(set(aggregate_ids)):
        errors.add((("actors",), RUNTIME_CONSTRAINTS, "one actor must own each aggregate"))

    task_ids: list[str] = []
    ordinals: list[int] = []
    for index, raw_task in enumerate(tasks):
        path = ("tasks", str(index))
        if not isinstance(raw_task, dict):
            errors.add((path, RUNTIME_CONSTRAINTS, "task reference must be an object"))
            continue
        task_id = raw_task.get("task_id")
        ordinal = raw_task.get("ordinal")
        owner_actor_id = raw_task.get("owner_actor_id")
        aggregate_id = raw_task.get("aggregate_id")
        if not isinstance(task_id, str):
            errors.add((path, RUNTIME_CONSTRAINTS, "task_id must be explicit"))
        else:
            task_ids.append(task_id)
        if not isinstance(ordinal, int) or isinstance(ordinal, bool):
            errors.add((path, RUNTIME_CONSTRAINTS, "task ordinal must be an integer"))
        else:
            ordinals.append(ordinal)
        if not isinstance(owner_actor_id, str) or owners.get(owner_actor_id) != aggregate_id:
            errors.add((path, RUNTIME_CONSTRAINTS, "task must reference its aggregate owner"))
    if len(task_ids) != len(set(task_ids)):
        errors.add((("tasks",), RUNTIME_CONSTRAINTS, "task_id must be unique"))
    if ordinals != list(range(len(tasks))):
        errors.add((("tasks",), RUNTIME_CONSTRAINTS, "task ordinals must be contiguous from zero"))
    return errors


def _budget_errors(document: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    raw_budget = document.get("budget")
    if not isinstance(raw_budget, dict):
        return {(("budget",), RUNTIME_CONSTRAINTS, "budget must be an object")}

    sections: dict[str, dict[str, int]] = {}
    for section_name in ("allocated", "consumed", "remaining"):
        raw_section = raw_budget.get(section_name)
        if not isinstance(raw_section, dict):
            errors.add(
                (("budget", section_name), RUNTIME_CONSTRAINTS, "budget section must be an object")
            )
            continue
        parsed_section: dict[str, int] = {}
        for field in BUDGET_DIMENSIONS:
            raw_value = raw_section.get(field)
            if not isinstance(raw_value, int) or isinstance(raw_value, bool) or raw_value < 0:
                errors.add(
                    (
                        ("budget", section_name, field),
                        RUNTIME_CONSTRAINTS,
                        "budget value must be a non-negative integer",
                    )
                )
            else:
                parsed_section[field] = raw_value
        sections[section_name] = parsed_section

    if all(section in sections for section in ("allocated", "consumed", "remaining")):
        for field in BUDGET_DIMENSIONS:
            allocated = sections["allocated"].get(field)
            consumed = sections["consumed"].get(field)
            remaining = sections["remaining"].get(field)
            if (
                allocated is not None
                and consumed is not None
                and remaining is not None
                and allocated != consumed + remaining
            ):
                errors.add(
                    (
                        ("budget", "remaining", field),
                        RUNTIME_CONSTRAINTS,
                        "allocated must equal consumed plus remaining",
                    )
                )

    if document.get("document_type") == "DAY_PLAN":
        consumed_section = sections.get("consumed", {})
        if any(value != 0 for value in consumed_section.values()):
            errors.add(
                (("budget", "consumed"), RUNTIME_CONSTRAINTS, "a plan cannot consume budget")
            )
    return errors


def _day_alignment_errors(document: JsonObject) -> set[ErrorFingerprint]:
    plan_date = _parse_date(document.get("plan_date"))
    raw_clock = document.get("world_clock")
    if not isinstance(raw_clock, dict):
        return {(("world_clock",), RUNTIME_CONSTRAINTS, "world_clock must be an object")}
    as_of = _parse_rfc3339(raw_clock.get("as_of"))
    if plan_date is None or as_of is None:
        return {
            (
                ("plan_date",),
                RUNTIME_CONSTRAINTS,
                "plan_date and WorldClock as_of must be valid",
            )
        }
    if plan_date != as_of.date():
        return {
            (
                ("plan_date",),
                RUNTIME_CONSTRAINTS,
                "the plan date must contain the WorldClock as_of instant",
            )
        }
    return set()


def _status_errors(document: JsonObject) -> set[ErrorFingerprint]:
    raw_status = document.get("status")
    if not isinstance(raw_status, dict):
        return {(("status",), RUNTIME_CONSTRAINTS, "status must be an object")}
    state = raw_status.get("state")
    if state not in DAY_STATES:
        return {(("status", "state"), RUNTIME_CONSTRAINTS, "unknown day state")}

    errors: set[ErrorFingerprint] = set()
    if state in {"PARTIAL", "INTERRUPTED"}:
        reason = raw_status.get("reason")
        options = raw_status.get("next_options")
        if (
            not isinstance(reason, dict)
            or not isinstance(reason.get("detail"), str)
            or not cast(str, reason.get("detail", "")).strip()
        ):
            errors.add(
                (("status", "reason"), RUNTIME_CONSTRAINTS, "nonterminal outcome needs a reason")
            )
        if not isinstance(options, list) or not options:
            errors.add(
                (
                    ("status", "next_options"),
                    RUNTIME_CONSTRAINTS,
                    "partial or interrupted work needs an actionable option",
                )
            )

    checkpoint = raw_status.get("recovery_checkpoint")
    if state in {"CHECKPOINTING", "COMPLETED"}:
        if not isinstance(checkpoint, dict):
            errors.add(
                (
                    ("status", "recovery_checkpoint"),
                    RUNTIME_CONSTRAINTS,
                    "checkpoint state needs a checkpoint reference",
                )
            )
        else:
            expected = "verified" if state == "COMPLETED" else "pending"
            if checkpoint.get("verification_state") != expected:
                errors.add(
                    (
                        ("status", "recovery_checkpoint", "verification_state"),
                        RUNTIME_CONSTRAINTS,
                        f"{state} requires {expected} checkpoint verification",
                    )
                )
    return errors


def _identity_errors(document: JsonObject) -> set[ErrorFingerprint]:
    identity_fields = ("day_plan_id", "day_result_id", "run_id")
    identities = [document[field] for field in identity_fields if field in document]
    errors: set[ErrorFingerprint] = set()
    if not all(isinstance(value, str) and value for value in identities):
        errors.add(((), RUNTIME_CONSTRAINTS, "day identities must be explicit strings"))
    elif len(identities) != len(set(identities)):
        errors.add(((), RUNTIME_CONSTRAINTS, "day plan, result, and run identities must differ"))
    return errors


def _runtime_errors(document: JsonObject) -> set[ErrorFingerprint]:
    """Evaluate annotations without assuming the input already passed JSON Schema."""
    return (
        _stable_ordering_errors(document)
        | _ownership_errors(document)
        | _budget_errors(document)
        | _day_alignment_errors(document)
        | _status_errors(document)
        | _identity_errors(document)
    )


def _transition_errors(
    previous: JsonObject,
    current: JsonObject,
    verified_checkpoint_ids: AbstractSet[str],
) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    previous_state = _pointer_value(previous, "/status/state")
    current_state = _pointer_value(current, "/status/state")
    transitions = cast(dict[str, list[str]], STATE_TRANSITION_CONSTRAINT["transitions"])
    if not isinstance(previous_state, str) or not isinstance(current_state, str):
        errors.add(((), RUNTIME_CONSTRAINTS, "transition states must be explicit strings"))
        return errors
    if current.get("document_type") != "DAY_RESULT":
        errors.add(((), RUNTIME_CONSTRAINTS, "a transition target must be a DayResult"))
    if current_state not in transitions.get(previous_state, []):
        errors.add(
            (
                ("status", "state"),
                RUNTIME_CONSTRAINTS,
                f"transition {previous_state}->{current_state} is forbidden",
            )
        )
    stable_fields = cast(list[str], STATE_TRANSITION_CONSTRAINT["stable_fields"])
    for pointer in stable_fields:
        if _pointer_value(previous, pointer) != _pointer_value(current, pointer):
            errors.add(
                (
                    tuple(pointer[1:].split("/")),
                    RUNTIME_CONSTRAINTS,
                    "day identity changed across a state transition",
                )
            )
    if current_state == "COMPLETED":
        checkpoint_id = _pointer_value(current, "/status/recovery_checkpoint/checkpoint_id")
        if not isinstance(checkpoint_id, str) or checkpoint_id not in verified_checkpoint_ids:
            errors.add(
                (
                    ("status", "recovery_checkpoint", "checkpoint_id"),
                    RUNTIME_CONSTRAINTS,
                    "COMPLETED requires an externally verified CTR-026 checkpoint",
                )
            )
    return errors


def _contract_errors(document: JsonObject) -> set[ErrorFingerprint]:
    return _schema_errors(document) | _runtime_errors(document)


def _format_errors(errors: set[ErrorFingerprint]) -> str:
    return "\n".join(repr(error) for error in sorted(errors))


def _assert_accepted(document: JsonObject) -> None:
    errors = _contract_errors(document)
    assert not errors, "CTR-031 unexpectedly rejected a valid record:\n" + _format_errors(errors)


def _assert_new_schema_error(
    valid: JsonObject,
    invalid: JsonObject,
    expected_path: Sequence[PathPart] | None = None,
) -> None:
    baseline = _schema_errors(valid)
    assert not baseline, "valid CTR-031 fixture has schema errors:\n" + _format_errors(baseline)
    new_errors = _schema_errors(invalid) - baseline
    assert new_errors, "invalid CTR-031 record introduced no JSON Schema error"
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
    assert not baseline, "valid CTR-031 fixture has contract errors:\n" + _format_errors(baseline)
    new_errors = _contract_errors(invalid) - baseline
    assert new_errors, "invalid CTR-031 record introduced no contract error"
    if expected_path is not None:
        normalized = tuple(str(part) for part in expected_path)
        assert any(path[: len(normalized)] == normalized for path, _, _ in new_errors), (
            f"expected an error at {normalized!r}; got:\n{_format_errors(new_errors)}"
        )


def _budget_snapshot() -> JsonObject:
    allocated = {
        "source_requests": 20,
        "model_requests": 12,
        "tokens": 100_000,
        "cost_microusd": 5_000_000,
        "wall_seconds": 3600,
    }
    return {
        "allocated": allocated,
        "consumed": {field: 0 for field in BUDGET_DIMENSIONS},
        "remaining": deepcopy(allocated),
    }


def _world_clock() -> JsonObject:
    return {
        "schema_version": "1.0.0",
        "mode": "synthetic",
        "as_of": "2026-09-08T12:00:00Z",
        "seed": 1729,
        "provenance": {
            "kind": "scenario",
            "reference": "sim-scenario:mil1-one-day",
            "version": "1.0.0",
        },
    }


def _day_plan() -> JsonObject:
    return {
        "document_type": "DAY_PLAN",
        "schema_version": "1.0.0",
        "day_plan_id": PLAN_ID,
        "run_id": RUN_ID,
        "config_hash": CONFIG_HASH,
        "plan_date": "2026-09-08",
        "world_clock": _world_clock(),
        "actors": [
            {
                "actor_id": FIRST_ACTOR_ID,
                "actor_type": "entity",
                "aggregate_id": FIRST_AGGREGATE_ID,
                "max_in_flight": 1,
            },
            {
                "actor_id": SECOND_ACTOR_ID,
                "actor_type": "entity",
                "aggregate_id": SECOND_AGGREGATE_ID,
                "max_in_flight": 1,
            },
        ],
        "tasks": [
            {
                "ordinal": 0,
                "task_type": "research_task",
                "task_schema": RESEARCH_TASK_SCHEMA_ID,
                "task_id": FIRST_TASK_ID,
                "owner_actor_id": FIRST_ACTOR_ID,
                "aggregate_id": FIRST_AGGREGATE_ID,
            },
            {
                "ordinal": 1,
                "task_type": "research_task",
                "task_schema": RESEARCH_TASK_SCHEMA_ID,
                "task_id": SECOND_TASK_ID,
                "owner_actor_id": SECOND_ACTOR_ID,
                "aggregate_id": SECOND_AGGREGATE_ID,
            },
        ],
        "budget": _budget_snapshot(),
        "semaphores": {
            "per_aggregate": 1,
            "global_research": 2,
            "model_calls": 2,
            "per_source": [
                {"source_key": "gleif", "max_concurrency": 1},
                {"source_key": "synthetic", "max_concurrency": 2},
            ],
        },
        "status": {
            "state": "PLANNED",
            "reason": None,
            "next_options": [],
            "recovery_checkpoint": None,
        },
    }


def _set_budget_consumed(document: JsonObject) -> None:
    budget = _object(document["budget"], "budget")
    allocated = _object(budget["allocated"], "allocated budget")
    consumed = _object(budget["consumed"], "consumed budget")
    remaining = _object(budget["remaining"], "remaining budget")
    used = {
        "source_requests": 4,
        "model_requests": 3,
        "tokens": 12_000,
        "cost_microusd": 400_000,
        "wall_seconds": 120,
    }
    for field, amount in used.items():
        consumed[field] = amount
        remaining[field] = cast(int, allocated[field]) - amount


def _day_result(state: str) -> JsonObject:
    result = _day_plan()
    result["document_type"] = "DAY_RESULT"
    result["day_result_id"] = RESULT_ID
    _set_budget_consumed(result)
    status = _object(result["status"], "status")
    status["state"] = state
    if state == "PARTIAL":
        status["reason"] = {
            "category": "budget_exhausted",
            "detail": "Token budget ended before the second ownership source was checked.",
            "retryable": True,
        }
        status["next_options"] = [
            {
                "action": "schedule_follow_up",
                "detail": "Schedule the remaining source check in the next bounded day plan.",
            }
        ]
    elif state == "INTERRUPTED":
        status["reason"] = {
            "category": "process_failure",
            "detail": "The worker stopped after retaining replayable inputs.",
            "retryable": True,
        }
        status["next_options"] = [
            {
                "action": "resume_from_retained_inputs",
                "detail": "Start a new replay attempt using the retained task artifacts.",
            }
        ]
    elif state == "CHECKPOINTING":
        status["recovery_checkpoint"] = {
            "checkpoint_id": CHECKPOINT_ID,
            "verification_state": "pending",
        }
    elif state == "COMPLETED":
        status["recovery_checkpoint"] = {
            "checkpoint_id": CHECKPOINT_ID,
            "verification_state": "verified",
        }
    return result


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


def _property_schemas(value: object, property_name: str) -> Iterable[JsonObject]:
    if isinstance(value, dict):
        properties = value.get("properties")
        if isinstance(properties, dict):
            candidate = properties.get(property_name)
            if isinstance(candidate, dict):
                yield cast(JsonObject, candidate)
        for child in value.values():
            yield from _property_schemas(child, property_name)
    elif isinstance(value, list):
        for child in value:
            yield from _property_schemas(child, property_name)


def test_ctr_031_day_plan_schema_exists_as_the_registered_type_source() -> None:
    assert SCHEMA_PATH.is_file(), (
        "CTR-031 requires contracts/schema/day_plan.schema.json; orchestration classes cannot "
        "substitute for the missing DayPlan/DayResult contract"
    )


def test_ctr_031_contract_registry_names_the_day_plan_schema() -> None:
    registry = CONTRACT_REGISTRY_PATH.read_text(encoding="utf-8")
    matching = [line for line in registry.splitlines() if "day_plan.schema.json" in line]
    assert len(matching) == 1
    assert "CTR-031" in matching[0]


def test_ctr_031_runtime_helpers_are_total_and_fail_closed() -> None:
    valid_records = (
        _day_plan(),
        *(_day_result(state) for state in DAY_STATES if state != "PLANNED"),
    )
    for record in valid_records:
        assert not _runtime_errors(record)

    wrong_actors = _day_plan()
    wrong_actors["actors"] = {}
    wrong_tasks = _day_plan()
    wrong_tasks["tasks"] = "first"
    malformed_task = _day_plan()
    _array(malformed_task["tasks"], "tasks")[0] = 7
    duplicate_task = _day_plan()
    duplicate = deepcopy(_array(duplicate_task["tasks"], "tasks")[0])
    _object(duplicate, "duplicate task")["ordinal"] = 2
    _array(duplicate_task["tasks"], "tasks").append(duplicate)
    unordered_tasks = _day_plan()
    _array(unordered_tasks["tasks"], "tasks").reverse()
    wrong_owner = _day_plan()
    _object(_array(wrong_owner["tasks"], "tasks")[0], "task")["owner_actor_id"] = SECOND_ACTOR_ID
    duplicate_aggregate = _day_plan()
    _object(_array(duplicate_aggregate["actors"], "actors")[1], "actor")["aggregate_id"] = (
        FIRST_AGGREGATE_ID
    )
    parallel_aggregate = _day_plan()
    _object(_array(parallel_aggregate["actors"], "actors")[0], "actor")["max_in_flight"] = 2
    wrong_budget = _day_plan()
    wrong_budget["budget"] = []
    inconsistent_budget = _day_result("RUNNING")
    _object(_object(inconsistent_budget["budget"], "budget")["remaining"], "remaining")[
        "tokens"
    ] = 99
    wrong_clock = _day_plan()
    wrong_clock["world_clock"] = "now"
    outside_day = _day_plan()
    _object(outside_day["world_clock"], "world_clock")["as_of"] = "2026-09-09T00:00:00Z"
    unactionable_partial = _day_result("PARTIAL")
    _object(unactionable_partial["status"], "status")["next_options"] = []
    unverified_complete = _day_result("COMPLETED")
    _object(
        _object(unverified_complete["status"], "status")["recovery_checkpoint"],
        "checkpoint",
    )["verification_state"] = "pending"
    identity_collision = _day_result("RUNNING")
    identity_collision["day_result_id"] = RUN_ID

    malformed_records: tuple[JsonObject, ...] = (
        {},
        wrong_actors,
        wrong_tasks,
        malformed_task,
        duplicate_task,
        unordered_tasks,
        wrong_owner,
        duplicate_aggregate,
        parallel_aggregate,
        wrong_budget,
        inconsistent_budget,
        wrong_clock,
        outside_day,
        unactionable_partial,
        unverified_complete,
        identity_collision,
    )
    for record in malformed_records:
        assert _runtime_errors(record)

    planned = _day_plan()
    running = _day_result("RUNNING")
    checkpointing = _day_result("CHECKPOINTING")
    completed = _day_result("COMPLETED")
    assert not _transition_errors(planned, running, frozenset())
    assert not _transition_errors(running, _day_result("PARTIAL"), frozenset())
    assert not _transition_errors(running, _day_result("INTERRUPTED"), frozenset())
    assert not _transition_errors(running, checkpointing, frozenset())
    assert not _transition_errors(checkpointing, completed, frozenset({CHECKPOINT_ID}))

    identity_change = _day_result("RUNNING")
    identity_change["run_id"] = RESULT_ID
    malformed_transitions: tuple[tuple[JsonObject, JsonObject, frozenset[str]], ...] = (
        ({}, running, frozenset()),
        (planned, {}, frozenset()),
        (planned, _day_result("PARTIAL"), frozenset()),
        (running, completed, frozenset({CHECKPOINT_ID})),
        (checkpointing, completed, frozenset()),
        (planned, identity_change, frozenset()),
    )
    for previous, current, verified in malformed_transitions:
        assert _transition_errors(previous, current, verified)

    assert _parse_date(None) is None
    assert _parse_date("2026-02-30") is None
    assert _parse_date("2026-09-08") == date(2026, 9, 8)
    assert _parse_rfc3339(None) is None
    assert _parse_rfc3339("2026-09-08") is None
    assert _parse_rfc3339("2026-02-30T00:00:00Z") is None
    assert _parse_rfc3339("2026-09-08T00:00:00Z") is not None


@settings(max_examples=40, deadline=None)
@given(
    allocated=st.integers(min_value=1, max_value=2**31),
    consumed=st.integers(min_value=0, max_value=2**31),
)
def test_ctr_031_budget_oracle_enforces_componentwise_remaining(
    allocated: int, consumed: int
) -> None:
    if consumed > allocated:
        consumed = allocated
    record = _day_result("RUNNING")
    budget = _object(record["budget"], "budget")
    _object(budget["allocated"], "allocated")["tokens"] = allocated
    _object(budget["consumed"], "consumed")["tokens"] = consumed
    _object(budget["remaining"], "remaining")["tokens"] = allocated - consumed
    assert not _budget_errors(record)

    _object(budget["remaining"], "remaining")["tokens"] = allocated - consumed + 1
    errors = _budget_errors(record)
    assert any(path == ("budget", "remaining", "tokens") for path, _, _ in errors)


@settings(max_examples=35, deadline=None)
@given(
    unknown_owner=st.uuids(version=4)
    .map(str)
    .filter(lambda value: value not in {FIRST_ACTOR_ID, SECOND_ACTOR_ID})
)
def test_ctr_031_ownership_oracle_rejects_every_unregistered_actor(
    unknown_owner: str,
) -> None:
    record = _day_plan()
    _object(_array(record["tasks"], "tasks")[0], "task")["owner_actor_id"] = unknown_owner
    errors = _ownership_errors(record)
    assert any(path == ("tasks", "0") for path, _, _ in errors)


@settings(max_examples=45, deadline=None)
@given(
    previous_state=st.sampled_from(DAY_STATES),
    current_state=st.sampled_from(DAY_STATES),
)
def test_ctr_031_transition_oracle_matches_the_declared_state_machine(
    previous_state: str,
    current_state: str,
) -> None:
    previous = _day_plan() if previous_state == "PLANNED" else _day_result(previous_state)
    current = _day_result(current_state)
    errors = _transition_errors(previous, current, frozenset({CHECKPOINT_ID}))
    transitions = cast(dict[str, list[str]], STATE_TRANSITION_CONSTRAINT["transitions"])
    assert (not errors) is (current_state in transitions[previous_state])


def test_ctr_031_is_an_offline_closed_tagged_draft_2020_12_boundary() -> None:
    schema = _load_schema()
    check_schema, _, _ = _jsonschema_api()
    check_schema(schema)
    assert schema.get("$schema") == DRAFT_2020_12
    assert schema.get("$id") == SCHEMA_ID
    assert schema.get("type") == "object"
    assert isinstance(schema.get("oneOf"), list) and len(cast(list[Any], schema["oneOf"])) == 2
    remote_references = {
        reference for reference in _iter_references(schema) if not reference.startswith("#")
    }
    assert remote_references == {WORLD_CLOCK_SCHEMA_ID}
    assert _load_world_clock_schema().get("$id") == WORLD_CLOCK_SCHEMA_ID
    world_clock_nodes = list(_property_schemas(schema, "world_clock"))
    assert world_clock_nodes
    assert all(node.get("$ref") == WORLD_CLOCK_SCHEMA_ID for node in world_clock_nodes)


def test_ctr_031_declares_stateful_runtime_contracts_truthfully() -> None:
    schema = _load_schema()
    constraints = schema.get(RUNTIME_CONSTRAINTS)
    ordering = schema.get(STABLE_ORDERING_ANNOTATION)
    assert isinstance(constraints, list)
    assert isinstance(ordering, list)
    for expected in EXPECTED_RUNTIME_CONSTRAINTS:
        assert expected in constraints
    assert ordering == list(STABLE_ORDERING)


@pytest.mark.parametrize(
    "record",
    (
        _day_plan(),
        *(_day_result(state) for state in DAY_STATES if state != "PLANNED"),
    ),
    ids=DAY_STATES,
)
def test_ctr_031_accepts_every_explicit_day_state(record: JsonObject) -> None:
    _assert_accepted(record)


@pytest.mark.parametrize(
    "path",
    (
        ("document_type",),
        ("schema_version",),
        ("day_plan_id",),
        ("run_id",),
        ("config_hash",),
        ("plan_date",),
        ("world_clock",),
        ("actors",),
        ("actors", 0, "actor_id"),
        ("actors", 0, "actor_type"),
        ("actors", 0, "aggregate_id"),
        ("actors", 0, "max_in_flight"),
        ("tasks",),
        ("tasks", 0, "ordinal"),
        ("tasks", 0, "task_type"),
        ("tasks", 0, "task_schema"),
        ("tasks", 0, "task_id"),
        ("tasks", 0, "owner_actor_id"),
        ("tasks", 0, "aggregate_id"),
        ("budget",),
        ("budget", "allocated"),
        ("budget", "consumed"),
        ("budget", "remaining"),
    )
    + tuple(
        ("budget", section, field)
        for section in ("allocated", "consumed", "remaining")
        for field in BUDGET_DIMENSIONS
    )
    + (
        ("semaphores",),
        ("semaphores", "per_aggregate"),
        ("semaphores", "global_research"),
        ("semaphores", "model_calls"),
        ("semaphores", "per_source"),
        ("semaphores", "per_source", 0, "source_key"),
        ("semaphores", "per_source", 0, "max_concurrency"),
        ("status",),
        ("status", "state"),
        ("status", "reason"),
        ("status", "next_options"),
        ("status", "recovery_checkpoint"),
    ),
)
def test_ctr_031_requires_every_plan_component(path: tuple[PathPart, ...]) -> None:
    valid = _day_plan()
    invalid = deepcopy(valid)
    _delete_path(invalid, path)
    _assert_new_schema_error(valid, invalid, path[:-1])


def test_ctr_031_result_identity_is_required_and_plan_identity_stays_stable() -> None:
    valid = _day_result("RUNNING")
    missing_result_id = deepcopy(valid)
    del missing_result_id["day_result_id"]
    _assert_new_schema_error(valid, missing_result_id, ())

    plan = _day_plan()
    plan_with_result_id = deepcopy(plan)
    plan_with_result_id["day_result_id"] = RESULT_ID
    _assert_new_schema_error(plan, plan_with_result_id, ())

    colliding_identity = deepcopy(valid)
    colliding_identity["day_result_id"] = RUN_ID
    _assert_new_contract_error(valid, colliding_identity, ())


@pytest.mark.parametrize(
    ("path", "invalid_value"),
    (
        (("document_type",), "PLAN"),
        (("schema_version",), "latest"),
        (("day_plan_id",), "not-a-uuid"),
        (("run_id",), "not-a-uuid"),
        (("config_hash",), "B" * 64),
        (("config_hash",), "b" * 63),
        (("plan_date",), "2026-09-08T00:00:00Z"),
        (("actors", 0, "actor_type"), "pool"),
        (("actors", 0, "max_in_flight"), 2),
        (("tasks", 0, "ordinal"), -1),
        (("tasks", 0, "ordinal"), True),
        (("tasks", 0, "task_type"), "free_form"),
        (("tasks", 0, "task_schema"), "CTR-008-ish"),
        (("tasks",), []),
        (("actors",), []),
        (("budget", "allocated", "tokens"), 0),
        (("budget", "remaining", "tokens"), -1),
        (("budget", "remaining", "tokens"), True),
        (("semaphores", "per_aggregate"), 2),
        (("semaphores", "global_research"), 0),
        (("semaphores", "model_calls"), 0),
        (("semaphores", "per_source"), []),
        (("semaphores", "per_source", 0, "max_concurrency"), 0),
        (("world_clock", "as_of"), "2026-09-08"),
    ),
)
def test_ctr_031_rejects_malformed_or_unbounded_values(
    path: tuple[PathPart, ...], invalid_value: object
) -> None:
    valid = _day_plan()
    invalid = deepcopy(valid)
    _set_path(invalid, path, invalid_value)
    _assert_new_schema_error(valid, invalid, path)


@pytest.mark.parametrize(
    "path",
    (
        ("schema_version",),
        ("actors", 0, "actor_id"),
        ("actors", 0, "aggregate_id"),
        ("tasks", 0, "task_id"),
        ("tasks", 0, "owner_actor_id"),
        ("tasks", 0, "aggregate_id"),
        ("semaphores", "per_source", 0, "source_key"),
    ),
)
@pytest.mark.parametrize("blank", ("", "   "))
def test_ctr_031_rejects_blank_identifiers(path: tuple[PathPart, ...], blank: str) -> None:
    valid = _day_plan()
    invalid = deepcopy(valid)
    _set_path(invalid, path, blank)
    _assert_new_schema_error(valid, invalid, path)


@pytest.mark.parametrize("state", ("PARTIAL", "INTERRUPTED"))
def test_ctr_031_partial_and_interrupted_results_are_actionable(state: str) -> None:
    valid = _day_result(state)
    _assert_accepted(valid)

    missing_reason = deepcopy(valid)
    _object(missing_reason["status"], "status")["reason"] = None
    _assert_new_schema_error(valid, missing_reason, ("status",))

    no_options = deepcopy(valid)
    _object(no_options["status"], "status")["next_options"] = []
    _assert_new_schema_error(valid, no_options, ("status",))

    for path in (
        ("status", "reason", "category"),
        ("status", "reason", "detail"),
        ("status", "reason", "retryable"),
        ("status", "next_options", 0, "action"),
        ("status", "next_options", 0, "detail"),
    ):
        missing_component = deepcopy(valid)
        _delete_path(missing_component, path)
        _assert_new_schema_error(valid, missing_component, path[:-1])

    contradictory = deepcopy(valid)
    reason = _object(_object(contradictory["status"], "status")["reason"], "reason")
    reason["category"] = "process_failure" if state == "PARTIAL" else "budget_exhausted"
    _assert_new_schema_error(valid, contradictory, ("status",))


def test_ctr_031_completion_requires_a_verified_recovery_checkpoint() -> None:
    checkpointing = _day_result("CHECKPOINTING")
    completed = _day_result("COMPLETED")
    _assert_accepted(checkpointing)
    _assert_accepted(completed)
    assert not _transition_errors(
        checkpointing,
        completed,
        frozenset({CHECKPOINT_ID}),
    )

    missing = deepcopy(completed)
    _object(missing["status"], "status")["recovery_checkpoint"] = None
    _assert_new_schema_error(completed, missing, ("status",))

    pending = deepcopy(completed)
    checkpoint = _object(_object(pending["status"], "status")["recovery_checkpoint"], "checkpoint")
    checkpoint["verification_state"] = "pending"
    _assert_new_schema_error(completed, pending, ("status",))

    for field in ("checkpoint_id", "verification_state"):
        missing_component = deepcopy(completed)
        missing_checkpoint = _object(
            _object(missing_component["status"], "status")["recovery_checkpoint"],
            "checkpoint",
        )
        del missing_checkpoint[field]
        _assert_new_schema_error(completed, missing_component, ("status",))

    errors = _transition_errors(checkpointing, completed, frozenset())
    assert any(path[-1:] == ("checkpoint_id",) for path, _, _ in errors)


def test_ctr_031_rejects_skipped_states_and_illegal_transitions() -> None:
    plan = _day_plan()
    running = _day_result("RUNNING")
    completed = _day_result("COMPLETED")

    plan_running = deepcopy(plan)
    _object(plan_running["status"], "status")["state"] = "RUNNING"
    _assert_new_schema_error(plan, plan_running, ())

    result_planned = deepcopy(running)
    _object(result_planned["status"], "status")["state"] = "PLANNED"
    _assert_new_schema_error(running, result_planned, ())

    unknown = deepcopy(running)
    _object(unknown["status"], "status")["state"] = "SUCCEEDED"
    _assert_new_schema_error(running, unknown, ("status",))

    assert _transition_errors(plan, completed, frozenset({CHECKPOINT_ID}))
    assert _transition_errors(running, completed, frozenset({CHECKPOINT_ID}))

    changed_config = _day_result("RUNNING")
    changed_config["config_hash"] = "c" * 64
    assert _transition_errors(plan, changed_config, frozenset())


def test_ctr_031_rejects_a_world_clock_outside_the_planned_day() -> None:
    valid = _day_plan()
    invalid = deepcopy(valid)
    _object(invalid["world_clock"], "world_clock")["as_of"] = "2026-09-09T00:00:00Z"
    _assert_new_contract_error(valid, invalid, ("plan_date",))


def test_ctr_031_rejects_unowned_duplicate_or_unordered_work() -> None:
    valid = _day_plan()

    duplicate_task = deepcopy(valid)
    tasks = _array(duplicate_task["tasks"], "tasks")
    duplicate = deepcopy(tasks[0])
    _object(duplicate, "task")["ordinal"] = 2
    tasks.append(duplicate)
    _assert_new_contract_error(valid, duplicate_task, ("tasks",))

    unordered = deepcopy(valid)
    _array(unordered["tasks"], "tasks").reverse()
    _assert_new_contract_error(valid, unordered, ("tasks",))

    unowned = deepcopy(valid)
    _object(_array(unowned["tasks"], "tasks")[0], "task")["owner_actor_id"] = SECOND_ACTOR_ID
    _assert_new_contract_error(valid, unowned, ("tasks", "0"))

    duplicate_aggregate = deepcopy(valid)
    _object(_array(duplicate_aggregate["actors"], "actors")[1], "actor")["aggregate_id"] = (
        FIRST_AGGREGATE_ID
    )
    _assert_new_contract_error(valid, duplicate_aggregate, ("actors",))


def test_ctr_031_rejects_implicit_or_inconsistent_remaining_budget() -> None:
    valid = _day_result("RUNNING")
    missing = deepcopy(valid)
    del _object(missing["budget"], "budget")["remaining"]
    _assert_new_schema_error(valid, missing, ("budget",))

    inconsistent = deepcopy(valid)
    _object(_object(inconsistent["budget"], "budget")["remaining"], "remaining")["tokens"] += 1
    _assert_new_contract_error(valid, inconsistent, ("budget", "remaining", "tokens"))


@pytest.mark.parametrize(
    "path",
    (
        (),
        ("world_clock",),
        ("world_clock", "provenance"),
        ("actors", 0),
        ("tasks", 0),
        ("budget",),
        ("budget", "allocated"),
        ("budget", "consumed"),
        ("budget", "remaining"),
        ("semaphores",),
        ("semaphores", "per_source", 0),
        ("status",),
    ),
)
def test_ctr_031_closes_every_plan_object(path: tuple[PathPart, ...]) -> None:
    valid = _day_plan()
    invalid = deepcopy(valid)
    _object(_at_path(invalid, path), repr(path))["uncontracted_field"] = True
    _assert_new_schema_error(valid, invalid, path)


@pytest.mark.parametrize(
    "path",
    (
        ("status", "reason"),
        ("status", "next_options", 0),
        ("status", "recovery_checkpoint"),
    ),
)
def test_ctr_031_closes_result_status_objects(path: tuple[PathPart, ...]) -> None:
    valid = (
        _day_result("PARTIAL")
        if "reason" in path or "next_options" in path
        else _day_result("COMPLETED")
    )
    invalid = deepcopy(valid)
    _object(_at_path(invalid, path), repr(path))["uncontracted_field"] = True
    _assert_new_schema_error(valid, invalid, path)


def test_ctr_031_declares_finite_collection_text_and_numeric_bounds() -> None:
    schema = _load_schema()
    for property_name in ("actors", "tasks", "per_source", "next_options"):
        nodes = list(_property_schemas(schema, property_name))
        assert nodes, f"CTR-031 schema must expose {property_name!r}"
        assert all(
            isinstance(node.get("maxItems"), int)
            and not isinstance(node.get("maxItems"), bool)
            and 0 < cast(int, node["maxItems"]) <= 10_000
            for node in nodes
        )

    huge_budget = _day_plan()
    _object(_object(huge_budget["budget"], "budget")["allocated"], "allocated")["tokens"] = 2**80
    _assert_new_schema_error(_day_plan(), huge_budget, ("budget", "allocated", "tokens"))

    oversized_reason = _day_result("PARTIAL")
    _object(_object(oversized_reason["status"], "status")["reason"], "reason")["detail"] = (
        "x" * 20_000
    )
    _assert_new_schema_error(_day_result("PARTIAL"), oversized_reason, ("status",))
