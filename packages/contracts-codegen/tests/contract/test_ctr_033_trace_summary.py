"""Executable boundary contract for CTR-033 TraceSummary records.

Primary-Spec: CTR-033

TraceSummary is safe operational memory for exactly one role. It carries identifiers,
typed outcomes, and bounded aggregates—not prompt, completion, source, or sealed content.
Authorization and semantic redaction remain explicit TraceQuery runtime obligations.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Sequence
from copy import deepcopy
from datetime import datetime, timedelta, timezone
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
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "trace_summary.schema.json"
CONTRACT_REGISTRY_PATH = REPOSITORY_ROOT / "contracts" / "README.md"

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
SCHEMA_ID = "https://nodetrust.local/schema/trace_summary.schema.json"

RUNTIME_CONSTRAINTS = "x-nodetrust-runtime-constraints"
STABLE_ORDERING_ANNOTATION = "x-nodetrust-stable-ordering"

M1_ROLES = (
    "adjudicator",
    "extractor",
    "judge",
    "planner",
    "researcher",
    "resolver",
)

TIERS = ("T0", "T1", "T2", "T3")
QUADRANTS = ("①", "②", "③", "④")
OUTCOMES = ("success", "partial", "failed")
ERROR_CATEGORIES = (
    "artifact_integrity_failed",
    "budget_exhausted",
    "capability_denied",
    "checkpoint_failed",
    "commit_failed",
    "configuration_invalid",
    "model_failed",
    "policy_rejected",
    "projection_failed",
    "recording_miss",
    "source_refused",
)
ERROR_STAGES = (
    "adjudication",
    "checkpoint",
    "commit",
    "extraction",
    "planning",
    "projection",
    "recovery",
    "replay",
    "research",
    "resolution",
    "source",
)

TRACE_ID = "1" * 32
ROOT_SPAN_ID = "2" * 16
CHILD_SPAN_ID = "3" * 16
RUN_ID = "11111111-1111-4111-8111-111111111111"
ENTITY_ID = "22222222-2222-4222-8222-222222222222"
SOURCE_ID = "33333333-3333-4333-8333-333333333333"
EVIDENCE_ID = "44444444-4444-4444-8444-444444444444"
ARTIFACT_ID = "55555555-5555-4555-8555-555555555555"
CONFIG_HASH = "a" * 64

REFERENCE_FIELDS = ("source_ids", "evidence_ids", "artifact_ids")

STABLE_ORDERING: tuple[JsonObject, ...] = (
    {"path": "/spans", "keys": ["sequence"]},
    {
        "path": "/usage",
        "keys": ["provider", "model", "model_version"],
    },
    {
        "path": "/measurements",
        "keys": ["measurement_name", "measurement_version"],
    },
    {"path": "/references/source_ids", "keys": ["$value"]},
    {"path": "/references/evidence_ids", "keys": ["$value"]},
    {"path": "/references/artifact_ids", "keys": ["$value"]},
)

ROLE_QUERY_CONSTRAINT: JsonObject = {
    "id": "trace-query-caller-role",
    "operation": "require_equal",
    "left": "$query.role",
    "right": "/role",
    "on_mismatch": "deny",
    "enforced_at": "TraceQuery.authorization",
}

REDACTION_CONSTRAINT: JsonObject = {
    "id": "trace-summary-semantic-redaction",
    "operation": "allowlisted_summary_projection",
    "forbidden_data_classes": [
        "arbitrary_attributes",
        "credentials",
        "headers",
        "prompt_content",
        "completion_content",
        "raw_source_content",
        "sealed_labels",
        "secrets",
    ],
    "on_detection": "reject",
    "enforced_at": "TraceQuery.runtime_before_return",
}

SPAN_LINKAGE_CONSTRAINT: JsonObject = {
    "id": "span-summary-linkage",
    "operation": "all_children_equal_parent",
    "collection": "/spans",
    "fields": ["trace_id", "run_id", "config_hash", "sim_date", "role", "agent", "entity_id"],
    "parent_paths": [
        "/trace_id",
        "/run_id",
        "/config_hash",
        "/sim_date",
        "/role",
        "/agent",
        "/entity_id",
    ],
    "root_reference": "/root_span_id",
    "child_id": "span_id",
    "parent_reference": "parent_span_id",
    "topology": "one_rooted_acyclic_tree",
}

DURATION_CONSTRAINT: JsonObject = {
    "id": "trace-duration",
    "operation": "duration_milliseconds",
    "start": "/started_at",
    "end": "/ended_at",
    "duration": "/duration_ms",
    "children": "/spans",
    "children_within_summary_interval": True,
}

USAGE_AGGREGATION_CONSTRAINT: JsonObject = {
    "id": "model-usage-rollup",
    "operation": "exact_grouped_sum",
    "children": "/spans",
    "result": "/usage",
    "group_by": ["provider", "model", "model_version"],
    "count_as": "calls",
    "sum": ["tokens_in", "tokens_out", "cost_usd", "latency_ms"],
}

TRACE_NOT_FACT_CONSTRAINT: JsonObject = {
    "id": "trace-is-operational-memory",
    "operation": "forbid_fact_promotion",
    "accepted_fact_path": "normal_evidence_and_adjudication_path_only",
    "enforced_at": "observability.runtime",
}

EXPECTED_RUNTIME_CONSTRAINTS = (
    ROLE_QUERY_CONSTRAINT,
    REDACTION_CONSTRAINT,
    SPAN_LINKAGE_CONSTRAINT,
    DURATION_CONSTRAINT,
    USAGE_AGGREGATION_CONSTRAINT,
    TRACE_NOT_FACT_CONSTRAINT,
)

FORBIDDEN_FIELD_NAMES = frozenset(
    {
        "api_key",
        "attributes",
        "authorization",
        "completion",
        "completion_text",
        "content",
        "credential",
        "credentials",
        "detail",
        "error_message",
        "gold_label",
        "headers",
        "metadata",
        "password",
        "prompt",
        "prompt_text",
        "provider_request_id",
        "raw_source_text",
        "request_headers",
        "response",
        "sealed_label",
        "secret",
        "source_text",
        "stack_trace",
    }
)

SECRET_PATTERNS = (
    re.compile(r"\bBearer\s+\S+", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
)


class _ValidationFailure(Protocol):
    absolute_path: Iterable[str | int]
    validator: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationFailure]: ...


def _load_schema() -> JsonObject:
    if not SCHEMA_PATH.is_file():
        pytest.skip(
            "CTR-033 behavioral cases await contracts/schema/trace_summary.schema.json; "
            "the explicit schema-presence test records the red boundary"
        )
    try:
        parsed: object = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        pytest.fail(f"CTR-033 schema must be readable JSON: {error}", pytrace=False)
    if not isinstance(parsed, dict):
        pytest.fail("CTR-033 schema root must be a JSON object", pytrace=False)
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


def _is_finite_number(value: object) -> bool:
    return not isinstance(value, (int, float)) or isinstance(value, bool) or math.isfinite(value)


def _validator() -> _SchemaValidator:
    schema = _load_schema()
    check_schema, validator_factory, format_checker_factory = _jsonschema_api()
    check_schema(schema)
    format_checker = format_checker_factory()
    checks = cast(
        Callable[[str], Callable[[Callable[[object], bool]], object]],
        getattr(format_checker, "checks"),
    )
    checks("finite-number")(_is_finite_number)
    return cast(
        _SchemaValidator,
        validator_factory(schema, format_checker=format_checker),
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


def _redaction_errors(value: object, path: tuple[str, ...] = ()) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    if isinstance(value, dict):
        for raw_key, child in value.items():
            key = str(raw_key)
            child_path = (*path, key)
            if key.casefold() in FORBIDDEN_FIELD_NAMES:
                errors.add((child_path, RUNTIME_CONSTRAINTS, "forbidden trace data field"))
            errors.update(_redaction_errors(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            errors.update(_redaction_errors(child, (*path, str(index))))
    elif isinstance(value, str) and any(pattern.search(value) for pattern in SECRET_PATTERNS):
        errors.add((path, RUNTIME_CONSTRAINTS, "secret-like value in TraceSummary"))
    return errors


def _role_query_errors(summary: JsonObject, caller_role: object) -> set[ErrorFingerprint]:
    role = summary.get("role")
    if caller_role not in M1_ROLES:
        return {((), RUNTIME_CONSTRAINTS, "caller role is not an accepted M1 role")}
    if role != caller_role:
        return {
            (
                ("role",),
                RUNTIME_CONSTRAINTS,
                "TraceQuery caller may read only its own role stream",
            )
        }
    return set()


def _duration_error(
    start_value: object,
    end_value: object,
    duration_value: object,
    path: tuple[str, ...],
) -> ErrorFingerprint | None:
    start = _parse_rfc3339(start_value)
    end = _parse_rfc3339(end_value)
    if (
        start is None
        or end is None
        or not isinstance(duration_value, int)
        or isinstance(duration_value, bool)
        or duration_value < 0
    ):
        return (path, RUNTIME_CONSTRAINTS, "timestamps and duration must be well typed")
    delta = end - start
    duration_microseconds = (
        delta.days * 86_400_000_000 + delta.seconds * 1_000_000 + delta.microseconds
    )
    if duration_microseconds < 0 or duration_microseconds % 1_000 != 0:
        return (path, RUNTIME_CONSTRAINTS, "duration must be an exact whole millisecond")
    expected_duration = duration_microseconds // 1_000
    if duration_value != expected_duration:
        return (path, RUNTIME_CONSTRAINTS, "duration must equal end minus start")
    return None


def _linkage_errors(summary: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    summary_duration_error = _duration_error(
        summary.get("started_at"),
        summary.get("ended_at"),
        summary.get("duration_ms"),
        ("duration_ms",),
    )
    if summary_duration_error is not None:
        errors.add(summary_duration_error)

    raw_spans = summary.get("spans")
    if not isinstance(raw_spans, list):
        errors.add((("spans",), RUNTIME_CONSTRAINTS, "spans must be an array"))
        return errors

    root_span_id = summary.get("root_span_id")
    summary_fields = {
        "trace_id": summary.get("trace_id"),
        "run_id": summary.get("run_id"),
        "config_hash": summary.get("config_hash"),
        "sim_date": summary.get("sim_date"),
        "role": summary.get("role"),
        "agent": summary.get("agent"),
        "entity_id": summary.get("entity_id"),
    }
    span_ids: list[str] = []
    parents: list[object] = []
    parent_by_span_id: dict[str, object] = {}
    root_parent: object = _MISSING
    summary_start = _parse_rfc3339(summary.get("started_at"))
    summary_end = _parse_rfc3339(summary.get("ended_at"))
    for index, raw_span in enumerate(raw_spans):
        path = ("spans", str(index))
        if not isinstance(raw_span, dict):
            errors.add((path, RUNTIME_CONSTRAINTS, "span must be an object"))
            continue
        span_id = raw_span.get("span_id")
        if not isinstance(span_id, str):
            errors.add((path, RUNTIME_CONSTRAINTS, "span_id must be explicit"))
        else:
            span_ids.append(span_id)
            parent_by_span_id[span_id] = raw_span.get("parent_span_id", _MISSING)
            if span_id == root_span_id:
                root_parent = raw_span.get("parent_span_id", _MISSING)
        parents.append(raw_span.get("parent_span_id"))
        for field, expected in summary_fields.items():
            if raw_span.get(field) != expected:
                errors.add(((*path, field), RUNTIME_CONSTRAINTS, "span linkage mismatch"))
        duration_error = _duration_error(
            raw_span.get("started_at"),
            raw_span.get("ended_at"),
            raw_span.get("duration_ms"),
            (*path, "duration_ms"),
        )
        if duration_error is not None:
            errors.add(duration_error)
        span_start = _parse_rfc3339(raw_span.get("started_at"))
        span_end = _parse_rfc3339(raw_span.get("ended_at"))
        if (
            summary_start is not None
            and summary_end is not None
            and span_start is not None
            and span_end is not None
            and (span_start < summary_start or span_end > summary_end)
        ):
            errors.add((path, RUNTIME_CONSTRAINTS, "span must be within summary interval"))
    if len(span_ids) != len(set(span_ids)):
        errors.add((("spans",), RUNTIME_CONSTRAINTS, "span_id must be unique"))
    if not isinstance(root_span_id, str) or root_span_id not in span_ids or root_parent is not None:
        errors.add((("root_span_id",), RUNTIME_CONSTRAINTS, "root span must exist with no parent"))
    known_span_ids = set(span_ids)
    if any(
        parent is not None and (not isinstance(parent, str) or parent not in known_span_ids)
        for parent in parents
    ):
        errors.add((("spans",), RUNTIME_CONSTRAINTS, "parent span must belong to this trace"))
    if isinstance(root_span_id, str):
        for span_id in parent_by_span_id:
            cursor = span_id
            visited: set[str] = set()
            while cursor != root_span_id:
                if cursor in visited:
                    errors.add((("spans",), RUNTIME_CONSTRAINTS, "span topology must be acyclic"))
                    break
                visited.add(cursor)
                parent = parent_by_span_id.get(cursor, _MISSING)
                if not isinstance(parent, str) or parent not in parent_by_span_id:
                    break
                cursor = parent
    return errors


def _ordering_errors(summary: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    for rule in STABLE_ORDERING:
        pointer = cast(str, rule["path"])
        keys = cast(list[str], rule["keys"])
        path = tuple(pointer[1:].split("/"))
        raw_values = _pointer_value(summary, pointer)
        if not isinstance(raw_values, list):
            errors.add((path, STABLE_ORDERING_ANNOTATION, "ordered value must be an array"))
            continue
        ordering_keys: list[tuple[str | int, ...]] = []
        malformed = False
        for raw_value in raw_values:
            row: list[str | int] = []
            for key in keys:
                candidate = (
                    raw_value
                    if key == "$value"
                    else (raw_value.get(key) if isinstance(raw_value, dict) else _MISSING)
                )
                if not isinstance(candidate, (str, int)) or isinstance(candidate, bool):
                    malformed = True
                    break
                row.append(candidate)
            if malformed:
                break
            ordering_keys.append(tuple(row))
        if malformed:
            errors.add((path, STABLE_ORDERING_ANNOTATION, "ordering keys have the wrong type"))
            continue
        if len(ordering_keys) != len(set(ordering_keys)):
            errors.add((path, STABLE_ORDERING_ANNOTATION, "duplicate ordering key"))
        try:
            ordered = sorted(ordering_keys)
        except TypeError:
            errors.add((path, STABLE_ORDERING_ANNOTATION, "ordering keys are incomparable"))
        else:
            if ordering_keys != ordered:
                errors.add((path, STABLE_ORDERING_ANNOTATION, "values are not stably ordered"))
    return errors


def _measurement_errors(summary: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    raw_measurements = summary.get("measurements")
    if not isinstance(raw_measurements, list):
        return {(("measurements",), RUNTIME_CONSTRAINTS, "measurements must be an array")}
    identities: list[tuple[str, str]] = []
    for index, raw_measurement in enumerate(raw_measurements):
        path = ("measurements", str(index))
        if not isinstance(raw_measurement, dict):
            errors.add((path, RUNTIME_CONSTRAINTS, "measurement must be an object"))
            continue
        name = raw_measurement.get("measurement_name")
        version = raw_measurement.get("measurement_version")
        if isinstance(name, str) and isinstance(version, str):
            identities.append((name, version))
        else:
            errors.add((path, RUNTIME_CONSTRAINTS, "measurement identity must be explicit"))
        value = raw_measurement.get("value")
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
        ):
            errors.add(((*path, "value"), RUNTIME_CONSTRAINTS, "measurement must be finite"))
        if (
            raw_measurement.get("tier") not in TIERS
            or raw_measurement.get("quadrant") not in QUADRANTS
        ):
            errors.add((path, RUNTIME_CONSTRAINTS, "measurement tags are invalid"))
    if len(identities) != len(set(identities)):
        errors.add((("measurements",), RUNTIME_CONSTRAINTS, "measurement identity must be unique"))
    return errors


def _usage_errors(summary: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    raw_usage = summary.get("usage")
    if not isinstance(raw_usage, list):
        return {(("usage",), RUNTIME_CONSTRAINTS, "usage must be an array")}
    identities: list[tuple[str, str, str]] = []
    actual_by_identity: dict[tuple[str, str, str], tuple[int, int, int, float, int]] = {}
    for index, raw_item in enumerate(raw_usage):
        path = ("usage", str(index))
        if not isinstance(raw_item, dict):
            errors.add((path, RUNTIME_CONSTRAINTS, "usage aggregate must be an object"))
            continue
        identity = tuple(raw_item.get(field) for field in ("provider", "model", "model_version"))
        if not all(isinstance(value, str) and value.strip() for value in identity):
            errors.add((path, RUNTIME_CONSTRAINTS, "provider/model identity must be explicit"))
        else:
            typed_identity = cast(tuple[str, str, str], identity)
            identities.append(typed_identity)
        for field in ("calls", "tokens_in", "tokens_out", "latency_ms"):
            value = raw_item.get(field)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                errors.add(((*path, field), RUNTIME_CONSTRAINTS, "usage count must be nonnegative"))
        cost = raw_item.get("cost_usd")
        if (
            not isinstance(cost, (int, float))
            or isinstance(cost, bool)
            or not math.isfinite(cost)
            or cost < 0
        ):
            errors.add(((*path, "cost_usd"), RUNTIME_CONSTRAINTS, "cost must be finite"))
        if (
            all(isinstance(value, str) and value.strip() for value in identity)
            and all(
                isinstance(raw_item.get(field), int)
                and not isinstance(raw_item.get(field), bool)
                and cast(int, raw_item[field]) >= 0
                for field in ("calls", "tokens_in", "tokens_out", "latency_ms")
            )
            and isinstance(cost, (int, float))
            and not isinstance(cost, bool)
            and math.isfinite(cost)
            and cost >= 0
        ):
            actual_by_identity[cast(tuple[str, str, str], identity)] = (
                cast(int, raw_item["calls"]),
                cast(int, raw_item["tokens_in"]),
                cast(int, raw_item["tokens_out"]),
                float(cost),
                cast(int, raw_item["latency_ms"]),
            )
    if len(identities) != len(set(identities)):
        errors.add((("usage",), RUNTIME_CONSTRAINTS, "usage attribution must be unique"))

    raw_spans = summary.get("spans")
    if not isinstance(raw_spans, list):
        errors.add((("usage",), RUNTIME_CONSTRAINTS, "usage rollup requires span records"))
        return errors
    expected_by_identity: dict[tuple[str, str, str], tuple[int, int, int, float, int]] = {}
    for index, raw_span in enumerate(raw_spans):
        path = ("spans", str(index))
        if not isinstance(raw_span, dict):
            continue
        raw_identity = tuple(
            raw_span.get(field) for field in ("provider", "model", "model_version")
        )
        if all(value is None for value in raw_identity):
            unattributed_usage = tuple(
                raw_span.get(field) for field in ("tokens_in", "tokens_out", "cost_usd")
            )
            if any(value != 0 for value in unattributed_usage):
                errors.add(
                    (path, RUNTIME_CONSTRAINTS, "model usage cannot lack provider attribution")
                )
            continue
        if not all(isinstance(value, str) and value.strip() for value in raw_identity):
            errors.add((path, RUNTIME_CONSTRAINTS, "span model attribution must be all-or-none"))
            continue
        counts = tuple(raw_span.get(field) for field in ("tokens_in", "tokens_out", "latency_ms"))
        span_cost = raw_span.get("cost_usd")
        if (
            not all(
                isinstance(value, int) and not isinstance(value, bool) and value >= 0
                for value in counts
            )
            or not isinstance(span_cost, (int, float))
            or isinstance(span_cost, bool)
            or not math.isfinite(span_cost)
            or span_cost < 0
        ):
            errors.add((path, RUNTIME_CONSTRAINTS, "attributed span usage must be finite"))
            continue
        typed_identity = cast(tuple[str, str, str], raw_identity)
        previous = expected_by_identity.get(typed_identity, (0, 0, 0, 0.0, 0))
        expected_by_identity[typed_identity] = (
            previous[0] + 1,
            previous[1] + cast(int, counts[0]),
            previous[2] + cast(int, counts[1]),
            previous[3] + float(span_cost),
            previous[4] + cast(int, counts[2]),
        )
    if set(actual_by_identity) != set(expected_by_identity):
        errors.add((("usage",), RUNTIME_CONSTRAINTS, "usage groups must match attributed spans"))
    else:
        for identity, expected in expected_by_identity.items():
            actual = actual_by_identity[identity]
            exact_counts_match = actual[:3] == expected[:3] and actual[4] == expected[4]
            if not exact_counts_match or not math.isclose(
                actual[3], expected[3], rel_tol=0.0, abs_tol=1e-12
            ):
                errors.add((("usage",), RUNTIME_CONSTRAINTS, "usage must equal its span rollup"))
    return errors


def _reference_errors(summary: JsonObject) -> set[ErrorFingerprint]:
    raw_references = summary.get("references")
    if not isinstance(raw_references, dict):
        return {(("references",), RUNTIME_CONSTRAINTS, "references must be an object")}
    errors: set[ErrorFingerprint] = set()
    for field in REFERENCE_FIELDS:
        values = raw_references.get(field)
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            errors.add((("references", field), RUNTIME_CONSTRAINTS, "references must be strings"))
            continue
        if len(values) != len(set(values)):
            errors.add((("references", field), RUNTIME_CONSTRAINTS, "reference must be unique"))
    return errors


def _outcome_errors(summary: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()

    def inspect(record: JsonObject, path: tuple[str, ...]) -> None:
        outcome = record.get("outcome")
        error = record.get("error")
        if outcome == "success" and error is not None:
            errors.add(((*path, "error"), RUNTIME_CONSTRAINTS, "success cannot carry an error"))
        if outcome in {"partial", "failed"} and not isinstance(error, dict):
            errors.add(
                ((*path, "error"), RUNTIME_CONSTRAINTS, "non-success outcome needs a typed error")
            )

    inspect(summary, ())
    raw_spans = summary.get("spans")
    if isinstance(raw_spans, list):
        for index, raw_span in enumerate(raw_spans):
            if isinstance(raw_span, dict):
                inspect(cast(JsonObject, raw_span), ("spans", str(index)))
    return errors


def _runtime_errors(summary: JsonObject) -> set[ErrorFingerprint]:
    """Evaluate runtime annotations without trusting schema-valid input."""
    return (
        _redaction_errors(summary)
        | _linkage_errors(summary)
        | _ordering_errors(summary)
        | _measurement_errors(summary)
        | _usage_errors(summary)
        | _reference_errors(summary)
        | _outcome_errors(summary)
    )


def _contract_errors(summary: JsonObject) -> set[ErrorFingerprint]:
    return _schema_errors(summary) | _runtime_errors(summary)


def _format_errors(errors: set[ErrorFingerprint]) -> str:
    return "\n".join(repr(error) for error in sorted(errors))


def _assert_accepted(summary: JsonObject) -> None:
    errors = _contract_errors(summary)
    assert not errors, "CTR-033 unexpectedly rejected a TraceSummary:\n" + _format_errors(errors)


def _assert_new_schema_error(
    valid: JsonObject,
    invalid: JsonObject,
    expected_path: Sequence[PathPart] | None = None,
) -> None:
    baseline = _schema_errors(valid)
    assert not baseline, "valid CTR-033 fixture has schema errors:\n" + _format_errors(baseline)
    new_errors = _schema_errors(invalid) - baseline
    assert new_errors, "invalid TraceSummary introduced no JSON Schema error"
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
    assert not baseline, "valid CTR-033 fixture has contract errors:\n" + _format_errors(baseline)
    new_errors = _contract_errors(invalid) - baseline
    assert new_errors, "invalid TraceSummary introduced no contract error"
    if expected_path is not None:
        normalized = tuple(str(part) for part in expected_path)
        assert any(path[: len(normalized)] == normalized for path, _, _ in new_errors), (
            f"expected an error at {normalized!r}; got:\n{_format_errors(new_errors)}"
        )


def _error() -> JsonObject:
    return {
        "category": "source_refused",
        "code": "SOURCE_TIMEOUT",
        "retryable": True,
        "stage": "source",
    }


def _summary(role: str = "researcher", outcome: str = "success") -> JsonObject:
    agent = "producer" if role in {"planner", "researcher", "extractor"} else "committer"
    error: JsonObject | None = _error() if outcome in {"partial", "failed"} else None
    return {
        "schema_version": "1.0.0",
        "trace_id": TRACE_ID,
        "root_span_id": ROOT_SPAN_ID,
        "run_id": RUN_ID,
        "config_hash": CONFIG_HASH,
        "sim_date": "2026-09-08",
        "role": role,
        "agent": agent,
        "entity_id": ENTITY_ID,
        "adapter": "bounded-source-research",
        "prompt_version": "research-v1",
        "tool_name": "source.fetch",
        "started_at": "2026-09-08T12:00:00Z",
        "ended_at": "2026-09-08T12:00:01Z",
        "duration_ms": 1000,
        "outcome": outcome,
        "error": error,
        "spans": [
            {
                "sequence": 0,
                "trace_id": TRACE_ID,
                "span_id": ROOT_SPAN_ID,
                "parent_span_id": None,
                "run_id": RUN_ID,
                "config_hash": CONFIG_HASH,
                "sim_date": "2026-09-08",
                "role": role,
                "agent": agent,
                "entity_id": ENTITY_ID,
                "operation": "research.task",
                "adapter": "bounded-source-research",
                "provider": "openai",
                "model": "gpt-5-mini",
                "model_version": "2026-08-01",
                "prompt_version": "research-v1",
                "tool_name": None,
                "tokens_in": 1200,
                "tokens_out": 300,
                "cost_usd": 0.015,
                "latency_ms": 850,
                "started_at": "2026-09-08T12:00:00Z",
                "ended_at": "2026-09-08T12:00:01Z",
                "duration_ms": 1000,
                "outcome": outcome,
                "error": deepcopy(error),
            },
            {
                "sequence": 1,
                "trace_id": TRACE_ID,
                "span_id": CHILD_SPAN_ID,
                "parent_span_id": ROOT_SPAN_ID,
                "run_id": RUN_ID,
                "config_hash": CONFIG_HASH,
                "sim_date": "2026-09-08",
                "role": role,
                "agent": agent,
                "entity_id": ENTITY_ID,
                "operation": "source.fetch",
                "adapter": "gleif",
                "provider": None,
                "model": None,
                "model_version": None,
                "prompt_version": None,
                "tool_name": "source.fetch",
                "tokens_in": 0,
                "tokens_out": 0,
                "cost_usd": 0,
                "latency_ms": 300,
                "started_at": "2026-09-08T12:00:00.100Z",
                "ended_at": "2026-09-08T12:00:00.400Z",
                "duration_ms": 300,
                "outcome": outcome,
                "error": deepcopy(error),
            },
        ],
        "usage": [
            {
                "provider": "openai",
                "model": "gpt-5-mini",
                "model_version": "2026-08-01",
                "calls": 1,
                "tokens_in": 1200,
                "tokens_out": 300,
                "cost_usd": 0.015,
                "latency_ms": 850,
            }
        ],
        "measurements": [
            {
                "measurement_name": "model_latency",
                "measurement_version": "1.0.0",
                "tier": "T0",
                "quadrant": "②",
                "value": 850,
                "unit": "ms",
                "sample_count": 2,
            }
        ],
        "references": {
            "source_ids": [SOURCE_ID],
            "evidence_ids": [EVIDENCE_ID],
            "artifact_ids": [ARTIFACT_ID],
        },
    }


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


def test_ctr_033_trace_summary_schema_exists_as_the_registered_type_source() -> None:
    assert SCHEMA_PATH.is_file(), (
        "CTR-033 requires contracts/schema/trace_summary.schema.json; backend-specific trace "
        "objects cannot substitute for the missing safe summary contract"
    )


def test_ctr_033_contract_registry_names_the_trace_summary_schema() -> None:
    registry = CONTRACT_REGISTRY_PATH.read_text(encoding="utf-8")
    matching = [line for line in registry.splitlines() if "trace_summary.schema.json" in line]
    assert len(matching) == 1
    assert "CTR-033" in matching[0]


def test_ctr_033_runtime_helpers_are_total_and_fail_closed() -> None:
    for role in M1_ROLES:
        summary = _summary(role)
        assert not _runtime_errors(summary)
        assert not _role_query_errors(summary, role)

    empty: JsonObject = {}
    wrong_spans = _summary()
    wrong_spans["spans"] = {}
    malformed_span = _summary()
    _array(malformed_span["spans"], "spans")[0] = 7
    duplicate_span = _summary()
    _object(_array(duplicate_span["spans"], "spans")[1], "span")["span_id"] = ROOT_SPAN_ID
    orphan_span = _summary()
    _object(_array(orphan_span["spans"], "spans")[1], "span")["parent_span_id"] = "f" * 16
    wrong_parent_type = _summary()
    _object(_array(wrong_parent_type["spans"], "spans")[1], "span")["parent_span_id"] = {}
    cyclic_span = _summary()
    _object(_array(cyclic_span["spans"], "spans")[1], "span")["parent_span_id"] = CHILD_SPAN_ID
    linkage_mismatch = _summary()
    _object(_array(linkage_mismatch["spans"], "spans")[1], "span")["config_hash"] = "c" * 64
    outside_interval = _summary()
    _object(_array(outside_interval["spans"], "spans")[1], "span")["ended_at"] = (
        "2026-09-08T12:00:02Z"
    )
    _object(_array(outside_interval["spans"], "spans")[1], "span")["duration_ms"] = 1900
    bad_duration = _summary()
    bad_duration["duration_ms"] = 999
    wrong_measurements = _summary()
    wrong_measurements["measurements"] = "many"
    malformed_measurement = _summary()
    _array(malformed_measurement["measurements"], "measurements")[0] = None
    duplicate_measurement = _summary()
    _array(duplicate_measurement["measurements"], "measurements").append(
        deepcopy(_array(duplicate_measurement["measurements"], "measurements")[0])
    )
    nonfinite_measurement = _summary()
    _object(_array(nonfinite_measurement["measurements"], "measurements")[0], "measurement")[
        "value"
    ] = float("nan")
    signed_measurement = _summary()
    _object(_array(signed_measurement["measurements"], "measurements")[0], "measurement")[
        "value"
    ] = -1
    wrong_usage = _summary()
    wrong_usage["usage"] = None
    malformed_usage = _summary()
    _array(malformed_usage["usage"], "usage")[0] = 3
    negative_usage = _summary()
    _object(_array(negative_usage["usage"], "usage")[0], "usage")["tokens_in"] = -1
    partial_span_attribution = _summary()
    _object(_array(partial_span_attribution["spans"], "spans")[1], "span")["provider"] = "openai"
    unattributed_tokens = _summary()
    _object(_array(unattributed_tokens["spans"], "spans")[1], "span")["tokens_in"] = 1
    drifted_rollup = _summary()
    _object(_array(drifted_rollup["usage"], "usage")[0], "usage")["calls"] = 2
    wrong_references = _summary()
    wrong_references["references"] = []
    duplicate_reference = _summary()
    source_ids = _array(
        _object(duplicate_reference["references"], "references")["source_ids"],
        "source_ids",
    )
    source_ids.append(source_ids[0])
    secret_value = _summary()
    secret_value["adapter"] = "Bearer top-secret-token"
    raw_content = _summary()
    raw_content["raw_source_text"] = "attacker-controlled page text"
    missing_error = _summary(outcome="failed")
    missing_error["error"] = None
    missing_span_error = _summary(outcome="failed")
    _object(_array(missing_span_error["spans"], "spans")[1], "span")["error"] = None

    malformed_cases: tuple[JsonObject, ...] = (
        empty,
        wrong_spans,
        malformed_span,
        duplicate_span,
        orphan_span,
        wrong_parent_type,
        cyclic_span,
        linkage_mismatch,
        outside_interval,
        bad_duration,
        wrong_measurements,
        malformed_measurement,
        duplicate_measurement,
        nonfinite_measurement,
        wrong_usage,
        malformed_usage,
        negative_usage,
        partial_span_attribution,
        unattributed_tokens,
        drifted_rollup,
        wrong_references,
        duplicate_reference,
        secret_value,
        raw_content,
        missing_error,
        missing_span_error,
    )
    for summary in malformed_cases:
        assert _runtime_errors(summary)

    assert not _runtime_errors(signed_measurement)

    assert _role_query_errors(_summary("researcher"), "planner")
    assert _role_query_errors(_summary("researcher"), "unknown")
    assert _role_query_errors({}, None)
    assert _redaction_errors([]) == set()
    assert _redaction_errors(7) == set()
    assert _parse_rfc3339(None) is None
    assert _parse_rfc3339("2026-09-08") is None
    assert _parse_rfc3339("2026-02-30T00:00:00Z") is None
    assert _parse_rfc3339("2026-09-08T00:00:00Z") is not None
    assert (
        _duration_error(
            "2026-09-08T00:00:00Z",
            "2026-09-08T00:00:00.000500Z",
            0,
            ("duration_ms",),
        )
        is not None
    )
    assert _is_finite_number("not-a-number")
    assert not _is_finite_number(float("inf"))
    assert not _is_finite_number(float("nan"))


@settings(max_examples=40, deadline=None)
@given(
    start_offset_ms=st.integers(min_value=0, max_value=86_000_000),
    duration_ms=st.integers(min_value=0, max_value=3_600_000),
)
def test_ctr_033_duration_oracle_accepts_exact_generated_intervals_only(
    start_offset_ms: int,
    duration_ms: int,
) -> None:
    epoch = datetime(2026, 1, 1, tzinfo=timezone.utc)
    start = epoch + timedelta(milliseconds=start_offset_ms)
    end = start + timedelta(milliseconds=duration_ms)
    start_text = start.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    end_text = end.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    assert _duration_error(start_text, end_text, duration_ms, ("duration_ms",)) is None
    assert _duration_error(start_text, end_text, duration_ms + 1, ("duration_ms",)) is not None


@settings(max_examples=35, deadline=None)
@given(caller_role=st.sampled_from(M1_ROLES), summary_role=st.sampled_from(M1_ROLES))
def test_ctr_033_role_query_oracle_never_leaks_another_role_stream(
    caller_role: str,
    summary_role: str,
) -> None:
    assume(caller_role != summary_role)
    assert _role_query_errors(_summary(summary_role), caller_role)


def test_ctr_033_is_an_offline_closed_draft_2020_12_schema() -> None:
    schema = _load_schema()
    check_schema, _, _ = _jsonschema_api()
    check_schema(schema)
    assert schema.get("$schema") == DRAFT_2020_12
    assert schema.get("$id") == SCHEMA_ID
    assert schema.get("title") == "TraceSummary"
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False
    remote_references = [
        reference for reference in _iter_references(schema) if not reference.startswith("#")
    ]
    assert not remote_references, f"CTR-033 must validate offline: {remote_references!r}"


def test_ctr_033_declares_authorization_and_redaction_as_runtime_guards() -> None:
    schema = _load_schema()
    constraints = schema.get(RUNTIME_CONSTRAINTS)
    ordering = schema.get(STABLE_ORDERING_ANNOTATION)
    assert isinstance(constraints, list)
    assert isinstance(ordering, list)
    for expected in EXPECTED_RUNTIME_CONSTRAINTS:
        assert expected in constraints
    assert ordering == list(STABLE_ORDERING)


@pytest.mark.parametrize("role", M1_ROLES)
def test_ctr_033_accepts_exactly_one_m1_role_scope(role: str) -> None:
    summary = _summary(role)
    _assert_accepted(summary)
    assert not _role_query_errors(summary, role)


@pytest.mark.parametrize("role", ("maintainer", "presenter", "admin", "*", "researcher,planner"))
def test_ctr_033_rejects_unknown_or_multi_role_scope(role: str) -> None:
    valid = _summary()
    invalid = deepcopy(valid)
    invalid["role"] = role
    for span in _array(invalid["spans"], "spans"):
        _object(span, "span")["role"] = role
    _assert_new_schema_error(valid, invalid, ("role",))


@pytest.mark.parametrize("tier", TIERS)
@pytest.mark.parametrize("quadrant", QUADRANTS)
def test_ctr_033_accepts_every_metric_tier_and_quadrant(
    tier: str,
    quadrant: str,
) -> None:
    summary = _summary()
    measurement = _object(_array(summary["measurements"], "measurements")[0], "measurement")
    measurement["tier"] = tier
    measurement["quadrant"] = quadrant
    _assert_accepted(summary)


def test_ctr_033_accepts_signed_finite_process_measurements() -> None:
    summary = _summary()
    measurement = _object(_array(summary["measurements"], "measurements")[0], "measurement")
    measurement["value"] = -0.25
    _assert_accepted(summary)


@pytest.mark.parametrize("field", ("tier", "quadrant"))
def test_ctr_033_every_measurement_requires_both_evaluation_tags(field: str) -> None:
    valid = _summary()
    invalid = deepcopy(valid)
    del _object(_array(invalid["measurements"], "measurements")[0], "measurement")[field]
    _assert_new_schema_error(valid, invalid, ("measurements", "0"))

    malformed = deepcopy(valid)
    _object(_array(malformed["measurements"], "measurements")[0], "measurement")[field] = (
        "T4" if field == "tier" else "5"
    )
    _assert_new_schema_error(valid, malformed, ("measurements", "0", field))


@pytest.mark.parametrize(
    "path",
    (
        ("schema_version",),
        ("trace_id",),
        ("root_span_id",),
        ("run_id",),
        ("config_hash",),
        ("sim_date",),
        ("role",),
        ("agent",),
        ("entity_id",),
        ("adapter",),
        ("prompt_version",),
        ("tool_name",),
        ("started_at",),
        ("ended_at",),
        ("duration_ms",),
        ("outcome",),
        ("error",),
        ("spans",),
        ("usage",),
        ("measurements",),
        ("references",),
        ("spans", 0, "sequence"),
        ("spans", 0, "trace_id"),
        ("spans", 0, "span_id"),
        ("spans", 0, "parent_span_id"),
        ("spans", 0, "run_id"),
        ("spans", 0, "config_hash"),
        ("spans", 0, "sim_date"),
        ("spans", 0, "role"),
        ("spans", 0, "agent"),
        ("spans", 0, "entity_id"),
        ("spans", 0, "operation"),
        ("spans", 0, "adapter"),
        ("spans", 0, "provider"),
        ("spans", 0, "model"),
        ("spans", 0, "model_version"),
        ("spans", 0, "prompt_version"),
        ("spans", 0, "tool_name"),
        ("spans", 0, "tokens_in"),
        ("spans", 0, "tokens_out"),
        ("spans", 0, "cost_usd"),
        ("spans", 0, "latency_ms"),
        ("spans", 0, "started_at"),
        ("spans", 0, "ended_at"),
        ("spans", 0, "duration_ms"),
        ("spans", 0, "outcome"),
        ("spans", 0, "error"),
        ("usage", 0, "provider"),
        ("usage", 0, "model"),
        ("usage", 0, "model_version"),
        ("usage", 0, "calls"),
        ("usage", 0, "tokens_in"),
        ("usage", 0, "tokens_out"),
        ("usage", 0, "cost_usd"),
        ("usage", 0, "latency_ms"),
        ("measurements", 0, "measurement_name"),
        ("measurements", 0, "measurement_version"),
        ("measurements", 0, "tier"),
        ("measurements", 0, "quadrant"),
        ("measurements", 0, "value"),
        ("measurements", 0, "unit"),
        ("measurements", 0, "sample_count"),
        ("references", "source_ids"),
        ("references", "evidence_ids"),
        ("references", "artifact_ids"),
    ),
)
def test_ctr_033_requires_every_safe_summary_component(path: tuple[PathPart, ...]) -> None:
    valid = _summary()
    invalid = deepcopy(valid)
    _delete_path(invalid, path)
    _assert_new_schema_error(valid, invalid, path[:-1])


@pytest.mark.parametrize(
    ("path", "invalid_value"),
    (
        (("schema_version",), "latest"),
        (("trace_id",), "f" * 31),
        (("trace_id",), "G" * 32),
        (("root_span_id",), "f" * 15),
        (("run_id",), "not-a-uuid"),
        (("config_hash",), "A" * 64),
        (("sim_date",), "2026-09-08T00:00:00Z"),
        (("agent",), "system"),
        (("started_at",), "2026-09-08"),
        (("ended_at",), "later"),
        (("duration_ms",), -1),
        (("duration_ms",), True),
        (("outcome",), "ok"),
        (("spans", 0, "sequence"), -1),
        (("spans", 0, "span_id"), "z" * 16),
        (("spans", 0, "sim_date"), "2026-09-08T00:00:00Z"),
        (("spans", 0, "agent"), "system"),
        (("spans", 0, "entity_id"), "not-a-uuid"),
        (("spans", 0, "tokens_in"), -1),
        (("spans", 0, "tokens_out"), True),
        (("spans", 0, "cost_usd"), -0.01),
        (("spans", 0, "latency_ms"), -1),
        (("usage", 0, "tokens_in"), -1),
        (("usage", 0, "tokens_out"), True),
        (("usage", 0, "cost_usd"), -0.01),
        (("usage", 0, "latency_ms"), -1),
        (("measurements", 0, "sample_count"), -1),
        (("references", "source_ids"), ["not-a-uuid"]),
        (("references", "artifact_ids"), ["not-a-uuid"]),
    ),
)
def test_ctr_033_rejects_malformed_or_negative_values(
    path: tuple[PathPart, ...], invalid_value: object
) -> None:
    valid = _summary()
    invalid = deepcopy(valid)
    _set_path(invalid, path, invalid_value)
    _assert_new_schema_error(valid, invalid, path)


@pytest.mark.parametrize(
    "path",
    (
        ("schema_version",),
        ("adapter",),
        ("prompt_version",),
        ("spans", 0, "operation"),
        ("spans", 0, "adapter"),
        ("spans", 0, "provider"),
        ("spans", 0, "model"),
        ("spans", 0, "model_version"),
        ("usage", 0, "provider"),
        ("usage", 0, "model"),
        ("usage", 0, "model_version"),
        ("measurements", 0, "measurement_name"),
        ("measurements", 0, "measurement_version"),
        ("measurements", 0, "unit"),
    ),
)
@pytest.mark.parametrize("blank", ("", "   "))
def test_ctr_033_rejects_blank_safe_identifiers(path: tuple[PathPart, ...], blank: str) -> None:
    valid = _summary()
    invalid = deepcopy(valid)
    _set_path(invalid, path, blank)
    _assert_new_schema_error(valid, invalid, path)


@pytest.mark.parametrize("nonfinite", (float("nan"), float("inf"), float("-inf")))
@pytest.mark.parametrize(
    "path",
    (
        ("spans", 0, "cost_usd"),
        ("usage", 0, "cost_usd"),
        ("measurements", 0, "value"),
    ),
)
def test_ctr_033_rejects_nonfinite_numbers(path: tuple[PathPart, ...], nonfinite: float) -> None:
    valid = _summary()
    invalid = deepcopy(valid)
    _set_path(invalid, path, nonfinite)
    _assert_new_schema_error(valid, invalid, path)


def test_ctr_033_requires_all_or_none_model_attribution_on_each_span() -> None:
    valid = _summary()
    for field, value in (
        ("provider", "openai"),
        ("model", "gpt-5-mini"),
        ("model_version", "2026-08-01"),
    ):
        invalid = deepcopy(valid)
        _object(_array(invalid["spans"], "spans")[1], "span")[field] = value
        _assert_new_schema_error(valid, invalid, ("spans", "1"))

    unattributed_tokens = deepcopy(valid)
    _object(_array(unattributed_tokens["spans"], "spans")[1], "span")["tokens_in"] = 1
    _assert_new_schema_error(valid, unattributed_tokens, ("spans", "1"))


def test_ctr_033_error_taxonomy_matches_the_trace_outcome() -> None:
    failed = _summary(outcome="failed")
    partial = _summary(outcome="partial")
    _assert_accepted(failed)
    _assert_accepted(partial)

    for valid in (failed, partial):
        missing = deepcopy(valid)
        missing["error"] = None
        _assert_new_schema_error(valid, missing, ("error",))
        for field in ("category", "code", "retryable", "stage"):
            missing_field = deepcopy(valid)
            del _object(missing_field["error"], "error")[field]
            _assert_new_schema_error(valid, missing_field, ("error",))

    success = _summary()
    contradictory = deepcopy(success)
    contradictory["error"] = _error()
    _assert_new_schema_error(success, contradictory, ("error",))

    contradictory_span = deepcopy(success)
    _object(_array(contradictory_span["spans"], "spans")[0], "span")["error"] = _error()
    _assert_new_schema_error(success, contradictory_span, ("spans", "0", "error"))

    failed_span = _summary(outcome="failed")
    _object(_array(failed_span["spans"], "spans")[0], "span")["error"] = None
    _assert_new_schema_error(failed, failed_span, ("spans", "0", "error"))

    for field, invalid_value in (
        ("category", "network_error"),
        ("code", "source_timeout"),
        ("code", ""),
        ("stage", "researcher"),
        ("retryable", "yes"),
    ):
        malformed = deepcopy(failed)
        _object(malformed["error"], "error")[field] = invalid_value
        _assert_new_schema_error(failed, malformed, ("error", field))


@pytest.mark.parametrize("category", ERROR_CATEGORIES)
def test_ctr_033_accepts_each_registered_run_error_category(category: str) -> None:
    summary = _summary(outcome="failed")
    _object(summary["error"], "error")["category"] = category
    _assert_accepted(summary)


@pytest.mark.parametrize("stage", ERROR_STAGES)
def test_ctr_033_accepts_each_registered_run_error_stage(stage: str) -> None:
    summary = _summary(outcome="failed")
    _object(summary["error"], "error")["stage"] = stage
    _assert_accepted(summary)


@pytest.mark.parametrize(
    "path",
    (
        (),
        ("error",),
        ("spans", 0),
        ("spans", 0, "error"),
        ("usage", 0),
        ("measurements", 0),
        ("references",),
    ),
)
def test_ctr_033_closes_every_summary_object(path: tuple[PathPart, ...]) -> None:
    valid = _summary(outcome="failed") if "error" in path else _summary()
    invalid = deepcopy(valid)
    _object(_at_path(invalid, path), repr(path))["uncontracted_field"] = "must-not-pass"
    _assert_new_schema_error(valid, invalid, path)


@pytest.mark.parametrize(
    "field",
    tuple(sorted(FORBIDDEN_FIELD_NAMES)),
)
def test_ctr_033_forbids_content_secrets_and_arbitrary_attribute_bags(field: str) -> None:
    valid = _summary()
    invalid = deepcopy(valid)
    invalid[field] = "attacker-controlled or secret material"
    _assert_new_schema_error(valid, invalid, ())
    assert _redaction_errors(invalid)


@pytest.mark.parametrize(
    "secret_value",
    (
        "Bearer top-secret-token",
        "sk-live_1234567890abcdef",
        "-----BEGIN PRIVATE KEY-----",
    ),
)
def test_ctr_033_semantic_redaction_rejects_secrets_hidden_in_allowed_fields(
    secret_value: str,
) -> None:
    valid = _summary()
    invalid = deepcopy(valid)
    invalid["adapter"] = secret_value
    errors = _redaction_errors(invalid)
    assert any(path == ("adapter",) for path, _, _ in errors)


def test_ctr_033_span_linkage_and_duration_cannot_drift_from_the_summary() -> None:
    valid = _summary()

    for path, value in (
        (("spans", 1, "trace_id"), "f" * 32),
        (("spans", 1, "run_id"), ENTITY_ID),
        (("spans", 1, "config_hash"), "f" * 64),
        (("spans", 1, "sim_date"), "2026-09-07"),
        (("spans", 1, "role"), "planner"),
        (("spans", 1, "agent"), "committer"),
        (("spans", 1, "entity_id"), SOURCE_ID),
        (("spans", 1, "duration_ms"), 301),
        (("duration_ms",), 999),
    ):
        invalid = deepcopy(valid)
        _set_path(invalid, path, value)
        _assert_new_contract_error(valid, invalid, path)

    cyclic = deepcopy(valid)
    _object(_array(cyclic["spans"], "spans")[1], "span")["parent_span_id"] = CHILD_SPAN_ID
    _assert_new_contract_error(valid, cyclic, ("spans",))

    outside = deepcopy(valid)
    child = _object(_array(outside["spans"], "spans")[1], "span")
    child["ended_at"] = "2026-09-08T12:00:02Z"
    child["duration_ms"] = 1900
    _assert_new_contract_error(valid, outside, ("spans", "1"))


def test_ctr_033_usage_aggregates_exactly_match_attributed_model_spans() -> None:
    valid = _summary()
    for field, value in (
        ("calls", 2),
        ("tokens_in", 1201),
        ("tokens_out", 301),
        ("cost_usd", 0.016),
        ("latency_ms", 851),
    ):
        invalid = deepcopy(valid)
        _object(_array(invalid["usage"], "usage")[0], "usage")[field] = value
        _assert_new_contract_error(valid, invalid, ("usage",))


def test_ctr_033_rejects_duplicate_or_unstable_aggregates_and_references() -> None:
    valid = _summary()

    duplicate_usage = deepcopy(valid)
    usage = _array(duplicate_usage["usage"], "usage")
    usage.append(deepcopy(usage[0]))
    _assert_new_contract_error(valid, duplicate_usage, ("usage",))

    duplicate_measurement = deepcopy(valid)
    measurements = _array(duplicate_measurement["measurements"], "measurements")
    measurements.append(deepcopy(measurements[0]))
    _assert_new_contract_error(valid, duplicate_measurement, ("measurements",))

    duplicate_reference = deepcopy(valid)
    source_ids = _array(
        _object(duplicate_reference["references"], "references")["source_ids"],
        "source_ids",
    )
    source_ids.append(source_ids[0])
    _assert_new_contract_error(valid, duplicate_reference, ("references", "source_ids"))

    unordered_spans = deepcopy(valid)
    _array(unordered_spans["spans"], "spans").reverse()
    _assert_new_contract_error(valid, unordered_spans, ("spans",))
