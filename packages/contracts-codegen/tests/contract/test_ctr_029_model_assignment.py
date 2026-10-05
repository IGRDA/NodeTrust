"""CTR-029 contract tests for explicit, replayable model assignments."""

from __future__ import annotations

import copy
import importlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol, cast

import pytest

JsonObject = dict[str, object]

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "model_assignment.schema.json"
SCHEMA_ID = "https://nodetrust.local/schema/model_assignment.schema.json"

M1_MODEL_ROLES = (
    "adjudicator",
    "extractor",
    "judge",
    "planner",
    "researcher",
    "resolver",
)

RUNTIME_CONSTRAINTS: dict[str, JsonObject] = {
    "no-silent-fallback": {
        "id": "no-silent-fallback",
        "enforced_by": "model-port",
        "operation": "hard-fail-without-reroute",
        "fallback_policy_pointer": "/fallback_policy",
        "required_value": "forbid",
        "on_provider_error": "return-typed-failure",
        "forbidden_operation": "substitute-provider-model-or-version",
    },
    "judge-provider-independence": {
        "id": "judge-provider-independence",
        "enforced_by": "model-port",
        "operation": "not-equal-by-role-in-parent",
        "parent_collection": "/model_assignments",
        "role_pointer": "/role",
        "provider_pointer": "/provider",
        "left_role": "extractor",
        "right_role": "judge",
        "failure_mode": "hard-failure",
    },
}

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
    module = importlib.import_module("jsonschema")
    validator_class = cast(_ValidatorClass, getattr(module, "Draft202012Validator"))
    format_checker_class = cast(_FormatCheckerClass, getattr(module, "FormatChecker"))
    return validator_class, format_checker_class


def _load_schema() -> JsonObject:
    assert SCHEMA_PATH.is_file(), (
        "CTR_029 requires contracts/schema/model_assignment.schema.json; "
        "T053 remains red until the schema exists"
    )
    decoded: object = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(decoded, dict), "CTR_029 schema root must be an object"
    return cast(JsonObject, decoded)


def _schema_errors(instance: object) -> list[str]:
    schema = _load_schema()
    validator_class, format_checker_class = _jsonschema_types()
    validator_class.check_schema(schema)
    validator = validator_class(schema, format_checker=format_checker_class())
    errors = sorted(validator.iter_errors(instance), key=lambda error: error.json_path)
    return [f"{error.json_path}: {error.message}" for error in errors]


def _assert_schema_valid(instance: object) -> None:
    errors = _schema_errors(instance)
    assert not errors, "CTR_029 valid ModelAssignment rejected:\n" + "\n".join(errors)


def _assert_schema_invalid(instance: object) -> None:
    errors = _schema_errors(instance)
    assert errors, f"CTR_029 malformed ModelAssignment accepted: {instance!r}"


def _assignment(*, role: str = "extractor", provider: str = "openai") -> JsonObject:
    schema_by_role = {
        "adjudicator": "CTR-011",
        "extractor": "CTR-004",
        "judge": "CTR-006",
        "planner": "CTR-031",
        "researcher": "CTR-002",
        "resolver": "CTR-010",
    }
    return {
        "role": role,
        "provider": provider,
        "model": "gpt-5-mini",
        "version": "2026-08-01",
        "prompt": {
            "path": f"prompts/{role}/v1.md",
            "version": f"{role}-v1",
            "sha256": "a" * 64,
        },
        "schema": {
            "id": schema_by_role.get(role, "CTR-004"),
            "version": "1.0.0",
            "sha256": "b" * 64,
        },
        "parameters": {
            "temperature": 0,
            "top_p": 1,
            "max_output_tokens": 4096,
            "seed": 1729,
        },
        "fallback_policy": "forbid",
    }


def _changed(document: JsonObject, path: tuple[str, ...], value: object) -> JsonObject:
    assert path
    result = copy.deepcopy(document)
    parent = result
    for component in path[:-1]:
        child = parent.get(component)
        assert isinstance(child, dict), f"fixture path is not an object: {path!r}"
        parent = cast(JsonObject, child)
    if value is _DELETE:
        parent.pop(path[-1], None)
    else:
        parent[path[-1]] = value
    return result


def _constraint(schema: object, constraint_id: str) -> JsonObject | None:
    """Find exactly one valid runtime annotation and fail closed on hostile shapes."""
    if not isinstance(schema, dict):
        return None
    candidates = schema.get("x-nodetrust-runtime-constraints")
    if not isinstance(candidates, list):
        return None
    matches: list[JsonObject] = []
    for candidate in candidates:
        if isinstance(candidate, dict) and candidate.get("id") == constraint_id:
            matches.append(cast(JsonObject, candidate))
    if len(matches) != 1:
        return None
    return matches[0]


