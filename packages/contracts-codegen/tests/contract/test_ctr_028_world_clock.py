"""Executable contract tests for the accepted CTR-028 WorldClock boundary."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterable
from datetime import datetime
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, NoReturn, Protocol, cast

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_ROOT = REPOSITORY_ROOT / "contracts" / "schema"
SCHEMA_PATH = SCHEMA_ROOT / "world_clock.schema.json"
SCHEMA_ID = "https://nodetrust.local/schema/world_clock.schema.json"
RUNTIME_CONSTRAINTS = "x-nodetrust-runtime-constraints"
MAX_SEED = 9_223_372_036_854_775_807
MODE_TO_PROVENANCE = {
    "live": "injected",
    "replay": "recording",
    "synthetic": "scenario",
}
EXPECTED_RUNTIME_CONSTRAINTS: tuple[dict[str, object], ...] = (
    {
        "id": "no-wall-clock-fallback",
        "operation": "require_injected_world_clock",
        "mode": "/mode",
        "as_of": "/as_of",
        "seed": "/seed",
        "provenance": "/provenance",
        "on_missing": "error",
    },
    {
        "id": "mode-provenance",
        "operation": "mode_matches_provenance",
        "mode": "/mode",
        "provenance_kind": "/provenance/kind",
        "mapping": MODE_TO_PROVENANCE,
    },
)
RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")


class _ValidationFailure(Protocol):
    absolute_path: Iterable[str | int]
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationFailure]: ...


class _SchemaRegistry(Protocol):
    def with_resource(self, uri: str, resource: object) -> _SchemaRegistry: ...


jsonschema_module = import_module("jsonschema")
draft_validator_class = getattr(jsonschema_module, "Draft202012Validator")
validator_factory = cast(Callable[..., object], draft_validator_class)
check_schema = cast(Callable[[object], None], getattr(draft_validator_class, "check_schema"))
format_checker_factory = cast(Callable[[], object], getattr(jsonschema_module, "FormatChecker"))
referencing_module = import_module("referencing")
registry_factory = cast(Callable[..., _SchemaRegistry], getattr(referencing_module, "Registry"))
resource_class = getattr(referencing_module, "Resource")
resource_from_contents = cast(Callable[[object], object], getattr(resource_class, "from_contents"))


def _load_json_object(path: Path) -> dict[str, Any]:
    parsed: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise TypeError(f"{path.name} must contain a JSON object")
    return cast(dict[str, Any], parsed)


def _world_clock_schema() -> dict[str, Any]:
    assert SCHEMA_PATH.is_file(), (
        "CTR-028 requires contracts/schema/world_clock.schema.json; "
        "ambient wall-clock fallback is not an accepted substitute"
    )
    return _load_json_object(SCHEMA_PATH)


def _schema_or_skip() -> dict[str, Any]:
    if not SCHEMA_PATH.is_file():
        pytest.skip("CTR-028 schema is intentionally absent during the RED stage")
    return _load_json_object(SCHEMA_PATH)


def _reject_network_resolution(uri: str) -> NoReturn:
    raise AssertionError(f"CTR-028 attempted non-local schema resolution: {uri}")


def _offline_registry() -> _SchemaRegistry:
    registry = registry_factory(retrieve=_reject_network_resolution)
    for path in sorted(SCHEMA_ROOT.glob("*.schema.json")):
        schema = _load_json_object(path)
        schema_id = schema.get("$id")
        if isinstance(schema_id, str):
            registry = registry.with_resource(schema_id, resource_from_contents(schema))
    return registry


def _validator(schema: dict[str, Any]) -> _SchemaValidator:
    check_schema(schema)
    return cast(
        _SchemaValidator,
        validator_factory(
            schema,
            registry=_offline_registry(),
            format_checker=format_checker_factory(),
        ),
    )


def _errors(schema: dict[str, Any], instance: object) -> list[_ValidationFailure]:
    return sorted(
        _validator(schema).iter_errors(instance),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )


def _is_rfc3339(value: object) -> bool:
    if not isinstance(value, str) or RFC3339.fullmatch(value) is None:
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _runtime_errors(instance: object) -> list[str]:
    if not isinstance(instance, dict):
        return ["world-clock:not-an-object"]

    errors: list[str] = []
    mode = instance.get("mode")
    if mode not in MODE_TO_PROVENANCE:
        errors.append("mode:unsupported-or-missing")

    if not _is_rfc3339(instance.get("as_of")):
        errors.append("as-of:missing-or-not-rfc3339")

    seed = instance.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= MAX_SEED:
        errors.append("seed:missing-or-out-of-range")

    provenance = instance.get("provenance")
    if not isinstance(provenance, dict):
        errors.append("provenance:not-an-object")
        return errors

    expected_kind = MODE_TO_PROVENANCE.get(mode) if isinstance(mode, str) else None
    if expected_kind is None or provenance.get("kind") != expected_kind:
        errors.append("provenance:mode-mismatch")
    for field in ("reference", "version"):
        value = provenance.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"provenance:{field}-missing-or-blank")
    return errors


def _valid_clock(mode: str = "replay") -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "mode": mode,
        "as_of": "2026-09-08T12:00:00Z",
        "seed": 7,
        "provenance": {
            "kind": MODE_TO_PROVENANCE[mode],
            "reference": f"{mode}:m1-day-001",
            "version": "1.0.0",
        },
    }


def _assert_valid(schema: dict[str, Any], instance: object) -> None:
    schema_errors = _errors(schema, instance)
    assert not schema_errors, "\n".join(error.message for error in schema_errors)
    assert _runtime_errors(instance) == []


def _assert_invalid(schema: dict[str, Any], instance: object) -> None:
    if _errors(schema, instance):
        return
    assert _runtime_errors(instance), "CTR-028 accepted an invalid WorldClock"


@pytest.mark.parametrize(
    ("value", "expected"),
    (
        ("2026-09-08T12:00:00Z", True),
        ("2026-09-08T14:00:00+02:00", True),
        ("2026-09-08T12:00:00.123456Z", True),
        ("2026-09-08T12:00:00", False),
        ("2026-09-08", False),
        ("now", False),
        ("", False),
        (None, False),
        (42, False),
    ),
)
def test_ctr_028_rfc3339_helper_is_total(value: object, expected: bool) -> None:
    assert _is_rfc3339(value) is expected


def test_ctr_028_runtime_helper_handles_valid_empty_wrong_and_extra_inputs() -> None:
    assert _runtime_errors(None) == ["world-clock:not-an-object"]
    assert set(_runtime_errors({})) == {
        "mode:unsupported-or-missing",
        "as-of:missing-or-not-rfc3339",
        "seed:missing-or-out-of-range",
        "provenance:not-an-object",
    }
    assert "provenance:not-an-object" in _runtime_errors({"provenance": []})
    for mode in MODE_TO_PROVENANCE:
        valid = _valid_clock(mode)
        valid["unrelated"] = True
        assert _runtime_errors(valid) == []

    malformed = _valid_clock()
    malformed["seed"] = True
    provenance = malformed["provenance"]
    assert isinstance(provenance, dict)
    provenance["kind"] = "scenario"
    assert set(_runtime_errors(malformed)) == {
        "seed:missing-or-out-of-range",
        "provenance:mode-mismatch",
    }


def test_ctr_028_registered_schema_exists() -> None:
    schema = _world_clock_schema()
    assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
    assert schema.get("$id") == SCHEMA_ID
    assert schema.get("title") == "WorldClock"
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False
    check_schema(schema)


@pytest.mark.parametrize("mode", tuple(MODE_TO_PROVENANCE))
def test_ctr_028_accepts_live_replay_and_synthetic_modes(mode: str) -> None:
    _assert_valid(_schema_or_skip(), _valid_clock(mode))


@pytest.mark.parametrize(
    "field",
    ("schema_version", "mode", "as_of", "seed", "provenance"),
)
def test_ctr_028_requires_every_clock_axis(field: str) -> None:
    schema = _schema_or_skip()
    clock = _valid_clock()
    del clock[field]
    _assert_invalid(schema, clock)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    (
        ("schema_version", "latest"),
        ("mode", "wall_clock"),
        ("mode", "best_effort"),
        ("as_of", "2026-09-08T12:00:00"),
        ("as_of", "now"),
        ("as_of", None),
        ("seed", None),
        ("seed", True),
        ("seed", -1),
        ("seed", MAX_SEED + 1),
        ("seed", 1.5),
    ),
)
def test_ctr_028_rejects_fallback_modes_malformed_time_and_implicit_seed(
    field: str,
    bad_value: object,
) -> None:
    schema = _schema_or_skip()
    clock = _valid_clock()
    clock[field] = bad_value
    _assert_invalid(schema, clock)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    (
        ("kind", "ambient"),
        ("kind", "scenario"),
        ("reference", ""),
        ("reference", "   "),
        ("version", ""),
        ("version", "   "),
    ),
)
def test_ctr_028_rejects_mismatched_or_blank_provenance(
    field: str,
    bad_value: str,
) -> None:
    schema = _schema_or_skip()
    clock = _valid_clock("replay")
    provenance = clock["provenance"]
    assert isinstance(provenance, dict)
    provenance[field] = bad_value
    _assert_invalid(schema, clock)


@pytest.mark.parametrize("mode", tuple(MODE_TO_PROVENANCE))
def test_ctr_028_each_mode_requires_its_exact_provenance(mode: str) -> None:
    schema = _schema_or_skip()
    clock = _valid_clock(mode)
    provenance = clock["provenance"]
    assert isinstance(provenance, dict)
    wrong_kinds = set(MODE_TO_PROVENANCE.values()) - {MODE_TO_PROVENANCE[mode]}
    for wrong_kind in wrong_kinds:
        candidate = copy.deepcopy(clock)
        candidate_provenance = candidate["provenance"]
        assert isinstance(candidate_provenance, dict)
        candidate_provenance["kind"] = wrong_kind
        _assert_invalid(schema, candidate)


@pytest.mark.parametrize(
    ("container", "field"),
    (("root", "now"), ("provenance", "ambient_fallback")),
)
def test_ctr_028_closes_root_and_provenance_objects(container: str, field: str) -> None:
    schema = _schema_or_skip()
    clock = _valid_clock()
    target = clock if container == "root" else clock[container]
    assert isinstance(target, dict)
    target[field] = "system"
    _assert_invalid(schema, clock)


def test_ctr_028_declares_fail_closed_runtime_constraints() -> None:
    schema = _schema_or_skip()
    constraints = schema.get(RUNTIME_CONSTRAINTS)
    assert isinstance(constraints, list)
    assert constraints == list(EXPECTED_RUNTIME_CONSTRAINTS)


def test_ctr_028_declares_finite_provenance_bounds() -> None:
    schema = _schema_or_skip()
    properties = schema.get("properties")
    assert isinstance(properties, dict)
    provenance = properties.get("provenance")
    assert isinstance(provenance, dict)
    provenance_properties = provenance.get("properties")
    assert isinstance(provenance_properties, dict)
    for field in ("reference", "version"):
        field_schema = provenance_properties.get(field)
        assert isinstance(field_schema, dict)
        maximum = field_schema.get("maxLength")
        assert isinstance(maximum, int) and maximum > 0

        clock = _valid_clock()
        clock_provenance = clock["provenance"]
        assert isinstance(clock_provenance, dict)
        clock_provenance[field] = "x" * (maximum + 1)
        _assert_invalid(schema, clock)
