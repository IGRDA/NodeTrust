"""Contract tests for CTR-016 run metrics."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable
from copy import deepcopy
from datetime import date, datetime
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast

import pytest

JsonObject = dict[str, Any]
ErrorFingerprint = tuple[tuple[str, ...], str, str]
MetricIdentity = tuple[str, ...]


class _ValidationError(Protocol):
    @property
    def absolute_path(self) -> Iterable[object]: ...

    @property
    def validator(self) -> object: ...

    @property
    def message(self) -> str: ...


class _Validator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationError]: ...


_REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
_SCHEMA_PATH = _REPOSITORY_ROOT / "contracts/schema/run_metrics.schema.json"
_CONFIG_HASH = "17" * 32

_UNIQUE_METRIC_IDENTITY = {
    "collection": "metrics",
    "fields": ["metric_name", "metric_version"],
}
_EVALUATION_TIME_ORDER = {
    "operation": "date_time_not_before",
    "left": "evaluation_completed_at",
    "right": "evaluation_started_at",
    "when": "both_non_null",
}


def _parse_rfc3339(value: str) -> datetime | None:
    if not value:
        return None
    normalized = value[:-1] + "+00:00" if value[-1] in {"Z", "z"} else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _is_rfc3339_datetime(value: object) -> bool:
    if not isinstance(value, str):
        return False
    if (
        re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})",
            value,
        )
        is None
    ):
        return False
    return _parse_rfc3339(value) is not None


def _is_iso_date(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return False
    return parsed.isoformat() == value


def _is_finite_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _duplicate_metric_identities(metrics: object, fields: object) -> set[MetricIdentity]:
    if not isinstance(metrics, list) or not isinstance(fields, list) or not fields:
        return set()
    if any(not isinstance(field, str) or not field for field in fields):
        return set()

    seen: set[MetricIdentity] = set()
    duplicates: set[MetricIdentity] = set()
    for metric in metrics:
        if not isinstance(metric, dict):
            continue
        values = [metric.get(field) for field in fields]
        if any(not isinstance(value, str) or not value for value in values):
            continue
        identity = tuple(cast(str, value) for value in values)
        if identity in seen:
            duplicates.add(identity)
        seen.add(identity)
    return duplicates


def _load_schema() -> JsonObject:
    if not _SCHEMA_PATH.is_file():
        pytest.skip("CTR-016 schema creation is the T040 implementation step")
    try:
        document = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        pytest.fail(f"CTR-016 schema is not readable JSON: {error}", pytrace=False)
    assert isinstance(document, dict), "CTR-016 schema root must be a JSON object"
    return cast(JsonObject, document)


def _build_validator(schema: JsonObject) -> _Validator:
    jsonschema = import_module("jsonschema")
    validator_class = jsonschema.Draft202012Validator
    format_checker = jsonschema.FormatChecker()
    format_checker.checks("date-time")(_is_rfc3339_datetime)
    format_checker.checks("date")(_is_iso_date)
    format_checker.checks("finite-number")(_is_finite_number)
    try:
        validator_class.check_schema(schema)
    except Exception as error:
        pytest.fail(f"CTR-016 must be valid Draft 2020-12 JSON Schema: {error}")
    return cast(
        _Validator,
        validator_class(schema, format_checker=format_checker),
    )


@pytest.fixture(scope="module")
def run_metrics_schema() -> JsonObject:
    return _load_schema()


@pytest.fixture(scope="module")
def run_metrics_validator(run_metrics_schema: JsonObject) -> _Validator:
    return _build_validator(run_metrics_schema)


def _numeric_value(value: float = 0.92) -> JsonObject:
    return {"kind": "number", "value": value}


def _series_value() -> JsonObject:
    return {
        "kind": "series",
        "points": [
            {"period": "2026-09-07", "value": 0.90},
            {"period": "2026-09-08", "value": 0.94},
        ],
    }


def _boolean_value() -> JsonObject:
    return {"kind": "boolean", "value": True}


def _text_value() -> JsonObject:
    return {"kind": "text", "value": "partial"}


def _unavailable_value() -> JsonObject:
    return {
        "kind": "unavailable",
        "reason": "the T2 reference dataset is unavailable for this replay",
    }


def _metric(
    *,
    metric_name: str = "evidence_support",
    metric_version: str = "1.0.0",
    tier: str = "T1",
    quadrant: str = "④",
    value: JsonObject | None = None,
    unit: str = "ratio",
    direction: str = "higher_is_better",
) -> JsonObject:
    return {
        "metric_name": metric_name,
        "metric_version": metric_version,
        "tier": tier,
        "quadrant": quadrant,
        "value": _numeric_value() if value is None else value,
        "unit": unit,
        "direction": direction,
        "sample_count": 50,
        "evidence_refs": ["evidence://run/90a7/support-manifest.json"],
        "artifact_refs": ["artifact://run/90a7/metrics/evidence-support.json"],
    }


def _run_metrics(*, metrics: list[JsonObject] | None = None) -> JsonObject:
    return {
        "schema_version": "1.0.0",
        "run_id": "90a70329-8bd4-460a-8420-3457cabe418a",
        "config_hash": _CONFIG_HASH,
        "dataset": {
            "dataset_id": "synthetic-company-world",
            "dataset_version": "2026-09-08",
        },
        "evaluation_started_at": "2026-09-08T09:00:00Z",
        "evaluation_completed_at": "2026-09-08T09:05:00Z",
        "metrics": [_metric()] if metrics is None else metrics,
    }


def _nested(instance: JsonObject, field_name: str) -> JsonObject:
    value = instance[field_name]
    assert isinstance(value, dict)
    return cast(JsonObject, value)


def _metrics(instance: JsonObject) -> list[JsonObject]:
    value = instance["metrics"]
    assert isinstance(value, list)
    assert all(isinstance(item, dict) for item in value)
    return cast(list[JsonObject], value)


def _value(metric: JsonObject) -> JsonObject:
    return _nested(metric, "value")


def _declared_unique_constraints(schema: JsonObject) -> list[JsonObject]:
    constraints = schema.get("x-nodetrust-unique-by")
    if not isinstance(constraints, list):
        return []
    return [cast(JsonObject, item) for item in constraints if isinstance(item, dict)]


def _declared_cross_field_constraints(schema: JsonObject) -> list[JsonObject]:
    constraints = schema.get("x-nodetrust-cross-field-constraints")
    if not isinstance(constraints, list):
        return []
    return [cast(JsonObject, item) for item in constraints if isinstance(item, dict)]


def _schema_error_fingerprints(
    validator: _Validator, instance: JsonObject
) -> set[ErrorFingerprint]:
    return {
        (
            tuple(str(part) for part in error.absolute_path),
            str(error.validator),
            error.message,
        )
        for error in validator.iter_errors(instance)
    }


def _contract_error_fingerprints(
    schema: JsonObject, validator: _Validator, instance: JsonObject
) -> set[ErrorFingerprint]:
    errors = _schema_error_fingerprints(validator, instance)

    if _UNIQUE_METRIC_IDENTITY in _declared_unique_constraints(schema):
        duplicate_identities = _duplicate_metric_identities(
            instance.get("metrics"), _UNIQUE_METRIC_IDENTITY["fields"]
        )
        for identity in duplicate_identities:
            errors.add(
                (
                    ("metrics",),
                    "x-nodetrust-unique-by",
                    f"duplicate metric identity: {identity!r}",
                )
            )

    if _EVALUATION_TIME_ORDER in _declared_cross_field_constraints(schema):
        started = instance.get("evaluation_started_at")
        completed = instance.get("evaluation_completed_at")
        if isinstance(started, str) and isinstance(completed, str):
            parsed_started = _parse_rfc3339(started)
            parsed_completed = _parse_rfc3339(completed)
            if (
                parsed_started is not None
                and parsed_completed is not None
                and parsed_completed < parsed_started
            ):
                errors.add(
                    (
                        ("evaluation_completed_at",),
                        "x-nodetrust-cross-field-constraints",
                        "evaluation_completed_at must not precede evaluation_started_at",
                    )
                )
    return errors


def _assert_accepted(schema: JsonObject, validator: _Validator, instance: JsonObject) -> None:
    errors = _contract_error_fingerprints(schema, validator, instance)
    assert not errors, "Expected valid CTR-016 run metrics; errors were:\n" + "\n".join(
        sorted(repr(error) for error in errors)
    )


def _assert_variant_rejected_for_its_change(
    schema: JsonObject,
    validator: _Validator,
    valid_instance: JsonObject,
    invalid_variant: JsonObject,
) -> None:
    baseline_errors = _contract_error_fingerprints(schema, validator, valid_instance)
    variant_errors = _contract_error_fingerprints(schema, validator, invalid_variant)
    new_errors = variant_errors - baseline_errors
    assert new_errors, (
        "CTR-016-invalid variant introduced no contract error; baseline errors were "
        f"{sorted(baseline_errors)!r}"
    )


@pytest.mark.parametrize(
    "valid_value",
    [
        "2026-09-08T09:05:00Z",
        "2026-09-08T10:05:00+01:00",
        "2026-09-08t09:05:00.123z",
    ],
)
def test_ctr_016_rfc3339_helper_accepts_valid_values(valid_value: str) -> None:
    assert _is_rfc3339_datetime(valid_value)


@pytest.mark.parametrize(
    "invalid_value",
    [None, 1, True, "", "not-a-time", "2026-09-08T09:05:00"],
)
def test_ctr_016_rfc3339_helper_rejects_wrong_type_empty_and_naive_values(
    invalid_value: object,
) -> None:
    assert not _is_rfc3339_datetime(invalid_value)


@pytest.mark.parametrize("valid_value", ["2026-09-08", "2000-02-29"])
def test_ctr_016_iso_date_helper_accepts_valid_values(valid_value: str) -> None:
    assert _is_iso_date(valid_value)


@pytest.mark.parametrize(
    "invalid_value",
    [None, 1, True, "", "2026-9-8", "2026-02-30"],
)
def test_ctr_016_iso_date_helper_rejects_wrong_type_empty_and_invalid_values(
    invalid_value: object,
) -> None:
    assert not _is_iso_date(invalid_value)


@pytest.mark.parametrize("valid_value", [-2, 0, 5, -1.25, 3.5])
def test_ctr_016_finite_number_helper_accepts_finite_numbers(
    valid_value: int | float,
) -> None:
    assert _is_finite_number(valid_value)


@pytest.mark.parametrize(
    "invalid_value",
    [None, "", "0", True, False, [], {}, math.nan, math.inf, -math.inf],
)
def test_ctr_016_finite_number_helper_rejects_wrong_type_and_nonfinite_values(
    invalid_value: object,
) -> None:
    assert not _is_finite_number(invalid_value)


@pytest.mark.parametrize(
    ("metrics", "fields"),
    [
        (None, ["metric_name", "metric_version"]),
        ({}, ["metric_name", "metric_version"]),
        ([], ["metric_name", "metric_version"]),
        ([None, {}, {"metric_name": 1}], ["metric_name", "metric_version"]),
        ([_metric()], None),
        ([_metric()], []),
        ([_metric()], ["", "metric_version"]),
    ],
)
def test_ctr_016_unique_identity_helper_handles_wrong_type_and_empty_data(
    metrics: object, fields: object
) -> None:
    assert _duplicate_metric_identities(metrics, fields) == set()


def test_ctr_016_unique_identity_helper_finds_selected_key_duplicates() -> None:
    first = _metric()
    duplicate = deepcopy(first)
    duplicate["tier"] = "T3"
    duplicate["quadrant"] = "①"
    duplicate["value"] = _numeric_value(0.5)
    assert _duplicate_metric_identities([first, duplicate], ["metric_name", "metric_version"]) == {
        ("evidence_support", "1.0.0")
    }


def test_ctr_016_registered_schema_exists() -> None:
    assert _SCHEMA_PATH.is_file(), (
        "CTR-016 requires contracts/schema/run_metrics.schema.json; schema creation belongs to T040"
    )


def test_ctr_016_accepts_each_explicit_metric_value_kind(
    run_metrics_schema: JsonObject, run_metrics_validator: _Validator
) -> None:
    metrics = [
        _metric(),
        _metric(
            metric_name="daily_increment_precision",
            tier="T1",
            quadrant="①",
            value=_series_value(),
        ),
        _metric(
            metric_name="schema_conformance",
            tier="T0",
            quadrant="②",
            value=_boolean_value(),
            unit="boolean",
            direction="target",
        ),
        _metric(
            metric_name="coverage_outcome",
            tier="T0",
            quadrant="②",
            value=_text_value(),
            unit="status",
            direction="descriptive",
        ),
        _metric(
            metric_name="reference_floor_recall",
            tier="T2",
            quadrant="①",
            value=_unavailable_value(),
        ),
    ]
    _assert_accepted(run_metrics_schema, run_metrics_validator, _run_metrics(metrics=metrics))


@pytest.mark.parametrize("invalid_metrics", [None, {}, [], [None], ["untagged"]])
def test_ctr_016_requires_a_nonempty_metric_collection(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    invalid_metrics: object,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    invalid["metrics"] = invalid_metrics
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("run_id", ""),
        ("run_id", "not-a-uuid"),
        ("config_hash", "abc123"),
        ("config_hash", "A" * 64),
    ],
)
def test_ctr_016_rejects_malformed_run_and_config_identities(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    field_name: str,
    invalid_value: str,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    invalid[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("missing_field", ["run_id", "config_hash", "dataset"])
def test_ctr_016_requires_run_config_and_dataset_identities(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    missing_field: str,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    del invalid[missing_field]
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("field_name", ["dataset_id", "dataset_version"])
@pytest.mark.parametrize("invalid_value", ["", "   "])
def test_ctr_016_dataset_identity_and_version_are_nonempty(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    field_name: str,
    invalid_value: str,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    _nested(invalid, "dataset")[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("missing_field", ["dataset_id", "dataset_version"])
def test_ctr_016_requires_dataset_id_and_dataset_version_independently(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    missing_field: str,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    del _nested(invalid, "dataset")[missing_field]
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("tag_name", ["tier", "quadrant"])
def test_ctr_016_every_metric_independently_requires_both_matrix_tags(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    tag_name: str,
) -> None:
    metrics = [_metric(), _metric(metric_name="attribute_entailment")]
    valid = _run_metrics(metrics=metrics)
    invalid = deepcopy(valid)
    del _metrics(invalid)[1][tag_name]
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("invalid_tier", [None, 0, "", "0", "T4"])
def test_ctr_016_rejects_values_outside_tier_t0_through_t3(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    invalid_tier: object,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    _metrics(invalid)[0]["tier"] = invalid_tier
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("invalid_quadrant", [None, 1, "", "1", "⑤"])
def test_ctr_016_rejects_values_outside_quadrants_one_through_four(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    invalid_quadrant: object,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    _metrics(invalid)[0]["quadrant"] = invalid_quadrant
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("tag_name", ["tier", "quadrant"])
def test_ctr_016_root_tag_cannot_replace_a_metric_tag(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    tag_name: str,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    metric = _metrics(invalid)[0]
    invalid[tag_name] = metric.pop(tag_name)
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("metric_name", ""),
        ("metric_name", "   "),
        ("metric_name", "Evidence Support"),
        ("metric_version", ""),
        ("metric_version", "v1"),
        ("metric_version", "1.0"),
    ],
)
def test_ctr_016_metric_name_and_version_are_stable_identifiers(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    field_name: str,
    invalid_value: str,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    _metrics(invalid)[0][field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("missing_field", ["metric_name", "metric_version"])
def test_ctr_016_requires_metric_name_and_definition_version(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    missing_field: str,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    del _metrics(invalid)[0][missing_field]
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


def test_ctr_016_declares_unique_metric_name_and_version_identity(
    run_metrics_schema: JsonObject,
) -> None:
    assert _UNIQUE_METRIC_IDENTITY in _declared_unique_constraints(run_metrics_schema)


def test_ctr_016_rejects_duplicate_metric_identity_even_when_values_or_tags_differ(
    run_metrics_schema: JsonObject, run_metrics_validator: _Validator
) -> None:
    first = _metric()
    duplicate = deepcopy(first)
    duplicate["tier"] = "T3"
    duplicate["quadrant"] = "①"
    duplicate["value"] = _numeric_value(0.5)
    valid = _run_metrics(metrics=[first])
    invalid = _run_metrics(metrics=[first, duplicate])
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("nonfinite_value", [math.nan, math.inf, -math.inf])
def test_ctr_016_rejects_nonfinite_scalar_metric_values(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    nonfinite_value: float,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    _value(_metrics(invalid)[0])["value"] = nonfinite_value
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("nonfinite_value", [math.nan, math.inf, -math.inf])
def test_ctr_016_rejects_nonfinite_series_metric_values(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    nonfinite_value: float,
) -> None:
    series_metric = _metric(
        metric_name="daily_increment_recall",
        tier="T1",
        quadrant="①",
        value=_series_value(),
    )
    valid = _run_metrics(metrics=[series_metric])
    invalid = deepcopy(valid)
    points = _value(_metrics(invalid)[0])["points"]
    assert isinstance(points, list) and isinstance(points[0], dict)
    points[0]["value"] = nonfinite_value
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("bare_value", [None, 0.92, True, "partial", [0.9, 0.94]])
def test_ctr_016_rejects_bare_or_untyped_metric_values(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    bare_value: object,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    _metrics(invalid)[0]["value"] = bare_value
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("invalid_text", ["", "   "])
def test_ctr_016_typed_text_value_is_nonempty(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    invalid_text: str,
) -> None:
    text_metric = _metric(value=_text_value(), unit="status", direction="descriptive")
    valid = _run_metrics(metrics=[text_metric])
    invalid = deepcopy(valid)
    _value(_metrics(invalid)[0])["value"] = invalid_text
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("invalid_reason", [None, "", "   "])
def test_ctr_016_unavailable_value_requires_an_explicit_reason(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    invalid_reason: object,
) -> None:
    unavailable_metric = _metric(value=_unavailable_value())
    valid = _run_metrics(metrics=[unavailable_metric])
    invalid = deepcopy(valid)
    unavailable = _value(_metrics(invalid)[0])
    if invalid_reason is None:
        del unavailable["reason"]
    else:
        unavailable["reason"] = invalid_reason
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


def test_ctr_016_unavailable_value_cannot_carry_a_fabricated_zero(
    run_metrics_schema: JsonObject, run_metrics_validator: _Validator
) -> None:
    unavailable_metric = _metric(value=_unavailable_value())
    valid = _run_metrics(metrics=[unavailable_metric])
    invalid = deepcopy(valid)
    _value(_metrics(invalid)[0])["value"] = 0
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


def test_ctr_016_daily_increment_metrics_remain_per_day_series(
    run_metrics_schema: JsonObject, run_metrics_validator: _Validator
) -> None:
    for metric_name in ("daily_increment_precision", "daily_increment_recall"):
        valid_metric = _metric(
            metric_name=metric_name,
            tier="T1",
            quadrant="①",
            value=_series_value(),
        )
        valid = _run_metrics(metrics=[valid_metric])
        invalid = deepcopy(valid)
        _metrics(invalid)[0]["value"] = _numeric_value(0.92)
        _assert_variant_rejected_for_its_change(
            run_metrics_schema, run_metrics_validator, valid, invalid
        )


@pytest.mark.parametrize(
    ("mutation", "invalid_value"),
    [
        ("empty_points", []),
        ("bad_period", "8 September 2026"),
        ("duplicate_point", None),
    ],
)
def test_ctr_016_series_has_distinct_dated_points(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    mutation: str,
    invalid_value: object,
) -> None:
    series_metric = _metric(
        metric_name="daily_increment_precision",
        tier="T1",
        quadrant="①",
        value=_series_value(),
    )
    valid = _run_metrics(metrics=[series_metric])
    invalid = deepcopy(valid)
    points = _value(_metrics(invalid)[0])["points"]
    assert isinstance(points, list) and isinstance(points[0], dict)
    if mutation == "empty_points":
        points.clear()
    elif mutation == "bad_period":
        points[0]["period"] = invalid_value
    else:
        points.append(deepcopy(points[0]))
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("unit", ""),
        ("unit", "   "),
        ("direction", "faster_is_always_better"),
        ("sample_count", -1),
        ("sample_count", 1.5),
        ("sample_count", True),
    ],
)
def test_ctr_016_requires_unit_direction_and_nonnegative_sample_count(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    field_name: str,
    invalid_value: object,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    _metrics(invalid)[0][field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("missing_field", ["value", "unit", "direction", "sample_count"])
def test_ctr_016_requires_metric_measurement_context(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    missing_field: str,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    del _metrics(invalid)[0][missing_field]
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("missing_field", ["evidence_refs", "artifact_refs"])
def test_ctr_016_requires_both_metric_provenance_reference_collections(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    missing_field: str,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    del _metrics(invalid)[0][missing_field]
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


def test_ctr_016_requires_at_least_one_evidence_or_artifact_reference(
    run_metrics_schema: JsonObject, run_metrics_validator: _Validator
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    metric = _metrics(invalid)[0]
    metric["evidence_refs"] = []
    metric["artifact_refs"] = []
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize("field_name", ["evidence_refs", "artifact_refs"])
@pytest.mark.parametrize("invalid_ref", ["", "   "])
def test_ctr_016_rejects_blank_metric_provenance_references(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    field_name: str,
    invalid_ref: str,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    _metrics(invalid)[0][field_name] = [invalid_ref]
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


def test_ctr_016_aggregate_cannot_replace_individually_tagged_metrics(
    run_metrics_schema: JsonObject, run_metrics_validator: _Validator
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    del invalid["metrics"]
    invalid["aggregate_score"] = 0.92
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("schema_version", ""),
        ("schema_version", "v1"),
        ("schema_version", "1.0"),
        ("evaluation_started_at", ""),
        ("evaluation_started_at", "today"),
        ("evaluation_completed_at", "2026-09-08T09:05:00"),
    ],
)
def test_ctr_016_requires_schema_version_and_rfc3339_evaluation_timestamps(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    field_name: str,
    invalid_value: str,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    invalid[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize(
    "missing_field",
    ["schema_version", "evaluation_started_at", "evaluation_completed_at"],
)
def test_ctr_016_requires_schema_version_and_both_evaluation_timestamps(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    missing_field: str,
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    del invalid[missing_field]
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


def test_ctr_016_declares_evaluation_timestamp_order(
    run_metrics_schema: JsonObject,
) -> None:
    assert _EVALUATION_TIME_ORDER in _declared_cross_field_constraints(run_metrics_schema)


def test_ctr_016_rejects_evaluation_completion_before_start(
    run_metrics_schema: JsonObject, run_metrics_validator: _Validator
) -> None:
    valid = _run_metrics()
    invalid = deepcopy(valid)
    invalid["evaluation_completed_at"] = "2026-09-08T08:59:59Z"
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("container_name", "extra_field"),
    [
        ("root", "overall_score"),
        ("dataset", "latest"),
        ("metric", "untagged_aggregate"),
        ("value", "raw_value"),
        ("point", "average"),
    ],
)
def test_ctr_016_closes_run_metric_and_value_objects(
    run_metrics_schema: JsonObject,
    run_metrics_validator: _Validator,
    container_name: str,
    extra_field: str,
) -> None:
    series_metric = _metric(
        metric_name="daily_increment_precision",
        tier="T1",
        quadrant="①",
        value=_series_value(),
    )
    valid = _run_metrics(metrics=[series_metric])
    invalid = deepcopy(valid)
    if container_name == "root":
        invalid[extra_field] = "must-not-pass"
    elif container_name == "dataset":
        _nested(invalid, "dataset")[extra_field] = "must-not-pass"
    elif container_name == "metric":
        _metrics(invalid)[0][extra_field] = "must-not-pass"
    elif container_name == "value":
        _value(_metrics(invalid)[0])[extra_field] = "must-not-pass"
    else:
        points = _value(_metrics(invalid)[0])["points"]
        assert isinstance(points, list) and isinstance(points[0], dict)
        points[0][extra_field] = "must-not-pass"
    _assert_variant_rejected_for_its_change(
        run_metrics_schema, run_metrics_validator, valid, invalid
    )