def _provider_independence_errors(assignments: object) -> list[str]:
    """Total oracle for the cross-assignment rule JSON Schema cannot decide alone."""
    if not isinstance(assignments, list):
        return ["assignments:not-array"]

    by_role: dict[str, list[JsonObject]] = {}
    for assignment in assignments:
        if not isinstance(assignment, dict):
            return ["assignment:not-object"]
        role = assignment.get("role")
        if not isinstance(role, str):
            return ["assignment:role-not-string"]
        by_role.setdefault(role, []).append(cast(JsonObject, assignment))

    for role in ("extractor", "judge"):
        matches = by_role.get(role, [])
        if len(matches) != 1:
            return [f"assignment:{role}-count-{len(matches)}"]
        provider = matches[0].get("provider")
        if not isinstance(provider, str) or not provider.strip():
            return [f"assignment:{role}-provider-invalid"]

    extractor_provider = cast(str, by_role["extractor"][0]["provider"])
    judge_provider = cast(str, by_role["judge"][0]["provider"])
    if extractor_provider == judge_provider:
        return ["assignment:extractor-judge-provider-collision"]
    return []


requires_schema = pytest.mark.skipif(
    not SCHEMA_PATH.is_file(), reason="CTR_029 schema is intentionally absent during RED"
)


def test_CTR_029_runtime_annotation_lookup_is_total_and_unique() -> None:
    expected = RUNTIME_CONSTRAINTS["no-silent-fallback"]
    valid: object = {"x-nodetrust-runtime-constraints": [expected, {"id": "unrelated"}]}
    assert _constraint(valid, "no-silent-fallback") == expected
    assert _constraint(None, "no-silent-fallback") is None
    assert _constraint({}, "no-silent-fallback") is None
    assert _constraint({"x-nodetrust-runtime-constraints": "wrong"}, "x") is None
    assert _constraint({"x-nodetrust-runtime-constraints": [None, [], 3]}, "x") is None
    assert (
        _constraint(
            {"x-nodetrust-runtime-constraints": [expected, expected]},
            "no-silent-fallback",
        )
        is None
    )


def test_CTR_029_provider_independence_oracle_fails_closed_on_hostile_shapes() -> None:
    valid = [
        _assignment(role="extractor", provider="openai"),
        _assignment(role="judge", provider="google"),
    ]
    assert _provider_independence_errors(valid) == []
    assert _provider_independence_errors(None) == ["assignments:not-array"]
    assert _provider_independence_errors([None]) == ["assignment:not-object"]
    assert _provider_independence_errors([{}]) == ["assignment:role-not-string"]
    assert _provider_independence_errors([_assignment(role="judge")]) == [
        "assignment:extractor-count-0"
    ]
    assert _provider_independence_errors([valid[0], valid[0], valid[1]]) == [
        "assignment:extractor-count-2"
    ]
    blank_extractor = copy.deepcopy(valid)
    blank_extractor[0]["provider"] = " "
    assert _provider_independence_errors(blank_extractor) == [
        "assignment:extractor-provider-invalid"
    ]
    collision = copy.deepcopy(valid)
    collision[1]["provider"] = "openai"
    assert _provider_independence_errors(collision) == [
        "assignment:extractor-judge-provider-collision"
    ]


def test_CTR_029_registered_schema_exists() -> None:
    assert SCHEMA_PATH.is_file(), "CTR_029 requires contracts/schema/model_assignment.schema.json"


@requires_schema
def test_CTR_029_is_a_closed_draft_2020_12_contract() -> None:
    schema = _load_schema()
    validator_class, _ = _jsonschema_types()
    assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
    assert schema.get("$id") == SCHEMA_ID
    assert schema.get("title") == "ModelAssignment"
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False
    validator_class.check_schema(schema)


@requires_schema
def test_CTR_029_declares_exact_model_port_runtime_constraints() -> None:
    schema = _load_schema()
    for constraint_id, expected in RUNTIME_CONSTRAINTS.items():
        assert _constraint(schema, constraint_id) == expected


@requires_schema
@pytest.mark.parametrize("role", M1_MODEL_ROLES)
def test_CTR_029_accepts_each_explicit_m1_role(role: str) -> None:
    _assert_schema_valid(_assignment(role=role))


@requires_schema
@pytest.mark.parametrize(
    "instance",
    [None, True, 1, "assignment", [], [None], {}],
    ids=["null", "boolean", "number", "string", "empty-array", "array", "empty-object"],
)
def test_CTR_029_rejects_non_object_and_empty_assignments(instance: object) -> None:
    _assert_schema_invalid(instance)


