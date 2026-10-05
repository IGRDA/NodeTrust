"""Executable boundary contract for CTR-015 RunConfig documents.

Primary-Spec: CTR-015

RunConfig is the immutable content address of every input that may change a run's
semantic result. Execution-attempt identity and telemetry belong to CTR-024 instead.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, Protocol, cast

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

JsonObject = dict[str, Any]
ErrorFingerprint = tuple[tuple[str, ...], str, str]
PathPart = str | int

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "run_config.schema.json"
WORLD_CLOCK_SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "world_clock.schema.json"
MODEL_ASSIGNMENT_SCHEMA_PATH = (
    REPOSITORY_ROOT / "contracts" / "schema" / "model_assignment.schema.json"
)
DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
WORLD_CLOCK_SCHEMA_ID = "https://nodetrust.local/schema/world_clock.schema.json"
MODEL_ASSIGNMENT_SCHEMA_ID = "https://nodetrust.local/schema/model_assignment.schema.json"

HASH_DECLARATION = "x-nodetrust-config-hash"
CROSS_FIELD_DECLARATION = "x-nodetrust-cross-field-constraints"

HASHED_PROJECTION = (
    "/schema_version",
    "/canonicalization_version",
    "/software",
    "/world_clock",
    "/source_policy",
    "/model_assignments",
    "/extraction_policy",
    "/resolution_policy",
    "/adjudication_policy",
    "/budgets",
    "/semaphores",
    "/orchestration",
    "/storage",
    "/recording",
    "/scope",
)

ROOT_FIELDS = frozenset({"config_hash", *(pointer[1:] for pointer in HASHED_PROJECTION)})

STABLE_ORDERING = (
    {"path": "/source_policy/adapters", "key": "adapter"},
    {"path": "/source_policy/denied_adapters", "key": "$value"},
    {"path": "/model_assignments", "key": "role"},
    {"path": "/semaphores/per_source", "key": "adapter"},
    {"path": "/scope/feature_ids", "key": "$value"},
    {"path": "/scope/query_classes", "key": "$value"},
)

CLAIMSET_KEY_ORDERING = {
    "path": "/orchestration/claimset_key_manifest/keys",
    "key": "key_id",
}

M1_MODEL_ROLES = (
    "adjudicator",
    "extractor",
    "judge",
    "planner",
    "researcher",
    "resolver",
)

EXECUTION_ENVELOPE_FIELDS = (
    "run_id",
    "attempt_id",
    "replay_of_run_id",
    "trace_id",
    "span_id",
    "provider_request_id",
    "started_at",
    "finished_at",
    "wall_duration_ms",
    "observed_latency_ms",
    "observed_cost_microusd",
    "local_recovery_path",
    "signing_key_id",
    "signature",
)

REQUIRED_COMPONENT_PATHS: tuple[tuple[PathPart, ...], ...] = (
    ("software", "code_commit"),
    ("software", "dependency_lock_digest"),
    ("world_clock", "schema_version"),
    ("world_clock", "mode"),
    ("world_clock", "as_of"),
    ("world_clock", "seed"),
    ("world_clock", "provenance"),
    ("world_clock", "provenance", "kind"),
    ("world_clock", "provenance", "reference"),
    ("world_clock", "provenance", "version"),
    ("source_policy", "policy_version"),
    ("source_policy", "snapshot_digest"),
    ("source_policy", "adapters"),
    ("source_policy", "denied_adapters"),
    ("source_policy", "adapters", 0, "adapter"),
    ("source_policy", "adapters", 0, "version"),
    ("source_policy", "adapters", 0, "enabled"),
    ("model_assignments", 0, "role"),
    ("model_assignments", 0, "provider"),
    ("model_assignments", 0, "model"),
    ("model_assignments", 0, "version"),
    ("model_assignments", 0, "prompt"),
    ("model_assignments", 0, "prompt", "path"),
    ("model_assignments", 0, "prompt", "version"),
    ("model_assignments", 0, "prompt", "sha256"),
    ("model_assignments", 0, "schema"),
    ("model_assignments", 0, "schema", "id"),
    ("model_assignments", 0, "schema", "version"),
    ("model_assignments", 0, "schema", "sha256"),
    ("model_assignments", 0, "parameters"),
    ("model_assignments", 0, "parameters", "temperature"),
    ("model_assignments", 0, "parameters", "top_p"),
    ("model_assignments", 0, "parameters", "max_output_tokens"),
    ("model_assignments", 0, "parameters", "seed"),
    ("model_assignments", 0, "fallback_policy"),
    ("extraction_policy", "adapter"),
    ("extraction_policy", "adapter_version"),
    ("extraction_policy", "policy_version"),
    ("extraction_policy", "predicate_registry_version"),
    ("extraction_policy", "max_claims_per_document"),
    ("resolution_policy", "adapter"),
    ("resolution_policy", "adapter_version"),
    ("resolution_policy", "policy_version"),
    ("resolution_policy", "merge_threshold_bps"),
    ("resolution_policy", "abstain_below_bps"),
    ("adjudication_policy", "adapter"),
    ("adjudication_policy", "adapter_version"),
    ("adjudication_policy", "policy_version"),
    ("adjudication_policy", "evidence_bar_version"),
    ("adjudication_policy", "acceptance_threshold_bps"),
    ("adjudication_policy", "minimum_independence_groups"),
    ("budgets", "max_source_requests"),
    ("budgets", "max_model_requests"),
    ("budgets", "max_tokens"),
    ("budgets", "max_cost_microusd"),
    ("budgets", "max_run_seconds"),
    ("budgets", "max_task_seconds"),
    ("semaphores", "global_research"),
    ("semaphores", "model_calls"),
    ("semaphores", "per_source"),
    ("semaphores", "per_source", 0, "adapter"),
    ("semaphores", "per_source", 0, "max_concurrency"),
    ("semaphores", "per_source", 0, "requests_per_minute"),
    ("orchestration", "adapter"),
    ("orchestration", "adapter_version"),
    ("orchestration", "research_adapter"),
    ("orchestration", "research_adapter_version"),
    ("orchestration", "concurrency_mode"),
    ("orchestration", "retry"),
    ("orchestration", "retry", "max_attempts"),
    ("orchestration", "retry", "backoff_ms"),
    ("orchestration", "retry", "jitter"),
    ("storage", "adapter"),
    ("storage", "adapter_version"),
    ("storage", "migration_version"),
    ("storage", "mailbox_format_version"),
    ("storage", "projection_version"),
    ("recording", "mode"),
    ("recording", "format_version"),
    ("recording", "recording_set_digest"),
    ("recording", "capture_responses"),
    ("recording", "network_policy"),
    ("recording", "on_miss"),
    ("scope", "feature_ids"),
    ("scope", "query_classes"),
    ("scope", "dataset_version"),
    ("scope", "target_set_digest"),
)

DISTINCT_MODEL_PROVIDER_CONSTRAINT: JsonObject = {
    "operation": "not_equal_by_key",
    "collection": "/model_assignments",
    "key": "role",
    "left": "extractor",
    "right": "judge",
    "field": "provider",
}

MODEL_ROLE_COMPLETENESS_CONSTRAINT: JsonObject = {
    "operation": "exactly_one_by_key",
    "collection": "/model_assignments",
    "key": "role",
    "values": list(M1_MODEL_ROLES),
}

REPLAY_CONSTRAINT: JsonObject = {
    "operation": "replay_requires",
    "mode": "/recording/mode",
    "when": "replay",
    "equals": {
        "/recording/network_policy": "deny",
        "/recording/on_miss": "incomplete",
        "/recording/capture_responses": False,
        "/orchestration/concurrency_mode": "deterministic",
    },
}


class _ValidationFailure(Protocol):
    absolute_path: Iterable[str | int]
    validator: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationFailure]: ...


def _load_schema() -> JsonObject:
    if not SCHEMA_PATH.is_file():
        pytest.skip(
            "CTR-015 behavioral cases await contracts/schema/run_config.schema.json; "
            "the explicit schema-presence test records the red boundary"
        )
    try:
        parsed: object = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        pytest.fail(f"CTR-015 schema must be readable JSON: {error}", pytrace=False)
    if not isinstance(parsed, dict):
        pytest.fail("CTR-015 schema root must be a JSON object", pytrace=False)
    return cast(JsonObject, parsed)


def _load_world_clock_schema() -> JsonObject:
    if not WORLD_CLOCK_SCHEMA_PATH.is_file():
        pytest.fail(
            "CTR-015 references the accepted CTR-028 WorldClock schema, but its local registry "
            "resource is missing",
            pytrace=False,
        )
    try:
        parsed: object = json.loads(WORLD_CLOCK_SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        pytest.fail(f"CTR-028 WorldClock schema must be readable JSON: {error}", pytrace=False)
    if not isinstance(parsed, dict):
        pytest.fail("CTR-028 WorldClock schema root must be a JSON object", pytrace=False)
    return cast(JsonObject, parsed)


def _load_model_assignment_schema() -> JsonObject:
    if not MODEL_ASSIGNMENT_SCHEMA_PATH.is_file():
        pytest.fail(
            "CTR-015 references the accepted CTR-029 ModelAssignment schema, but its local "
            "registry resource is missing",
            pytrace=False,
        )
    try:
        parsed: object = json.loads(MODEL_ASSIGNMENT_SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        pytest.fail(f"CTR-029 ModelAssignment schema must be readable JSON: {error}", pytrace=False)
    if not isinstance(parsed, dict):
        pytest.fail("CTR-029 ModelAssignment schema root must be a JSON object", pytrace=False)
    return cast(JsonObject, parsed)


def _jsonschema_api() -> tuple[
    Callable[[object], None], Callable[..., object], Callable[[], object]
]:
    module = import_module("jsonschema")
    draft_validator = getattr(module, "Draft202012Validator")
    check_schema = cast(Callable[[object], None], getattr(draft_validator, "check_schema"))
    validator_factory = cast(Callable[..., object], draft_validator)
    format_checker_factory = cast(Callable[[], object], getattr(module, "FormatChecker"))
    return check_schema, validator_factory, format_checker_factory


def _offline_registry() -> object:
    module = import_module("referencing")
    registry_factory = cast(Callable[[], object], getattr(module, "Registry"))
    resource_class = getattr(module, "Resource")
    from_contents = cast(Callable[[object], object], getattr(resource_class, "from_contents"))
    registry = registry_factory()
    for schema_id, schema in (
        (WORLD_CLOCK_SCHEMA_ID, _load_world_clock_schema()),
        (MODEL_ASSIGNMENT_SCHEMA_ID, _load_model_assignment_schema()),
    ):
        with_resource = cast(Callable[[str, object], object], getattr(registry, "with_resource"))
        registry = with_resource(schema_id, from_contents(schema))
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
    parent = _object(_at_path(document, path[:-1]), repr(path))
    del parent[field]


def _pointer_value(document: JsonObject, pointer: str) -> object:
    assert pointer.startswith("/") and "~" not in pointer, (
        f"fixture supports simple canonical JSON Pointers, got {pointer!r}"
    )
    return _at_path(document, tuple(pointer[1:].split("/")))


def _canonical_projection(document: JsonObject) -> JsonObject:
    return {
        pointer[1:]: deepcopy(_pointer_value(document, pointer)) for pointer in HASHED_PROJECTION
    }


def _canonical_bytes(document: JsonObject) -> bytes:
    """RFC 8785 bytes for the fixture's integer/string/boolean/null value domain."""
    return json.dumps(
        _canonical_projection(document),
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _expected_config_hash(document: JsonObject) -> str:
    return hashlib.sha256(_canonical_bytes(document)).hexdigest()


def _model_assignment_index(document: JsonObject, role: str) -> int:
    assignments = _array(document["model_assignments"], "model_assignments")
    matches = [
        index
        for index, assignment in enumerate(assignments)
        if _object(assignment, "model assignment").get("role") == role
    ]
    assert len(matches) == 1, f"fixture requires one {role!r} model assignment"
    return matches[0]


def _model_assignment(document: JsonObject, role: str) -> JsonObject:
    assignments = _array(document["model_assignments"], "model_assignments")
    return _object(assignments[_model_assignment_index(document, role)], "model assignment")


def _schema_declares_claimset_key_manifest() -> bool:
    definitions = _load_schema().get("$defs")
    if not isinstance(definitions, dict):
        return False
    orchestration = definitions.get("orchestration")
    if not isinstance(orchestration, dict):
        return False
    properties = orchestration.get("properties")
    return isinstance(properties, dict) and "claimset_key_manifest" in properties


def _valid_claimset_key_manifest() -> JsonObject:
    return {
        "manifest_version": "1.0.0",
        "keys": [
            {
                "key_id": "producer-signing-key-2026-08",
                "public_key": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
                "valid_from": "2026-08-01T00:00:00Z",
                "valid_to": "2026-09-30T23:59:59Z",
                "state": "retired",
            },
            {
                "key_id": "producer-signing-key-2026-09",
                "public_key": "11qYAYKxCrfVS_7TyWQHOg7hcvPapiMlrwIaaPcHURo",
                "valid_from": "2026-09-01T00:00:00Z",
                "valid_to": None,
                "state": "active",
            },
        ],
    }


def _stable_ordering_contract() -> tuple[JsonObject, ...]:
    if _schema_declares_claimset_key_manifest():
        return (*STABLE_ORDERING, CLAIMSET_KEY_ORDERING)
    return STABLE_ORDERING


def _valid_config() -> JsonObject:
    config: JsonObject = {
        "schema_version": "1.0.0",
        "canonicalization_version": "RFC8785-1.0.0",
        "software": {
            "code_commit": "1" * 40,
            "dependency_lock_digest": "2" * 64,
        },
        "world_clock": {
            "schema_version": "1.0.0",
            "mode": "synthetic",
            "as_of": "2025-01-31T23:59:59Z",
            "seed": 1729,
            "provenance": {
                "kind": "scenario",
                "reference": "sim-scenario:mil1-one-company",
                "version": "1.0.0",
            },
        },
        "source_policy": {
            "policy_version": "source-policy-v1",
            "snapshot_digest": "3" * 64,
            "adapters": [
                {
                    "adapter": "gleif",
                    "version": "gleif-adapter-v1",
                    "enabled": True,
                },
                {
                    "adapter": "synthetic",
                    "version": "synthetic-adapter-v1",
                    "enabled": True,
                },
            ],
            "denied_adapters": ["opensanctions", "prelinked-sanctions-graph"],
        },
        "model_assignments": [
            {
                "role": "adjudicator",
                "provider": "anthropic",
                "model": "claude-sonnet-4-5",
                "version": "2026-08-05",
                "prompt": {
                    "path": "prompts/adjudication/decision-v1.md",
                    "version": "decision-v1",
                    "sha256": "d" * 64,
                },
                "schema": {
                    "id": "CTR-011",
                    "version": "1.0.0",
                    "sha256": "e" * 64,
                },
                "parameters": {
                    "temperature": 0,
                    "top_p": 1,
                    "max_output_tokens": 4096,
                    "seed": 1729,
                },
                "fallback_policy": "forbid",
            },
            {
                "role": "extractor",
                "provider": "openai",
                "model": "gpt-5-mini",
                "version": "2026-08-01",
                "prompt": {
                    "path": "prompts/extraction/claim-v1.md",
                    "version": "claim-v1",
                    "sha256": "4" * 64,
                },
                "schema": {
                    "id": "CTR-004",
                    "version": "1.0.0",
                    "sha256": "5" * 64,
                },
                "parameters": {
                    "temperature": 0,
                    "top_p": 1,
                    "max_output_tokens": 4096,
                    "seed": 1729,
                },
                "fallback_policy": "forbid",
            },
            {
                "role": "judge",
                "provider": "google",
                "model": "gemini-2.5-flash",
                "version": "2026-06-17",
                "prompt": {
                    "path": "prompts/adjudication/entailment-v1.md",
                    "version": "entailment-v1",
                    "sha256": "6" * 64,
                },
                "schema": {
                    "id": "CTR-006",
                    "version": "1.0.0",
                    "sha256": "7" * 64,
                },
                "parameters": {
                    "temperature": 0,
                    "top_p": 1,
                    "max_output_tokens": 2048,
                    "seed": 1729,
                },
                "fallback_policy": "forbid",
            },
            {
                "role": "planner",
                "provider": "openai",
                "model": "gpt-5-mini",
                "version": "2026-08-01",
                "prompt": {
                    "path": "prompts/planning/day-v1.md",
                    "version": "day-plan-v1",
                    "sha256": "0" * 64,
                },
                "schema": {
                    "id": "CTR-031",
                    "version": "1.0.0",
                    "sha256": "1" * 64,
                },
                "parameters": {
                    "temperature": 0,
                    "top_p": 1,
                    "max_output_tokens": 4096,
                    "seed": 1729,
                },
                "fallback_policy": "forbid",
            },
            {
                "role": "researcher",
                "provider": "openai",
                "model": "gpt-5-mini",
                "version": "2026-08-01",
                "prompt": {
                    "path": "prompts/research/task-v1.md",
                    "version": "research-v1",
                    "sha256": "8" * 64,
                },
                "schema": {
                    "id": "CTR-009",
                    "version": "1.0.0",
                    "sha256": "9" * 64,
                },
                "parameters": {
                    "temperature": 0,
                    "top_p": 1,
                    "max_output_tokens": 8192,
                    "seed": 1729,
                },
                "fallback_policy": "forbid",
            },
            {
                "role": "resolver",
                "provider": "mistral",
                "model": "mistral-large",
                "version": "2026-07-15",
                "prompt": {
                    "path": "prompts/resolution/entity-v1.md",
                    "version": "entity-resolution-v1",
                    "sha256": "2" * 64,
                },
                "schema": {
                    "id": "CTR-010",
                    "version": "1.0.0",
                    "sha256": "3" * 64,
                },
                "parameters": {
                    "temperature": 0,
                    "top_p": 1,
                    "max_output_tokens": 4096,
                    "seed": 1729,
                },
                "fallback_policy": "forbid",
            },
        ],
        "extraction_policy": {
            "adapter": "structured-claim-extractor",
            "adapter_version": "1.0.0",
            "policy_version": "extraction-policy-v1",
            "predicate_registry_version": "predicate-registry-v1",
            "max_claims_per_document": 100,
        },
        "resolution_policy": {
            "adapter": "deterministic-candidates",
            "adapter_version": "1.0.0",
            "policy_version": "resolution-policy-v1",
            "merge_threshold_bps": 9500,
            "abstain_below_bps": 7000,
        },
        "adjudication_policy": {
            "adapter": "evidence-weighted",
            "adapter_version": "1.0.0",
            "policy_version": "adjudication-policy-v1",
            "evidence_bar_version": "evidence-bar-v1",
            "acceptance_threshold_bps": 8500,
            "minimum_independence_groups": 1,
        },
        "budgets": {
            "max_source_requests": 100,
            "max_model_requests": 100,
            "max_tokens": 1_000_000,
            "max_cost_microusd": 10_000_000,
            "max_run_seconds": 3600,
            "max_task_seconds": 300,
        },
        "semaphores": {
            "global_research": 4,
            "model_calls": 2,
            "per_source": [
                {
                    "adapter": "gleif",
                    "max_concurrency": 2,
                    "requests_per_minute": 60,
                },
                {
                    "adapter": "synthetic",
                    "max_concurrency": 4,
                    "requests_per_minute": 600,
                },
            ],
        },
        "orchestration": {
            "adapter": "blackboard",
            "adapter_version": "langgraph-1.2.11",
            "research_adapter": "bounded-source-research",
            "research_adapter_version": "1.0.0",
            "concurrency_mode": "deterministic",
            "retry": {
                "max_attempts": 3,
                "backoff_ms": 250,
                "jitter": "seeded",
            },
        },
        "storage": {
            "adapter": "postgres-neo4j-derived",
            "adapter_version": "1.0.0",
            "migration_version": "0001-contract-spine",
            "mailbox_format_version": "1.0.0",
            "projection_version": "1.0.0",
        },
        "recording": {
            "mode": "replay",
            "format_version": "1.0.0",
            "recording_set_digest": "a" * 64,
            "capture_responses": False,
            "network_policy": "deny",
            "on_miss": "incomplete",
        },
        "scope": {
            "feature_ids": ["BEH-001", "BEH-034"],
            "query_classes": ["DELTA", "PROFILE"],
            "dataset_version": "b" * 64,
            "target_set_digest": "c" * 64,
        },
    }
    if _schema_declares_claimset_key_manifest():
        _object(config["orchestration"], "orchestration")["claimset_key_manifest"] = (
            _valid_claimset_key_manifest()
        )
    config["config_hash"] = _expected_config_hash(config)
    return config


def _ordering_errors(document: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    for rule in _stable_ordering_contract():
        pointer = rule["path"]
        key = rule["key"]
        path = tuple(pointer[1:].split("/"))
        try:
            values = _array(_pointer_value(document, pointer), pointer)
            if key == "$value":
                ordering_keys = values
            else:
                ordering_keys = [_object(value, pointer).get(key) for value in values]
        except (AssertionError, KeyError, IndexError, TypeError) as error:
            errors.add(
                (
                    path,
                    HASH_DECLARATION,
                    f"cannot apply stable ordering: {error}",
                )
            )
            continue
        if not all(isinstance(value, str) for value in ordering_keys):
            errors.add((path, HASH_DECLARATION, "ordering keys must be strings"))
            continue
        string_keys = cast(list[str], ordering_keys)
        if len(string_keys) != len(set(string_keys)):
            errors.add((path, HASH_DECLARATION, f"duplicate {key} value"))
        if string_keys != sorted(string_keys):
            errors.add((path, HASH_DECLARATION, f"must be sorted by {key}"))
    return errors


def _cross_field_errors(document: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    try:
        assignments = _array(document.get("model_assignments"), "model_assignments")
        roles = tuple(
            _object(assignment, "model assignment").get("role") for assignment in assignments
        )
    except (AssertionError, KeyError, IndexError, TypeError) as error:
        errors.add(
            (
                ("model_assignments",),
                CROSS_FIELD_DECLARATION,
                f"malformed M1 model roster: {error}",
            )
        )
    else:
        if roles != M1_MODEL_ROLES:
            errors.add(
                (
                    ("model_assignments",),
                    CROSS_FIELD_DECLARATION,
                    "M1 requires exactly one sorted assignment for every accepted role",
                )
            )

    try:
        extractor = _model_assignment(document, "extractor")
        judge = _model_assignment(document, "judge")
    except (AssertionError, KeyError, IndexError, TypeError) as error:
        errors.add(((), CROSS_FIELD_DECLARATION, str(error)))
    else:
        if extractor.get("provider") == judge.get("provider"):
            errors.add(
                (
                    ("model_assignments",),
                    CROSS_FIELD_DECLARATION,
                    "extractor and judge providers must differ",
                )
            )

    try:
        recording = _object(document.get("recording"), "recording")
        orchestration = _object(document.get("orchestration"), "orchestration")
    except (AssertionError, KeyError, TypeError) as error:
        errors.add(((), CROSS_FIELD_DECLARATION, f"malformed replay inputs: {error}"))
        return errors
    if recording.get("mode") == "replay":
        required = {
            "network_policy": "deny",
            "on_miss": "incomplete",
            "capture_responses": False,
        }
        for field, expected in required.items():
            if recording.get(field) != expected:
                errors.add(
                    (
                        ("recording", field),
                        CROSS_FIELD_DECLARATION,
                        f"replay requires {field}={expected!r}",
                    )
                )
        if orchestration.get("concurrency_mode") != "deterministic":
            errors.add(
                (
                    ("orchestration", "concurrency_mode"),
                    CROSS_FIELD_DECLARATION,
                    "replay requires deterministic orchestration",
                )
            )
    return errors


def _hash_errors(document: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    config_hash = document.get("config_hash")
    if not isinstance(config_hash, str):
        errors.add(
            (
                ("config_hash",),
                HASH_DECLARATION,
                "config_hash must be present as a string",
            )
        )
    try:
        expected = _expected_config_hash(document)
    except (AssertionError, KeyError, IndexError, TypeError, ValueError) as error:
        errors.add(
            (
                (),
                HASH_DECLARATION,
                f"canonical projection is incomplete or malformed: {error}",
            )
        )
    else:
        if config_hash != expected:
            errors.add(
                (
                    ("config_hash",),
                    HASH_DECLARATION,
                    "config_hash does not match the canonical projection",
                )
            )
    return errors


def _harness_errors(document: JsonObject) -> set[ErrorFingerprint]:
    """Apply all non-JSON-Schema constraints without assuming valid input."""
    return _hash_errors(document) | _ordering_errors(document) | _cross_field_errors(document)


def _contract_errors(document: JsonObject) -> set[ErrorFingerprint]:
    errors = _schema_errors(document)
    schema = _load_schema()
    declaration = schema.get(HASH_DECLARATION)
    if not isinstance(declaration, dict):
        errors.add(((), HASH_DECLARATION, "canonical config-hash declaration is missing"))
    errors.update(_harness_errors(document))
    return errors


def _format_errors(errors: set[ErrorFingerprint]) -> str:
    return "\n".join(repr(error) for error in sorted(errors))


def _assert_accepted(document: JsonObject) -> None:
    errors = _contract_errors(document)
    assert not errors, "CTR-015 unexpectedly rejected a complete RunConfig:\n" + _format_errors(
        errors
    )


def _assert_new_schema_error(
    valid: JsonObject,
    invalid: JsonObject,
    expected_path: Sequence[PathPart] | None = None,
) -> None:
    baseline = _schema_errors(valid)
    assert not baseline, "valid CTR-015 fixture has schema errors:\n" + _format_errors(baseline)
    new_errors = _schema_errors(invalid) - baseline
    assert new_errors, "invalid RunConfig introduced no JSON Schema error"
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
    assert not baseline, "valid CTR-015 fixture has contract errors:\n" + _format_errors(baseline)
    new_errors = _contract_errors(invalid) - baseline
    assert new_errors, "invalid RunConfig introduced no schema or contract-harness error"
    if expected_path is not None:
        normalized = tuple(str(part) for part in expected_path)
        assert any(path[: len(normalized)] == normalized for path, _, _ in new_errors), (
            f"expected an error at {normalized!r}; got:\n{_format_errors(new_errors)}"
        )


def _mutate_axis(document: JsonObject, pointer: str) -> None:
    mutations: Mapping[str, Callable[[JsonObject], None]] = {
        "/schema_version": lambda value: value.__setitem__("schema_version", "1.0.1"),
        "/canonicalization_version": lambda value: value.__setitem__(
            "canonicalization_version", "RFC8785-1.0.1"
        ),
        "/software": lambda value: _object(value["software"], "software").__setitem__(
            "code_commit", "d" * 40
        ),
        "/world_clock": lambda value: _object(value["world_clock"], "world_clock").__setitem__(
            "seed", 1730
        ),
        "/source_policy": lambda value: _object(
            value["source_policy"], "source_policy"
        ).__setitem__("snapshot_digest", "d" * 64),
        "/model_assignments": lambda value: _model_assignment(value, "extractor").__setitem__(
            "version", "2026-08-02"
        ),
        "/extraction_policy": lambda value: _object(
            value["extraction_policy"], "extraction_policy"
        ).__setitem__("max_claims_per_document", 101),
        "/resolution_policy": lambda value: _object(
            value["resolution_policy"], "resolution_policy"
        ).__setitem__("merge_threshold_bps", 9600),
        "/adjudication_policy": lambda value: _object(
            value["adjudication_policy"], "adjudication_policy"
        ).__setitem__("minimum_independence_groups", 2),
        "/budgets": lambda value: _object(value["budgets"], "budgets").__setitem__(
            "max_tokens", 1_000_001
        ),
        "/semaphores": lambda value: _object(value["semaphores"], "semaphores").__setitem__(
            "global_research", 5
        ),
        "/orchestration": lambda value: _object(
            _object(value["orchestration"], "orchestration")["retry"], "retry"
        ).__setitem__("max_attempts", 4),
        "/storage": lambda value: _object(value["storage"], "storage").__setitem__(
            "migration_version", "0002-contract-spine"
        ),
        "/recording": lambda value: _object(value["recording"], "recording").__setitem__(
            "recording_set_digest", "d" * 64
        ),
        "/scope": lambda value: _object(value["scope"], "scope").__setitem__(
            "dataset_version", "d" * 64
        ),
    }
    mutations[pointer](document)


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


def test_ctr_015_run_config_schema_exists_as_the_single_type_source() -> None:
    assert SCHEMA_PATH.is_file(), (
        "CTR-015 requires contracts/schema/run_config.schema.json; application types cannot "
        "substitute for the missing boundary"
    )


def test_ctr_015_contract_harness_is_total_and_fails_closed_on_bad_inputs() -> None:
    assert not _harness_errors(_valid_config())

    wrong_source_type = _valid_config()
    wrong_source_type["source_policy"] = []

    wrong_models_type = _valid_config()
    wrong_models_type["model_assignments"] = {}

    wrong_recording_type = _valid_config()
    wrong_recording_type["recording"] = "replay"

    malformed_ordering_item = _valid_config()
    _array(
        _object(malformed_ordering_item["source_policy"], "source_policy")["adapters"],
        "source adapters",
    )[0] = 7

    noncanonical_number = _valid_config()
    _object(
        _model_assignment(noncanonical_number, "extractor")["parameters"],
        "parameters",
    )["temperature"] = float("nan")

    missing_role = _valid_config()
    assignments = _array(missing_role["model_assignments"], "model_assignments")
    assignments[:] = [
        assignment
        for assignment in assignments
        if _object(assignment, "model assignment").get("role") != "planner"
    ]
    missing_role["config_hash"] = _expected_config_hash(missing_role)

    duplicate_role = _valid_config()
    duplicate_assignments = _array(duplicate_role["model_assignments"], "model_assignments")
    duplicate_assignments.append(deepcopy(_model_assignment(duplicate_role, "planner")))
    duplicate_assignments.sort(
        key=lambda item: cast(str, _object(item, "model assignment")["role"])
    )
    duplicate_role["config_hash"] = _expected_config_hash(duplicate_role)

    unknown_role = _valid_config()
    _model_assignment(unknown_role, "resolver")["role"] = "reviewer"
    _array(unknown_role["model_assignments"], "model_assignments").sort(
        key=lambda item: cast(str, _object(item, "model assignment")["role"])
    )
    unknown_role["config_hash"] = _expected_config_hash(unknown_role)

    provider_collision = _valid_config()
    _model_assignment(provider_collision, "judge")["provider"] = _model_assignment(
        provider_collision, "extractor"
    )["provider"]
    provider_collision["config_hash"] = _expected_config_hash(provider_collision)

    cases: tuple[tuple[str, JsonObject], ...] = (
        ("empty", {}),
        ("incomplete", {"config_hash": "a" * 64}),
        ("wrong source type", wrong_source_type),
        ("wrong models type", wrong_models_type),
        ("wrong recording type", wrong_recording_type),
        ("malformed ordering item", malformed_ordering_item),
        ("noncanonical number", noncanonical_number),
        ("missing M1 role", missing_role),
        ("duplicate M1 role", duplicate_role),
        ("unknown M1 role", unknown_role),
        ("extractor/judge provider collision", provider_collision),
    )
    for label, document in cases:
        errors = _harness_errors(document)
        assert errors, f"{label} input must fail closed"

    assert _model_assignment_index(_valid_config(), "extractor") == M1_MODEL_ROLES.index(
        "extractor"
    )
    for malformed, role in (
        (missing_role, "planner"),
        (duplicate_role, "planner"),
        (unknown_role, "resolver"),
    ):
        with pytest.raises(AssertionError):
            _model_assignment_index(malformed, role)


def test_ctr_015_is_an_offline_closed_draft_2020_12_schema() -> None:
    schema = _load_schema()
    check_schema, _, _ = _jsonschema_api()
    check_schema(schema)
    assert schema.get("$schema") == DRAFT_2020_12
    schema_id = schema.get("$id")
    assert isinstance(schema_id, str) and schema_id.endswith("/run_config.schema.json")
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False
    remote_references = [
        reference for reference in _iter_references(schema) if not reference.startswith("#")
    ]
    assert set(remote_references) == {
        WORLD_CLOCK_SCHEMA_ID,
        MODEL_ASSIGNMENT_SCHEMA_ID,
    }
    assert _load_world_clock_schema().get("$id") == WORLD_CLOCK_SCHEMA_ID
    assert _load_model_assignment_schema().get("$id") == MODEL_ASSIGNMENT_SCHEMA_ID


def test_ctr_015_reuses_the_registered_world_clock_and_hashes_its_provenance() -> None:
    schema = _load_schema()
    properties = _object(schema.get("properties"), "schema properties")
    world_clock = _object(properties.get("world_clock"), "world_clock schema")
    assert world_clock.get("$ref") == WORLD_CLOCK_SCHEMA_ID

    definitions = schema.get("$defs", {})
    assert isinstance(definitions, dict)
    assert "world_clock" not in definitions, (
        "CTR-028 is the single WorldClock type source; RunConfig must not duplicate its shape"
    )

    config = _valid_config()
    _assert_accepted(config)
    changed = deepcopy(config)
    provenance = _object(
        _object(changed["world_clock"], "world_clock")["provenance"],
        "world_clock provenance",
    )
    provenance["version"] = "1.0.1"
    assert _expected_config_hash(changed) != config["config_hash"]
    _assert_new_contract_error(config, changed, ("config_hash",))
    changed["config_hash"] = _expected_config_hash(changed)
    _assert_accepted(changed)


def test_ctr_015_reuses_ctr_029_as_the_only_model_assignment_type_source() -> None:
    schema = _load_schema()
    properties = _object(schema.get("properties"), "schema properties")
    assignments = _object(properties.get("model_assignments"), "model assignments schema")
    items = _object(assignments.get("items"), "model assignment items")
    assert items.get("$ref") == MODEL_ASSIGNMENT_SCHEMA_ID

    definitions = schema.get("$defs", {})
    assert isinstance(definitions, dict)
    duplicated_assignment_definitions = {
        "model_assignment",
        "prompt_identity",
        "schema_identity",
        "model_parameters",
    }.intersection(definitions)
    assert not duplicated_assignment_definitions, (
        "CTR-029 is the single ModelAssignment type source; RunConfig duplicated "
        f"{sorted(duplicated_assignment_definitions)!r}"
    )

    _assert_accepted(_valid_config())


def test_ctr_015_accepts_a_complete_replayable_configuration() -> None:
    config = _valid_config()
    _assert_accepted(config)
    assert config["config_hash"] == _expected_config_hash(config)


def test_ctr_015_hashes_the_complete_six_role_m1_model_roster() -> None:
    config = _valid_config()
    assignments = _array(config["model_assignments"], "model_assignments")
    roles = tuple(
        cast(str, _object(assignment, "model assignment")["role"]) for assignment in assignments
    )
    assert roles == M1_MODEL_ROLES
    _assert_accepted(config)

    for role in M1_MODEL_ROLES:
        changed = deepcopy(config)
        assignment = _model_assignment(changed, role)
        assignment["version"] = f"{assignment['version']}-next"
        assert _expected_config_hash(changed) != config["config_hash"]


@pytest.mark.parametrize("role", M1_MODEL_ROLES)
def test_ctr_015_requires_exactly_one_assignment_for_each_m1_role(role: str) -> None:
    valid = _valid_config()

    missing = deepcopy(valid)
    assignments = _array(missing["model_assignments"], "model_assignments")
    assignments[:] = [
        assignment
        for assignment in assignments
        if _object(assignment, "model assignment").get("role") != role
    ]
    missing["config_hash"] = _expected_config_hash(missing)
    _assert_new_schema_error(valid, missing, ("model_assignments",))

    duplicate = deepcopy(valid)
    duplicate_assignments = _array(duplicate["model_assignments"], "model_assignments")
    duplicate_assignments.append(deepcopy(_model_assignment(duplicate, role)))
    duplicate_assignments.sort(
        key=lambda item: cast(str, _object(item, "model assignment")["role"])
    )
    duplicate["config_hash"] = _expected_config_hash(duplicate)
    _assert_new_contract_error(valid, duplicate, ("model_assignments",))


def test_ctr_015_rejects_an_unknown_model_role() -> None:
    valid = _valid_config()
    invalid = deepcopy(valid)
    _model_assignment(invalid, "resolver")["role"] = "reviewer"
    _array(invalid["model_assignments"], "model_assignments").sort(
        key=lambda item: cast(str, _object(item, "model assignment")["role"])
    )
    invalid["config_hash"] = _expected_config_hash(invalid)
    _assert_new_schema_error(valid, invalid, ("model_assignments",))


def test_ctr_015_accepts_an_explicit_capture_configuration() -> None:
    config = _valid_config()
    recording = _object(config["recording"], "recording")
    recording.update(
        {
            "mode": "capture",
            "capture_responses": True,
            "network_policy": "allowlisted",
            "on_miss": "capture",
        }
    )
    config["config_hash"] = _expected_config_hash(config)
    _assert_accepted(config)


def test_ctr_015_declares_the_exact_canonical_sha256_projection() -> None:
    schema = _load_schema()
    properties = schema.get("properties")
    required = schema.get("required")
    declaration = schema.get(HASH_DECLARATION)
    assert isinstance(properties, dict)
    assert isinstance(required, list)
    assert set(properties) == ROOT_FIELDS
    assert set(required) == ROOT_FIELDS
    assert isinstance(declaration, dict)
    assert declaration.get("algorithm") == "sha256"
    assert declaration.get("canonicalization") == "RFC8785"
    assert declaration.get("canonicalization_version_path") == "/canonicalization_version"
    projection = declaration.get("projection")
    stable_ordering = declaration.get("stable_ordering")
    excluded_execution_fields = declaration.get("excluded_execution_fields")
    assert isinstance(projection, list)
    assert isinstance(stable_ordering, list)
    assert isinstance(excluded_execution_fields, list)
    assert projection == list(HASHED_PROJECTION)
    assert stable_ordering == list(_stable_ordering_contract())
    assert set(excluded_execution_fields) == set(EXECUTION_ENVELOPE_FIELDS)
    assert "/config_hash" not in HASHED_PROJECTION

    hash_schema = properties.get("config_hash")
    schema_version = properties.get("schema_version")
    canonicalization_version = properties.get("canonicalization_version")
    assert isinstance(hash_schema, dict)
    assert hash_schema.get("type") == "string"
    assert hash_schema.get("pattern") == "^[0-9a-f]{64}$"
    assert hash_schema.get("readOnly") is True
    for version_schema in (schema_version, canonicalization_version):
        assert isinstance(version_schema, dict)
        assert version_schema.get("type") == "string"
        assert version_schema.get("readOnly") is True


def test_ctr_015_declares_cross_field_rules_that_json_schema_cannot_compare() -> None:
    schema = _load_schema()
    constraints = schema.get(CROSS_FIELD_DECLARATION)
    assert isinstance(constraints, list)
    assert DISTINCT_MODEL_PROVIDER_CONSTRAINT in constraints
    assert MODEL_ROLE_COMPLETENESS_CONSTRAINT in constraints
    assert REPLAY_CONSTRAINT in constraints


@pytest.mark.parametrize("axis", HASHED_PROJECTION)
def test_ctr_015_every_outcome_axis_is_required_and_changes_the_hash(axis: str) -> None:
    valid = _valid_config()
    missing = deepcopy(valid)
    del missing[axis[1:]]
    _assert_new_schema_error(valid, missing, ())

    changed = deepcopy(valid)
    _mutate_axis(changed, axis)
    changed_hash = _expected_config_hash(changed)
    assert changed_hash != valid["config_hash"]

    stale_hash = deepcopy(changed)
    stale_hash["config_hash"] = valid["config_hash"]
    _assert_new_contract_error(valid, stale_hash, ("config_hash",))

    changed["config_hash"] = changed_hash
    _assert_accepted(changed)


@pytest.mark.parametrize("path", REQUIRED_COMPONENT_PATHS)
def test_ctr_015_requires_every_component_of_each_outcome_axis(
    path: tuple[PathPart, ...],
) -> None:
    valid = _valid_config()
    invalid = deepcopy(valid)
    _delete_path(invalid, path)
    invalid["config_hash"] = _expected_config_hash(invalid)
    _assert_new_schema_error(valid, invalid, path[:-1])


@settings(max_examples=30, deadline=None)
@given(seed=st.integers(min_value=0, max_value=2**63 - 1))
def test_ctr_015_arbitrary_world_clock_seeds_cannot_reuse_a_config_hash(seed: int) -> None:
    assume(seed != 1729)
    valid = _valid_config()
    changed = deepcopy(valid)
    _object(changed["world_clock"], "world_clock")["seed"] = seed
    _assert_new_contract_error(valid, changed, ("config_hash",))
    changed["config_hash"] = _expected_config_hash(changed)
    _assert_accepted(changed)


def test_ctr_015_canonical_hash_ignores_mapping_insertion_order_only() -> None:
    original = _valid_config()
    reordered = cast(JsonObject, dict(reversed(list(original.items()))))
    reordered["world_clock"] = dict(
        reversed(list(_object(original["world_clock"], "world_clock").items()))
    )
    reordered["config_hash"] = original["config_hash"]
    assert _expected_config_hash(reordered) == original["config_hash"]
    _assert_accepted(reordered)


@pytest.mark.parametrize(
    "path",
    (
        ("source_policy", "adapters"),
        ("source_policy", "denied_adapters"),
        ("model_assignments",),
        ("semaphores", "per_source"),
        ("scope", "feature_ids"),
        ("scope", "query_classes"),
    ),
)
def test_ctr_015_rejects_noncanonical_array_order(path: tuple[str, ...]) -> None:
    valid = _valid_config()
    invalid = deepcopy(valid)
    values = _array(_at_path(invalid, path), repr(path))
    values.reverse()
    invalid["config_hash"] = _expected_config_hash(invalid)
    _assert_new_contract_error(valid, invalid, path)


@pytest.mark.parametrize(
    ("path", "key", "alternate_field"),
    (
        (("source_policy", "adapters"), "adapter", "version"),
        (("model_assignments",), "role", "model"),
        (("semaphores", "per_source"), "adapter", "requests_per_minute"),
    ),
)
def test_ctr_015_rejects_duplicate_keyed_assignments(
    path: tuple[str, ...], key: str, alternate_field: str
) -> None:
    valid = _valid_config()
    invalid = deepcopy(valid)
    values = _array(_at_path(invalid, path), repr(path))
    duplicate = deepcopy(_object(values[0], repr(path)))
    original_alternate = duplicate[alternate_field]
    duplicate[alternate_field] = (
        original_alternate + 1
        if isinstance(original_alternate, int)
        else f"{original_alternate}-alternate"
    )
    values.append(duplicate)
    values.sort(key=lambda item: cast(str, _object(item, repr(path))[key]))
    invalid["config_hash"] = _expected_config_hash(invalid)
    _assert_new_contract_error(valid, invalid, path)


@pytest.mark.parametrize(
    "path",
    (
        ("source_policy", "denied_adapters"),
        ("scope", "feature_ids"),
        ("scope", "query_classes"),
    ),
)
def test_ctr_015_rejects_duplicate_scalar_scope_values(path: tuple[str, ...]) -> None:
    valid = _valid_config()
    invalid = deepcopy(valid)
    values = _array(_at_path(invalid, path), repr(path))
    values.append(values[0])
    values.sort()
    invalid["config_hash"] = _expected_config_hash(invalid)
    _assert_new_contract_error(valid, invalid, path)


@pytest.mark.parametrize(
    "path",
    (
        ("schema_version",),
        ("canonicalization_version",),
        ("world_clock", "provenance", "reference"),
        ("world_clock", "provenance", "version"),
        ("source_policy", "policy_version"),
        ("source_policy", "adapters", 0, "adapter"),
        ("source_policy", "adapters", 0, "version"),
        ("model_assignments", 0, "role"),
        ("model_assignments", 0, "provider"),
        ("model_assignments", 0, "model"),
        ("model_assignments", 0, "version"),
        ("model_assignments", 0, "prompt", "path"),
        ("model_assignments", 0, "prompt", "version"),
        ("model_assignments", 0, "schema", "id"),
        ("model_assignments", 0, "schema", "version"),
        ("extraction_policy", "policy_version"),
        ("resolution_policy", "policy_version"),
        ("adjudication_policy", "policy_version"),
        ("orchestration", "adapter"),
        ("orchestration", "adapter_version"),
        ("orchestration", "research_adapter"),
        ("orchestration", "research_adapter_version"),
        ("storage", "migration_version"),
        ("recording", "format_version"),
    ),
)
@pytest.mark.parametrize("blank", ("", "   "))
def test_ctr_015_rejects_blank_identifiers(path: tuple[PathPart, ...], blank: str) -> None:
    valid = _valid_config()
    invalid = deepcopy(valid)
    _set_path(invalid, path, blank)
    invalid["config_hash"] = _expected_config_hash(invalid)
    _assert_new_schema_error(valid, invalid, path)


@pytest.mark.parametrize(
    ("path", "invalid_value"),
    (
        (("config_hash",), "A" * 64),
        (("config_hash",), "a" * 63),
        (("schema_version",), "latest"),
        (("canonicalization_version",), "json-sort-keys"),
        (("software", "code_commit"), "not-a-commit"),
        (("software", "dependency_lock_digest"), "f" * 63),
        (("world_clock", "mode"), "wall-clock"),
        (("world_clock", "as_of"), "2025-01-31"),
        (("world_clock", "seed"), -1),
        (("world_clock", "seed"), True),
        (("world_clock", "schema_version"), "latest"),
        (("world_clock", "provenance", "kind"), "ambient"),
        (("source_policy", "snapshot_digest"), "not-a-digest"),
        (("model_assignments", 0, "parameters", "temperature"), -1),
        (("model_assignments", 0, "parameters", "top_p"), 2),
        (("model_assignments", 0, "parameters", "max_output_tokens"), 0),
        (("budgets", "max_source_requests"), 0),
        (("budgets", "max_tokens"), -1),
        (("semaphores", "global_research"), 0),
        (("semaphores", "per_source", 0, "max_concurrency"), 0),
        (("orchestration", "retry", "max_attempts"), 0),
        (("recording", "recording_set_digest"), "f" * 63),
        (("scope", "dataset_version"), "not-a-digest"),
        (("scope", "feature_ids"), []),
        (("scope", "query_classes"), []),
    ),
)
def test_ctr_015_rejects_malformed_or_unbounded_axis_values(
    path: tuple[PathPart, ...], invalid_value: object
) -> None:
    valid = _valid_config()
    invalid = deepcopy(valid)
    _set_path(invalid, path, invalid_value)
    if path != ("config_hash",):
        invalid["config_hash"] = _expected_config_hash(invalid)
    _assert_new_schema_error(valid, invalid, path)


@pytest.mark.parametrize(
    "path",
    (
        (),
        ("software",),
        ("world_clock",),
        ("world_clock", "provenance"),
        ("source_policy",),
        ("source_policy", "adapters", 0),
        ("model_assignments", 0),
        ("model_assignments", 0, "prompt"),
        ("model_assignments", 0, "schema"),
        ("model_assignments", 0, "parameters"),
        ("extraction_policy",),
        ("resolution_policy",),
        ("adjudication_policy",),
        ("budgets",),
        ("semaphores",),
        ("semaphores", "per_source", 0),
        ("orchestration",),
        ("orchestration", "retry"),
        ("storage",),
        ("recording",),
        ("scope",),
    ),
)
def test_ctr_015_closes_every_contract_object(path: tuple[PathPart, ...]) -> None:
    valid = _valid_config()
    invalid = deepcopy(valid)
    target = _object(_at_path(invalid, path), repr(path))
    target["uncontracted_option"] = "must-not-pass"
    invalid["config_hash"] = _expected_config_hash(invalid)
    _assert_new_schema_error(valid, invalid, path)


@pytest.mark.parametrize("field", EXECUTION_ENVELOPE_FIELDS)
def test_ctr_015_rejects_run_envelope_identity_and_telemetry(field: str) -> None:
    valid = _valid_config()
    invalid = deepcopy(valid)
    invalid[field] = "execution-only"
    _assert_new_schema_error(valid, invalid, ())


@pytest.mark.parametrize(
    "required_field",
    (
        "role",
        "provider",
        "model",
        "version",
        "prompt",
        "schema",
        "parameters",
        "fallback_policy",
    ),
)
def test_ctr_015_model_assignments_are_complete_and_never_fall_back(
    required_field: str,
) -> None:
    valid = _valid_config()
    extractor_index = _model_assignment_index(valid, "extractor")
    missing = deepcopy(valid)
    del _model_assignment(missing, "extractor")[required_field]
    missing["config_hash"] = _expected_config_hash(missing)
    _assert_new_schema_error(valid, missing, ("model_assignments", extractor_index))

    if required_field == "fallback_policy":
        fallback = deepcopy(valid)
        _model_assignment(fallback, "extractor")["fallback_policy"] = "nearest-model"
        fallback["config_hash"] = _expected_config_hash(fallback)
        _assert_new_schema_error(valid, fallback, ("model_assignments", extractor_index))


def test_ctr_015_rejects_same_provider_extractor_and_judge_assignments() -> None:
    valid = _valid_config()
    invalid = deepcopy(valid)
    _model_assignment(invalid, "judge")["provider"] = _model_assignment(invalid, "extractor")[
        "provider"
    ]
    invalid["config_hash"] = _expected_config_hash(invalid)
    _assert_new_contract_error(valid, invalid, ("model_assignments",))


@pytest.mark.parametrize(
    ("path", "invalid_value"),
    (
        (("recording", "network_policy"), "allow"),
        (("recording", "on_miss"), "live_fallback"),
        (("recording", "capture_responses"), True),
        (("orchestration", "concurrency_mode"), "concurrent"),
    ),
)
def test_ctr_015_replay_never_silently_changes_live_inputs(
    path: tuple[PathPart, ...], invalid_value: object
) -> None:
    valid = _valid_config()
    invalid = deepcopy(valid)
    _set_path(invalid, path, invalid_value)
    invalid["config_hash"] = _expected_config_hash(invalid)
    _assert_new_contract_error(valid, invalid, path)