@requires_schema
@pytest.mark.parametrize(
    "path",
    [
        ("role",),
        ("provider",),
        ("model",),
        ("version",),
        ("prompt",),
        ("prompt", "path"),
        ("prompt", "version"),
        ("prompt", "sha256"),
        ("schema",),
        ("schema", "id"),
        ("schema", "version"),
        ("schema", "sha256"),
        ("parameters",),
        ("parameters", "temperature"),
        ("parameters", "top_p"),
        ("parameters", "max_output_tokens"),
        ("parameters", "seed"),
        ("fallback_policy",),
    ],
    ids=lambda path: ".".join(path),
)
def test_CTR_029_requires_complete_assignment_identity(path: tuple[str, ...]) -> None:
    _assert_schema_invalid(_changed(_assignment(), path, _DELETE))


@requires_schema
@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("role",), "committer"),
        (("role",), "orchestrator"),
        (("role",), "Extractor"),
        (("provider",), ""),
        (("provider",), "   "),
        (("provider",), "x" * 257),
        (("model",), ""),
        (("model",), "   "),
        (("model",), "x" * 257),
        (("version",), ""),
        (("version",), "   "),
        (("version",), "latest"),
        (("version",), "default"),
        (("version",), "auto"),
        (("version",), "current"),
        (("version",), "x" * 257),
        (("prompt", "path"), ""),
        (("prompt", "path"), "   "),
        (("prompt", "path"), "x" * 1025),
        (("prompt", "version"), ""),
        (("prompt", "version"), "   "),
        (("prompt", "sha256"), "A" * 64),
        (("prompt", "sha256"), "a" * 63),
        (("schema", "id"), ""),
        (("schema", "id"), "   "),
        (("schema", "version"), ""),
        (("schema", "version"), "   "),
        (("schema", "sha256"), "B" * 64),
        (("schema", "sha256"), "b" * 65),
        (("parameters", "temperature"), -0.1),
        (("parameters", "temperature"), 2.1),
        (("parameters", "temperature"), True),
        (("parameters", "top_p"), -0.1),
        (("parameters", "top_p"), 1.1),
        (("parameters", "top_p"), False),
        (("parameters", "max_output_tokens"), 0),
        (("parameters", "max_output_tokens"), True),
        (("parameters", "max_output_tokens"), 9_223_372_036_854_775_808),
        (("parameters", "seed"), -1),
        (("parameters", "seed"), False),
        (("parameters", "seed"), 9_223_372_036_854_775_808),
        (("fallback_policy",), "nearest-model"),
        (("fallback_policy",), "retry-other-provider"),
        (("fallback_policy",), True),
    ],
    ids=lambda item: str(item),
)
def test_CTR_029_rejects_ambiguous_unbounded_or_fallback_values(
    path: tuple[str, ...], value: object
) -> None:
    _assert_schema_invalid(_changed(_assignment(), path, value))


@requires_schema
@pytest.mark.parametrize(
    "path",
    [(), ("prompt",), ("schema",), ("parameters",)],
    ids=["root", "prompt", "schema", "parameters"],
)
def test_CTR_029_closes_every_assignment_object(path: tuple[str, ...]) -> None:
    invalid = copy.deepcopy(_assignment())
    target = invalid
    for component in path:
        child = target.get(component)
        assert isinstance(child, dict)
        target = cast(JsonObject, child)
    target["unexpected"] = "must-not-pass"
    _assert_schema_invalid(invalid)


@requires_schema
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("fallback_provider", "google"),
        ("fallback_model", "gemini-flash"),
        ("provider_candidates", ["openai", "google"]),
        ("allow_fallback", True),
        ("model_alias", "fast"),
        ("provider_family", "openai-compatible"),
        ("api_key", "secret"),
        ("config_hash", "c" * 64),
        ("response", {}),
        ("observed_cost", 1),
    ],
)
def test_CTR_029_contains_no_fallback_secret_execution_or_accounting_state(
    field: str, value: object
) -> None:
    invalid = _assignment()
    invalid[field] = value
    _assert_schema_invalid(invalid)


@requires_schema
def test_CTR_029_parameter_edges_are_explicit_and_finite() -> None:
    for temperature in (0, 0.25, 2):
        valid = _assignment()
        parameters = cast(JsonObject, valid["parameters"])
        parameters["temperature"] = temperature
        _assert_schema_valid(valid)

    for top_p in (0, 0.5, 1):
        valid = _assignment()
        parameters = cast(JsonObject, valid["parameters"])
        parameters["top_p"] = top_p
        _assert_schema_valid(valid)

    for integer_path, value in (
        (("parameters", "max_output_tokens"), 1),
        (("parameters", "max_output_tokens"), 9_223_372_036_854_775_807),
        (("parameters", "seed"), 0),
        (("parameters", "seed"), 9_223_372_036_854_775_807),
    ):
        _assert_schema_valid(_changed(_assignment(), integer_path, value))
