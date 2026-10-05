"""Contract tests for the CTR-024 unique execution-attempt envelope."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable
from copy import deepcopy
from datetime import datetime
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast

import pytest

JsonObject = dict[str, Any]
ErrorFingerprint = tuple[tuple[str, ...], str, str]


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
_SCHEMA_PATH = _REPOSITORY_ROOT / "contracts/schema/run_envelope.schema.json"

_SEMANTIC_ARTIFACT_ID = "2677899c-6333-4e4d-b7e9-46a65f0e765d"
_RECOVERY_MANIFEST_ARTIFACT_ID = "eb28b946-f83f-47ae-a91f-863f48673824"
_REPLAY_OF_RUN_ID = "45562d08-e32e-4fe7-986c-832e762835c3"
_CONFIG_HASH = "2a" * 32
_DIGEST = "b7" * 32
_CODE_COMMIT = "c4" * 20

_START_FINISH_ORDER = {
    "operation": "date_time_not_before",
    "left": "finished_at",
    "right": "started_at",
    "when": "both_non_null",
}
_RECORDED_ORDER = {
    "operation": "date_time_not_before",
    "left": "recorded_to",
    "right": "recorded_from",
    "when": "both_non_null",
}
_ATTEMPT_PREDECESSOR_DISTINCT = {
    "operation": "not_equal",
    "left": "run_id",
    "right": "predecessor_run_id",
    "when": "both_non_null",
}
_REPLAY_ID_DISTINCT = {
    "operation": "not_equal",
    "left": "run_id",
    "right": "execution.replay_of",
    "when": "both_non_null",
}
_REQUIRED_CROSS_FIELD_CONSTRAINTS = (
    _START_FINISH_ORDER,
    _RECORDED_ORDER,
    _ATTEMPT_PREDECESSOR_DISTINCT,
    _REPLAY_ID_DISTINCT,
)

_BUDGET_PAIRS = (
    ("max_tokens_in", "tokens_in"),
    ("max_tokens_out", "tokens_out"),
    ("max_cost_usd", "cost_usd"),
    ("max_tool_calls", "tool_calls"),
    ("max_wall_seconds", "wall_seconds"),
    ("max_fetches_per_source", "peak_fetches_per_source"),
)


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
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _is_rfc3339_datetime(value: object) -> bool:
    return _parse_rfc3339(value) is not None


def _timestamp_not_before(left: object, right: object) -> bool | None:
    parsed_left = _parse_rfc3339(left)
    parsed_right = _parse_rfc3339(right)
    if parsed_left is None or parsed_right is None:
        return None
    return parsed_left >= parsed_right


def _is_finite_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _coverage_accounting_errors(value: object) -> set[str]:
    if not isinstance(value, dict):
        return {"coverage_not_object"}

    count_names = ("scope_total", "checked", "failed", "unresolved")
    counts: dict[str, int] = {}
    errors: set[str] = set()
    for name in count_names:
        count = value.get(name)
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            errors.add(f"invalid_{name}")
        else:
            counts[name] = count
    if errors:
        return errors
    if counts["scope_total"] < 1:
        errors.add("empty_scope")
    if counts["checked"] + counts["failed"] + counts["unresolved"] != counts["scope_total"]:
        errors.add("coverage_partition_mismatch")

    status = value.get("status")
    if status == "complete":
        if (
            counts["checked"] != counts["scope_total"]
            or counts["failed"] != 0
            or counts["unresolved"] != 0
        ):
            errors.add("false_complete")
    elif status == "not_started":
        if (
            counts["checked"] != 0
            or counts["failed"] != 0
            or counts["unresolved"] != counts["scope_total"]
        ):
            errors.add("false_not_started")
    elif status in {"in_progress", "partial", "incomplete"}:
        if counts["checked"] == counts["scope_total"]:
            errors.add("noncomplete_status_for_complete_coverage")
    else:
        errors.add("invalid_coverage_status")

    questions = value.get("open_questions")
    if not isinstance(questions, list) or any(
        not isinstance(question, str) or not question.strip() for question in questions
    ):
        errors.add("invalid_open_questions")
    elif counts["unresolved"] > 0 and not questions:
        errors.add("unresolved_without_open_question")
    return errors


def _budget_accounting_errors(value: object) -> set[str]:
    if not isinstance(value, dict):
        return {"budget_not_object"}
    limits = value.get("limits")
    usage = value.get("usage")
    if not isinstance(limits, dict) or not isinstance(usage, dict):
        return {"budget_limits_or_usage_not_object"}

    errors: set[str] = set()
    exhausted_dimensions = value.get("exhausted_dimensions")
    if not isinstance(exhausted_dimensions, list) or any(
        not isinstance(dimension, str) or not dimension for dimension in exhausted_dimensions
    ):
        errors.add("invalid_exhausted_dimensions")
        exhausted_dimensions = []
    elif len(exhausted_dimensions) != len(set(exhausted_dimensions)):
        errors.add("duplicate_exhausted_dimension")

    known_dimensions = {usage_name for _, usage_name in _BUDGET_PAIRS}
    if any(dimension not in known_dimensions for dimension in exhausted_dimensions):
        errors.add("unknown_exhausted_dimension")

    numeric_pairs: dict[str, tuple[int | float, int | float]] = {}
    for limit_name, usage_name in _BUDGET_PAIRS:
        limit = limits.get(limit_name)
        consumed = usage.get(usage_name)
        if not _is_finite_number(limit) or cast(float, limit) <= 0:
            errors.add(f"invalid_{limit_name}")
            continue
        if not _is_finite_number(consumed) or cast(float, consumed) < 0:
            errors.add(f"invalid_{usage_name}")
            continue
        numeric_pairs[usage_name] = (
            cast(int | float, limit),
            cast(int | float, consumed),
        )
        if cast(float, consumed) > cast(float, limit):
            errors.add(f"{usage_name}_over_limit")

    status = value.get("status")
    if status == "within_budget":
        if exhausted_dimensions:
            errors.add("within_budget_with_exhausted_dimension")
    elif status == "exhausted":
        if not exhausted_dimensions:
            errors.add("exhausted_without_dimension")
        for dimension in exhausted_dimensions:
            pair = numeric_pairs.get(dimension)
            if pair is not None and pair[1] < pair[0]:
                errors.add(f"{dimension}_marked_exhausted_below_limit")
    else:
        errors.add("invalid_budget_status")
    return errors


def _duplicate_artifact_ids(value: object) -> set[str]:
    if not isinstance(value, list):
        return set()
    seen: set[str] = set()
    duplicates: set[str] = set()
    for artifact in value:
        if not isinstance(artifact, dict):
            continue
        artifact_id = artifact.get("artifact_id")
        if not isinstance(artifact_id, str) or not artifact_id:
            continue
        if artifact_id in seen:
            duplicates.add(artifact_id)
        seen.add(artifact_id)
    return duplicates


def _artifact_reference_exists(
    artifacts: object, artifact_id: object, artifact_type: object
) -> bool:
    if (
        not isinstance(artifacts, list)
        or not isinstance(artifact_id, str)
        or not artifact_id
        or not isinstance(artifact_type, str)
        or not artifact_type
    ):
        return False
    return any(
        isinstance(artifact, dict)
        and artifact.get("artifact_id") == artifact_id
        and artifact.get("artifact_type") == artifact_type
        for artifact in artifacts
    )


def _load_schema() -> JsonObject:
    if not _SCHEMA_PATH.is_file():
        pytest.skip("CTR-024 schema creation is the T046 implementation step")
    try:
        document = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        pytest.fail(f"CTR-024 schema is not readable JSON: {error}", pytrace=False)
    assert isinstance(document, dict), "CTR-024 schema root must be a JSON object"
    return cast(JsonObject, document)


def _build_validator(schema: JsonObject) -> _Validator:
    jsonschema = import_module("jsonschema")
    validator_class = jsonschema.Draft202012Validator
    format_checker = jsonschema.FormatChecker()
    format_checker.checks("date-time")(_is_rfc3339_datetime)
    format_checker.checks("finite-number")(_is_finite_number)
    try:
        validator_class.check_schema(schema)
    except Exception as error:
        pytest.fail(f"CTR-024 must be valid Draft 2020-12 JSON Schema: {error}")
    return cast(
        _Validator,
        validator_class(schema, format_checker=format_checker),
    )


@pytest.fixture(scope="module")
def run_envelope_schema() -> JsonObject:
    return _load_schema()


@pytest.fixture(scope="module")
def run_envelope_validator(run_envelope_schema: JsonObject) -> _Validator:
    return _build_validator(run_envelope_schema)


def _artifact(
    artifact_type: str,
    artifact_id: str,
    *,
    digest: str = _DIGEST,
    size_bytes: int = 4096,
) -> JsonObject:
    return {
        "artifact_type": artifact_type,
        "artifact_id": artifact_id,
        "digest_algorithm": "sha256",
        "digest": digest,
        "size_bytes": size_bytes,
    }


def _coverage(status: str) -> JsonObject:
    if status == "complete":
        return {
            "status": "complete",
            "scope_total": 4,
            "checked": 4,
            "failed": 0,
            "unresolved": 0,
            "open_questions": [],
        }
    if status == "not_started":
        return {
            "status": "not_started",
            "scope_total": 4,
            "checked": 0,
            "failed": 0,
            "unresolved": 4,
            "open_questions": ["Run has not started."],
        }
    if status == "in_progress":
        return {
            "status": "in_progress",
            "scope_total": 4,
            "checked": 1,
            "failed": 0,
            "unresolved": 3,
            "open_questions": ["Three scoped checks remain."],
        }
    if status == "partial":
        return {
            "status": "partial",
            "scope_total": 4,
            "checked": 2,
            "failed": 1,
            "unresolved": 1,
            "open_questions": ["One scoped check remains after budget exhaustion."],
        }
    return {
        "status": "incomplete",
        "scope_total": 4,
        "checked": 1,
        "failed": 1,
        "unresolved": 2,
        "open_questions": ["Capture the missing canonical request before replay."],
    }


def _budget(*, exhausted: bool = False) -> JsonObject:
    usage = {
        "tokens_in": 4_000,
        "tokens_out": 2_000,
        "cost_usd": 1.25,
        "tool_calls": 40 if exhausted else 20,
        "wall_seconds": 180,
        "peak_fetches_per_source": 10,
    }
    return {
        "limits": {
            "max_tokens_in": 10_000,
            "max_tokens_out": 5_000,
            "max_cost_usd": 2.0,
            "max_tool_calls": 40,
            "max_wall_seconds": 300,
            "max_fetches_per_source": 20,
        },
        "usage": usage,
        "status": "exhausted" if exhausted else "within_budget",
        "exhausted_dimensions": ["tool_calls"] if exhausted else [],
    }


def _next_option(action: str = "retry") -> JsonObject:
    return {
        "action": action,
        "description": "Retry from retained immutable inputs.",
        "requires_authorization": action == "authorized_capture",
    }


def _failure(category: str) -> JsonObject:
    if category == "recording_miss":
        return {
            "category": "recording_miss",
            "code": "RECORDING_MISS",
            "stage": "replay",
            "detail": "No exact canonical-request recording exists.",
            "retryable": True,
            "missing_request_hash": "dd" * 32,
            "coverage_impact": {"failed": 1, "unresolved": 2},
            "next_options": [_next_option("authorized_capture")],
        }
    if category == "budget_exhausted":
        return {
            "category": "budget_exhausted",
            "code": "TOOL_CALL_BUDGET_EXHAUSTED",
            "stage": "research",
            "detail": "The accepted tool-call ceiling was reached.",
            "retryable": True,
            "coverage_impact": {"failed": 1, "unresolved": 1},
            "next_options": [_next_option("resume_next_run")],
        }
    return {
        "category": "artifact_integrity_failed",
        "code": "ARTIFACT_DIGEST_MISMATCH",
        "stage": "checkpoint",
        "detail": "A retained artifact did not match its declared digest.",
        "retryable": True,
        "coverage_impact": {"failed": 1, "unresolved": 2},
        "next_options": [_next_option("inspect_artifact")],
    }


def _checkpoint_verification() -> JsonObject:
    return {
        "checkpoint_id": "ce1b9dc4-820a-4845-9282-708f297c6b1a",
        "recovery_manifest_artifact_id": _RECOVERY_MANIFEST_ARTIFACT_ID,
        "verified_at": "2026-09-08T10:04:30Z",
        "failure_domain": "physically_distinct_encrypted_local_medium",
        "transaction_high_water_durable": True,
        "artifact_digests_verified": True,
        "postgres_archive_verified": True,
        "closed_manifest_verified": True,
        "encryption_verified": True,
        "distinct_medium_verified": True,
        "second_medium_read_back_verified": True,
        "manifest_published_last": True,
        "directory_synced": True,
    }


def _state(state: str) -> JsonObject:
    if state == "partial":
        return {"state": "partial", "failures": [_failure("budget_exhausted")]}
    if state == "incomplete":
        return {"state": "incomplete", "failures": [_failure("recording_miss")]}
    if state == "failed":
        return {
            "state": "failed",
            "failures": [_failure("artifact_integrity_failed")],
        }
    if state == "checkpointing":
        return {
            "state": "checkpointing",
            "checkpoint_id": "ce1b9dc4-820a-4845-9282-708f297c6b1a",
            "verification_state": "pending",
        }
    if state == "completed":
        return {
            "state": "completed",
            "checkpoint_verification": _checkpoint_verification(),
        }
    return {"state": state}


def _execution(mode: str) -> JsonObject:
    if mode == "capture":
        return {
            "mode": "capture",
            "capture_of": {
                "request_set_id": "bounded-day-2026-09-08",
                "request_set_digest": "a6" * 32,
            },
        }
    if mode == "replay":
        return {
            "mode": "replay",
            "replay_of": _REPLAY_OF_RUN_ID,
            "network_egress": "denied",
            "exact_recording_lookup": True,
            "live_fallback": False,
        }
    return {"mode": mode}


def _run_envelope(*, state: str = "completed", mode: str = "capture") -> JsonObject:
    terminal = state in {"partial", "incomplete", "failed", "completed"}
    has_semantic_artifact = state not in {"planned", "running"}
    coverage_status = {
        "planned": "not_started",
        "running": "in_progress",
        "partial": "partial",
        "incomplete": "incomplete",
        "failed": "incomplete",
        "checkpointing": "complete",
        "completed": "complete",
    }[state]
    artifacts = (
        [_artifact("semantic_artifact", _SEMANTIC_ARTIFACT_ID)] if has_semantic_artifact else []
    )
    if state == "completed":
        artifacts.append(
            _artifact(
                "recovery_manifest",
                _RECOVERY_MANIFEST_ARTIFACT_ID,
                size_bytes=2048,
            )
        )
    return {
        "schema_version": "1.0.0",
        "run_id": "a7701522-93c5-4a15-bfec-15920e5db19a",
        "attempt_number": 1,
        "predecessor_run_id": None,
        "config_hash": _CONFIG_HASH,
        "code_commit": _CODE_COMMIT,
        "execution": _execution(mode),
        "state": _state(state),
        "semantic_projection": (
            {
                "projection_version": "1.0.0",
                "canonicalization": "RFC8785",
                "digest_algorithm": "sha256",
                "semantic_digest": _DIGEST,
                "artifact_id": _SEMANTIC_ARTIFACT_ID,
            }
            if has_semantic_artifact
            else None
        ),
        "source_snapshot": {
            "snapshot_id": "public-sources-2026-09-08",
            "digest_algorithm": "sha256",
            "digest": "6f" * 32,
        },
        "recording_sets": {
            "source": {
                "recording_set_id": "source-recordings-2026-09-08",
                "digest_algorithm": "sha256",
                "digest": "7e" * 32,
                "recording_count": 12,
            },
            "model": {
                "recording_set_id": "model-recordings-2026-09-08",
                "digest_algorithm": "sha256",
                "digest": "8d" * 32,
                "recording_count": 8,
            },
        },
        "coverage": _coverage(coverage_status),
        "budget": _budget(exhausted=state == "partial"),
        "artifacts": artifacts,
        "telemetry": {
            "trace_id": "4f" * 16,
            "provider_request_ids": ["provider-request-001"],
            "measured_cost_usd": 1.25,
            "measured_latency_ms": 1250,
        },
        "started_at": None if state == "planned" else "2026-09-08T10:00:00Z",
        "finished_at": "2026-09-08T10:05:00Z" if terminal else None,
        "recorded_from": "2026-09-08T09:59:59Z",
        "recorded_to": "2026-09-08T10:05:00Z" if terminal else None,
    }


def _nested(instance: JsonObject, field_name: str) -> JsonObject:
    value = instance[field_name]
    assert isinstance(value, dict)
    return cast(JsonObject, value)


def _artifacts(instance: JsonObject) -> list[JsonObject]:
    value = instance["artifacts"]
    assert isinstance(value, list) and all(isinstance(item, dict) for item in value)
    return cast(list[JsonObject], value)


def _failures(instance: JsonObject) -> list[JsonObject]:
    value = _nested(instance, "state")["failures"]
    assert isinstance(value, list) and all(isinstance(item, dict) for item in value)
    return cast(list[JsonObject], value)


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

    if schema.get("x-nodetrust-coverage-accounting") is True:
        for error in _coverage_accounting_errors(instance.get("coverage")):
            errors.add((("coverage",), "x-nodetrust-coverage-accounting", error))

    if schema.get("x-nodetrust-budget-accounting") is True:
        for error in _budget_accounting_errors(instance.get("budget")):
            errors.add((("budget",), "x-nodetrust-budget-accounting", error))

    if schema.get("x-nodetrust-artifact-integrity") is True:
        artifacts = instance.get("artifacts")
        for artifact_id in _duplicate_artifact_ids(artifacts):
            errors.add((("artifacts",), "x-nodetrust-artifact-integrity", artifact_id))
        semantic_projection = instance.get("semantic_projection")
        if isinstance(semantic_projection, dict) and not _artifact_reference_exists(
            artifacts,
            semantic_projection.get("artifact_id"),
            "semantic_artifact",
        ):
            errors.add(
                (
                    ("semantic_projection", "artifact_id"),
                    "x-nodetrust-artifact-integrity",
                    "semantic artifact reference does not resolve",
                )
            )
        state = instance.get("state")
        if isinstance(state, dict) and state.get("state") == "completed":
            verification = state.get("checkpoint_verification")
            if isinstance(verification, dict) and not _artifact_reference_exists(
                artifacts,
                verification.get("recovery_manifest_artifact_id"),
                "recovery_manifest",
            ):
                errors.add(
                    (
                        (
                            "state",
                            "checkpoint_verification",
                            "recovery_manifest_artifact_id",
                        ),
                        "x-nodetrust-artifact-integrity",
                        "recovery manifest reference does not resolve",
                    )
                )

    declared = _declared_cross_field_constraints(schema)
    for constraint, left, right in (
        (
            _START_FINISH_ORDER,
            instance.get("finished_at"),
            instance.get("started_at"),
        ),
        (
            _RECORDED_ORDER,
            instance.get("recorded_to"),
            instance.get("recorded_from"),
        ),
    ):
        if constraint in declared and _timestamp_not_before(left, right) is False:
            errors.add(
                (
                    (constraint["left"],),
                    "x-nodetrust-cross-field-constraints",
                    f"{constraint['left']} must not precede {constraint['right']}",
                )
            )

    run_id = instance.get("run_id")
    predecessor = instance.get("predecessor_run_id")
    if (
        _ATTEMPT_PREDECESSOR_DISTINCT in declared
        and isinstance(run_id, str)
        and isinstance(predecessor, str)
        and run_id == predecessor
    ):
        errors.add(
            (
                ("predecessor_run_id",),
                "x-nodetrust-cross-field-constraints",
                "a retry must not be its own predecessor",
            )
        )

    execution = instance.get("execution")
    if (
        _REPLAY_ID_DISTINCT in declared
        and isinstance(run_id, str)
        and isinstance(execution, dict)
        and isinstance(execution.get("replay_of"), str)
        and run_id == execution["replay_of"]
    ):
        errors.add(
            (
                ("execution", "replay_of"),
                "x-nodetrust-cross-field-constraints",
                "a replay must have a new run identity",
            )
        )
    return errors


def _assert_accepted(schema: JsonObject, validator: _Validator, instance: JsonObject) -> None:
    errors = _contract_error_fingerprints(schema, validator, instance)
    assert not errors, "Expected valid CTR-024 RunEnvelope; errors were:\n" + "\n".join(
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
        "CTR-024-invalid variant introduced no contract error; baseline errors were "
        f"{sorted(baseline_errors)!r}"
    )


@pytest.mark.parametrize(
    "valid_value",
    [
        "2026-09-08T10:00:00Z",
        "2026-09-08T11:00:00+01:00",
        "2026-09-08t10:00:00.123z",
    ],
)
def test_ctr_024_rfc3339_helper_accepts_valid_values(valid_value: str) -> None:
    assert _is_rfc3339_datetime(valid_value)


@pytest.mark.parametrize(
    "invalid_value",
    [None, 1, True, [], {}, "", "not-a-time", "2026-09-08T10:00:00"],
)
def test_ctr_024_rfc3339_helper_rejects_empty_malformed_and_wrong_types(
    invalid_value: object,
) -> None:
    assert not _is_rfc3339_datetime(invalid_value)


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("2026-09-08T10:00:00Z", "2026-09-08T10:00:00Z", True),
        ("2026-09-08T10:00:01Z", "2026-09-08T10:00:00Z", True),
        ("2026-09-08T09:59:59Z", "2026-09-08T10:00:00Z", False),
        ("", "2026-09-08T10:00:00Z", None),
        (None, "2026-09-08T10:00:00Z", None),
        (1, {}, None),
    ],
)
def test_ctr_024_timestamp_order_helper_handles_edges_and_wrong_types(
    left: object, right: object, expected: bool | None
) -> None:
    assert _timestamp_not_before(left, right) is expected


@pytest.mark.parametrize("valid_value", [-2, 0, 5, -1.25, 3.5])
def test_ctr_024_finite_number_helper_accepts_finite_numbers(
    valid_value: int | float,
) -> None:
    assert _is_finite_number(valid_value)


@pytest.mark.parametrize(
    "invalid_value",
    [None, "", "0", True, False, [], {}, math.nan, math.inf, -math.inf],
)
def test_ctr_024_finite_number_helper_rejects_nonfinite_and_wrong_types(
    invalid_value: object,
) -> None:
    assert not _is_finite_number(invalid_value)


@pytest.mark.parametrize(
    "valid_coverage",
    [
        _coverage("not_started"),
        _coverage("in_progress"),
        _coverage("partial"),
        _coverage("incomplete"),
        _coverage("complete"),
    ],
)
def test_ctr_024_coverage_helper_accepts_valid_edge_partitions(
    valid_coverage: JsonObject,
) -> None:
    assert _coverage_accounting_errors(valid_coverage) == set()


@pytest.mark.parametrize(
    "invalid_coverage",
    [
        None,
        "",
        [],
        {},
        {"scope_total": True, "checked": 0, "failed": 0, "unresolved": 0},
        {
            "status": "complete",
            "scope_total": 2,
            "checked": 1,
            "failed": 0,
            "unresolved": 0,
            "open_questions": [],
        },
        {
            "status": "partial",
            "scope_total": 1,
            "checked": 0,
            "failed": 0,
            "unresolved": 1,
            "open_questions": ["   "],
        },
    ],
)
def test_ctr_024_coverage_helper_rejects_empty_malformed_and_wrong_types(
    invalid_coverage: object,
) -> None:
    assert _coverage_accounting_errors(invalid_coverage)


@pytest.mark.parametrize("valid_budget", [_budget(), _budget(exhausted=True)])
def test_ctr_024_budget_helper_accepts_within_and_exactly_exhausted_limits(
    valid_budget: JsonObject,
) -> None:
    assert _budget_accounting_errors(valid_budget) == set()


@pytest.mark.parametrize(
    "invalid_budget",
    [
        None,
        "",
        [],
        {},
        {"limits": [], "usage": {}},
        {
            **_budget(),
            "status": "exhausted",
            "exhausted_dimensions": [],
        },
    ],
)
def test_ctr_024_budget_helper_rejects_empty_malformed_and_wrong_types(
    invalid_budget: object,
) -> None:
    assert _budget_accounting_errors(invalid_budget)


def test_ctr_024_budget_helper_rejects_over_limit_and_false_exhaustion() -> None:
    over_limit = _budget()
    _nested(over_limit, "usage")["tool_calls"] = 41
    assert "tool_calls_over_limit" in _budget_accounting_errors(over_limit)

    false_exhaustion = _budget(exhausted=True)
    _nested(false_exhaustion, "usage")["tool_calls"] = 39
    assert "tool_calls_marked_exhausted_below_limit" in _budget_accounting_errors(false_exhaustion)


@pytest.mark.parametrize("invalid_artifacts", [None, "", {}, [], [None], [{}]])
def test_ctr_024_duplicate_artifact_helper_handles_empty_and_wrong_types(
    invalid_artifacts: object,
) -> None:
    assert _duplicate_artifact_ids(invalid_artifacts) == set()


def test_ctr_024_duplicate_artifact_helper_finds_selected_key_duplicates() -> None:
    first = _artifact("semantic_artifact", _SEMANTIC_ARTIFACT_ID)
    duplicate = _artifact("coverage", _SEMANTIC_ARTIFACT_ID)
    assert _duplicate_artifact_ids([first, duplicate]) == {_SEMANTIC_ARTIFACT_ID}


@pytest.mark.parametrize(
    ("artifacts", "artifact_id", "artifact_type"),
    [
        (None, _SEMANTIC_ARTIFACT_ID, "semantic_artifact"),
        ([], _SEMANTIC_ARTIFACT_ID, "semantic_artifact"),
        ([None, {}], _SEMANTIC_ARTIFACT_ID, "semantic_artifact"),
        ([_artifact("semantic_artifact", _SEMANTIC_ARTIFACT_ID)], "", "semantic_artifact"),
        ([_artifact("semantic_artifact", _SEMANTIC_ARTIFACT_ID)], None, "semantic_artifact"),
        ([_artifact("semantic_artifact", _SEMANTIC_ARTIFACT_ID)], _SEMANTIC_ARTIFACT_ID, ""),
        (
            [_artifact("semantic_artifact", _SEMANTIC_ARTIFACT_ID)],
            _SEMANTIC_ARTIFACT_ID,
            "coverage",
        ),
    ],
)
def test_ctr_024_artifact_reference_helper_rejects_empty_and_wrong_types(
    artifacts: object, artifact_id: object, artifact_type: object
) -> None:
    assert not _artifact_reference_exists(artifacts, artifact_id, artifact_type)


def test_ctr_024_artifact_reference_helper_resolves_exact_type_and_id() -> None:
    artifacts = [_artifact("semantic_artifact", _SEMANTIC_ARTIFACT_ID)]
    assert _artifact_reference_exists(artifacts, _SEMANTIC_ARTIFACT_ID, "semantic_artifact")


def test_ctr_024_registered_schema_exists() -> None:
    assert _SCHEMA_PATH.is_file(), (
        "CTR-024 requires contracts/schema/run_envelope.schema.json; "
        "schema creation belongs to T046"
    )


@pytest.mark.parametrize(
    ("state", "mode"),
    [
        ("planned", "live"),
        ("running", "synthetic"),
        ("partial", "capture"),
        ("incomplete", "replay"),
        ("failed", "capture"),
        ("checkpointing", "capture"),
        ("completed", "capture"),
    ],
)
def test_ctr_024_accepts_every_run_state_and_execution_mode(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    state: str,
    mode: str,
) -> None:
    _assert_accepted(
        run_envelope_schema,
        run_envelope_validator,
        _run_envelope(state=state, mode=mode),
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("run_id", ""),
        ("run_id", "not-a-uuid"),
        ("attempt_number", 0),
        ("attempt_number", -1),
        ("attempt_number", 1.5),
        ("attempt_number", True),
        ("config_hash", "abc123"),
        ("config_hash", "A" * 64),
        ("code_commit", "not-a-commit"),
    ],
)
def test_ctr_024_rejects_malformed_attempt_config_and_code_identity(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    field_name: str,
    invalid_value: object,
) -> None:
    valid = _run_envelope()
    invalid = deepcopy(valid)
    invalid[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    "missing_field",
    ["run_id", "attempt_number", "config_hash", "code_commit", "schema_version"],
)
def test_ctr_024_requires_attempt_config_code_and_schema_identity(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    missing_field: str,
) -> None:
    valid = _run_envelope()
    invalid = deepcopy(valid)
    del invalid[missing_field]
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


def test_ctr_024_retry_requires_distinct_predecessor_identity(
    run_envelope_schema: JsonObject, run_envelope_validator: _Validator
) -> None:
    valid = _run_envelope()
    valid["attempt_number"] = 2
    valid["predecessor_run_id"] = "40a41233-e819-4392-8923-fab7333fda8a"
    _assert_accepted(run_envelope_schema, run_envelope_validator, valid)

    missing = deepcopy(valid)
    missing["predecessor_run_id"] = None
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, missing
    )

    self_reference = deepcopy(valid)
    self_reference["predecessor_run_id"] = self_reference["run_id"]
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, self_reference
    )


@pytest.mark.parametrize("invalid_state", [None, "", "cancelled", "successful"])
def test_ctr_024_rejects_states_outside_the_accepted_state_machine(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    invalid_state: object,
) -> None:
    valid = _run_envelope()
    invalid = deepcopy(valid)
    _nested(invalid, "state")["state"] = invalid_state
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("mode", "required_field"),
    [
        ("capture", "capture_of"),
        ("replay", "replay_of"),
        ("replay", "network_egress"),
        ("replay", "exact_recording_lookup"),
        ("replay", "live_fallback"),
    ],
)
def test_ctr_024_capture_and_replay_require_mode_specific_lineage(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    mode: str,
    required_field: str,
) -> None:
    valid = _run_envelope(mode=mode)
    invalid = deepcopy(valid)
    del _nested(invalid, "execution")[required_field]
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


def test_ctr_024_replay_is_exact_network_denied_and_never_live_fallback(
    run_envelope_schema: JsonObject, run_envelope_validator: _Validator
) -> None:
    valid = _run_envelope(state="incomplete", mode="replay")
    for field_name, invalid_value in (
        ("network_egress", "allowed"),
        ("exact_recording_lookup", False),
        ("live_fallback", True),
    ):
        invalid = deepcopy(valid)
        _nested(invalid, "execution")[field_name] = invalid_value
        _assert_variant_rejected_for_its_change(
            run_envelope_schema, run_envelope_validator, valid, invalid
        )


def test_ctr_024_replay_run_identity_differs_from_replay_of_identity(
    run_envelope_schema: JsonObject, run_envelope_validator: _Validator
) -> None:
    valid = _run_envelope(state="incomplete", mode="replay")
    invalid = deepcopy(valid)
    _nested(invalid, "execution")["replay_of"] = invalid["run_id"]
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("container_name", "field_name"),
    [
        ("source_snapshot", "snapshot_id"),
        ("source_snapshot", "digest"),
        ("source", "recording_set_id"),
        ("source", "digest"),
        ("model", "recording_set_id"),
        ("model", "digest"),
    ],
)
def test_ctr_024_requires_source_snapshot_and_both_recording_set_identities(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    container_name: str,
    field_name: str,
) -> None:
    valid = _run_envelope()
    invalid = deepcopy(valid)
    if container_name == "source_snapshot":
        target = _nested(invalid, "source_snapshot")
    else:
        target = _nested(_nested(invalid, "recording_sets"), container_name)
    del target[field_name]
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("container_name", "field_name", "invalid_value"),
    [
        ("source_snapshot", "snapshot_id", "   "),
        ("source_snapshot", "digest", "not-a-digest"),
        ("source", "recording_set_id", ""),
        ("source", "recording_count", -1),
        ("source", "recording_count", 1.5),
        ("model", "recording_set_id", "   "),
        ("model", "digest", "A" * 64),
        ("model", "recording_count", True),
    ],
)
def test_ctr_024_rejects_malformed_snapshot_and_recording_set_values(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    container_name: str,
    field_name: str,
    invalid_value: object,
) -> None:
    valid = _run_envelope()
    invalid = deepcopy(valid)
    if container_name == "source_snapshot":
        target = _nested(invalid, "source_snapshot")
    else:
        target = _nested(_nested(invalid, "recording_sets"), container_name)
    target[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("projection_version", ""),
        ("projection_version", "v1"),
        ("canonicalization", "lossy-json"),
        ("digest_algorithm", "md5"),
        ("semantic_digest", "not-a-digest"),
        ("artifact_id", "not-a-uuid"),
    ],
)
def test_ctr_024_requires_exact_versioned_semantic_projection_identity(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    field_name: str,
    invalid_value: str,
) -> None:
    valid = _run_envelope()
    invalid = deepcopy(valid)
    _nested(invalid, "semantic_projection")[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    "volatile_field",
    [
        "run_id",
        "trace_id",
        "started_at",
        "finished_at",
        "provider_request_ids",
        "measured_cost_usd",
        "measured_latency_ms",
        "local_path",
        "checkpoint_id",
        "signature",
        "signing_key_id",
    ],
)
def test_ctr_024_semantic_projection_excludes_attempt_only_fields(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    volatile_field: str,
) -> None:
    valid = _run_envelope()
    invalid = deepcopy(valid)
    _nested(invalid, "semantic_projection")[volatile_field] = "volatile"
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("artifact_type", ""),
        ("artifact_type", "untyped_blob"),
        ("artifact_id", "not-a-uuid"),
        ("digest_algorithm", "md5"),
        ("digest", "not-a-digest"),
        ("digest", "A" * 64),
        ("size_bytes", -1),
        ("size_bytes", 1.5),
        ("size_bytes", True),
    ],
)
def test_ctr_024_rejects_malformed_artifact_references(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    field_name: str,
    invalid_value: object,
) -> None:
    valid = _run_envelope()
    invalid = deepcopy(valid)
    _artifacts(invalid)[0][field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


def test_ctr_024_requires_unique_resolving_artifact_references(
    run_envelope_schema: JsonObject, run_envelope_validator: _Validator
) -> None:
    assert run_envelope_schema.get("x-nodetrust-artifact-integrity") is True
    valid = _run_envelope()

    duplicate = deepcopy(valid)
    _artifacts(duplicate)[1]["artifact_id"] = _SEMANTIC_ARTIFACT_ID
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, duplicate
    )

    unresolved = deepcopy(valid)
    _nested(unresolved, "semantic_projection")["artifact_id"] = (
        "0bcab9fa-a816-49fa-8e18-b939dc75629f"
    )
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, unresolved
    )


def test_ctr_024_completed_requires_verified_recoverable_checkpoint(
    run_envelope_schema: JsonObject, run_envelope_validator: _Validator
) -> None:
    valid = _run_envelope(state="completed")
    verification = _nested(_nested(valid, "state"), "checkpoint_verification")
    boolean_preconditions = [
        field_name for field_name, value in verification.items() if isinstance(value, bool)
    ]
    assert boolean_preconditions

    for field_name in boolean_preconditions:
        false_verification = deepcopy(valid)
        _nested(_nested(false_verification, "state"), "checkpoint_verification")[field_name] = False
        _assert_variant_rejected_for_its_change(
            run_envelope_schema,
            run_envelope_validator,
            valid,
            false_verification,
        )

        missing_verification = deepcopy(valid)
        del _nested(_nested(missing_verification, "state"), "checkpoint_verification")[field_name]
        _assert_variant_rejected_for_its_change(
            run_envelope_schema,
            run_envelope_validator,
            valid,
            missing_verification,
        )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("checkpoint_id", "not-a-uuid"),
        ("recovery_manifest_artifact_id", "not-a-uuid"),
        ("verified_at", "yesterday"),
        ("failure_domain", "same_container_volume"),
    ],
)
def test_ctr_024_completed_rejects_unverified_recovery_identity(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    field_name: str,
    invalid_value: str,
) -> None:
    valid = _run_envelope(state="completed")
    invalid = deepcopy(valid)
    _nested(_nested(invalid, "state"), "checkpoint_verification")[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize("terminal_state", ["partial", "incomplete", "failed"])
def test_ctr_024_noncomplete_terminal_state_requires_typed_actionable_failure(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    terminal_state: str,
) -> None:
    valid = _run_envelope(state=terminal_state)

    excuse_string = deepcopy(valid)
    _nested(excuse_string, "state")["failures"] = ["it did not work"]
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, excuse_string
    )

    no_failure = deepcopy(valid)
    _nested(no_failure, "state")["failures"] = []
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, no_failure
    )


@pytest.mark.parametrize(
    "missing_field",
    [
        "category",
        "code",
        "stage",
        "detail",
        "retryable",
        "coverage_impact",
        "next_options",
    ],
)
def test_ctr_024_failure_requires_typed_diagnostic_and_next_options(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    missing_field: str,
) -> None:
    valid = _run_envelope(state="incomplete", mode="replay")
    invalid = deepcopy(valid)
    del _failures(invalid)[0][missing_field]
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("category", "excuse"),
        ("code", ""),
        ("code", "it failed somehow"),
        ("stage", "somewhere"),
        ("detail", ""),
        ("detail", "   "),
        ("retryable", "maybe"),
    ],
)
def test_ctr_024_failure_rejects_blank_or_untyped_diagnostics(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    field_name: str,
    invalid_value: object,
) -> None:
    valid = _run_envelope(state="incomplete", mode="replay")
    invalid = deepcopy(valid)
    _failures(invalid)[0][field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


def test_ctr_024_recording_miss_names_request_impact_and_authorized_capture(
    run_envelope_schema: JsonObject, run_envelope_validator: _Validator
) -> None:
    valid = _run_envelope(state="incomplete", mode="replay")

    for missing_field in ("missing_request_hash", "coverage_impact", "next_options"):
        invalid = deepcopy(valid)
        del _failures(invalid)[0][missing_field]
        _assert_variant_rejected_for_its_change(
            run_envelope_schema, run_envelope_validator, valid, invalid
        )

    fabricated_live_fallback = deepcopy(valid)
    options = _failures(fabricated_live_fallback)[0]["next_options"]
    assert isinstance(options, list) and isinstance(options[0], dict)
    options[0]["action"] = "retry"
    options[0]["requires_authorization"] = False
    _assert_variant_rejected_for_its_change(
        run_envelope_schema,
        run_envelope_validator,
        valid,
        fabricated_live_fallback,
    )


def test_ctr_024_declares_coverage_budget_and_temporal_invariants(
    run_envelope_schema: JsonObject,
) -> None:
    assert run_envelope_schema.get("x-nodetrust-coverage-accounting") is True
    assert run_envelope_schema.get("x-nodetrust-budget-accounting") is True
    declared = _declared_cross_field_constraints(run_envelope_schema)
    for constraint in _REQUIRED_CROSS_FIELD_CONSTRAINTS:
        assert constraint in declared


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("scope_total", 0),
        ("checked", -1),
        ("failed", 1.5),
        ("unresolved", True),
        ("status", "done_enough"),
        ("open_questions", ["   "]),
    ],
)
def test_ctr_024_rejects_malformed_coverage_accounting(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    field_name: str,
    invalid_value: object,
) -> None:
    valid = _run_envelope(state="partial")
    invalid = deepcopy(valid)
    _nested(invalid, "coverage")[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


def test_ctr_024_rejects_false_complete_or_unpartitioned_coverage(
    run_envelope_schema: JsonObject, run_envelope_validator: _Validator
) -> None:
    valid = _run_envelope(state="completed")

    false_complete = deepcopy(valid)
    _nested(false_complete, "coverage")["unresolved"] = 1
    _nested(false_complete, "coverage")["checked"] = 3
    _nested(false_complete, "coverage")["open_questions"] = ["One check remains."]
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, false_complete
    )

    unpartitioned = deepcopy(valid)
    _nested(unpartitioned, "coverage")["checked"] = 3
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, unpartitioned
    )


@pytest.mark.parametrize(
    ("state", "wrong_coverage_status"),
    [
        ("planned", "in_progress"),
        ("running", "partial"),
        ("partial", "incomplete"),
        ("incomplete", "partial"),
        ("failed", "partial"),
        ("checkpointing", "in_progress"),
        ("completed", "partial"),
    ],
)
def test_ctr_024_run_state_and_coverage_status_cannot_contradict(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    state: str,
    wrong_coverage_status: str,
) -> None:
    valid = _run_envelope(state=state)
    invalid = deepcopy(valid)
    invalid["coverage"] = _coverage(wrong_coverage_status)
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("container_name", "field_name", "invalid_value"),
    [
        ("limits", "max_tokens_in", 0),
        ("limits", "max_cost_usd", math.inf),
        ("limits", "max_tool_calls", True),
        ("limits", "max_tool_calls", 40.5),
        ("usage", "tokens_out", -1),
        ("usage", "tokens_out", 1.5),
        ("usage", "cost_usd", math.nan),
        ("usage", "wall_seconds", 301),
    ],
)
def test_ctr_024_rejects_unbounded_or_incoherent_budget_accounting(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    container_name: str,
    field_name: str,
    invalid_value: object,
) -> None:
    valid = _run_envelope()
    invalid = deepcopy(valid)
    _nested(_nested(invalid, "budget"), container_name)[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("state", "started_at", "finished_at", "recorded_to"),
    [
        ("planned", "2026-09-08T10:00:00Z", None, None),
        ("running", "2026-09-08T10:00:00Z", "2026-09-08T10:01:00Z", None),
        ("completed", None, "2026-09-08T10:05:00Z", "2026-09-08T10:05:00Z"),
        ("completed", "2026-09-08T10:00:00Z", None, "2026-09-08T10:05:00Z"),
        ("completed", "2026-09-08T10:00:00Z", "2026-09-08T10:05:00Z", None),
    ],
)
def test_ctr_024_state_requires_coherent_started_finished_and_recorded_times(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    state: str,
    started_at: object,
    finished_at: object,
    recorded_to: object,
) -> None:
    valid = _run_envelope(state=state)
    invalid = deepcopy(valid)
    invalid["started_at"] = started_at
    invalid["finished_at"] = finished_at
    invalid["recorded_to"] = recorded_to
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("started_at", "not-a-time"),
        ("finished_at", ""),
        ("recorded_from", "today"),
        ("recorded_to", "2026-09-08T10:05:00"),
    ],
)
def test_ctr_024_rejects_malformed_lifecycle_timestamps(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    field_name: str,
    invalid_value: str,
) -> None:
    valid = _run_envelope()
    invalid = deepcopy(valid)
    invalid[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("field_name", "earlier_value"),
    [
        ("finished_at", "2026-09-08T09:59:59Z"),
        ("recorded_to", "2026-09-08T09:59:58Z"),
    ],
)
def test_ctr_024_rejects_reversed_runtime_and_recorded_intervals(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    field_name: str,
    earlier_value: str,
) -> None:
    valid = _run_envelope()
    invalid = deepcopy(valid)
    invalid[field_name] = earlier_value
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("trace_id", ""),
        ("trace_id", "not-a-trace-id"),
        ("provider_request_ids", [""]),
        ("measured_cost_usd", -0.01),
        ("measured_cost_usd", math.inf),
        ("measured_latency_ms", -1),
        ("measured_latency_ms", 1.5),
        ("measured_latency_ms", True),
    ],
)
def test_ctr_024_rejects_malformed_attempt_only_telemetry(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    field_name: str,
    invalid_value: object,
) -> None:
    valid = _run_envelope()
    invalid = deepcopy(valid)
    _nested(invalid, "telemetry")[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("container_name", "extra_field"),
    [
        ("root", "excuse"),
        ("execution", "nearby_recording_allowed"),
        ("semantic_projection", "wall_duration_ms"),
        ("source_snapshot", "local_path"),
        ("recording_sets", "combined"),
        ("source", "response_bytes"),
        ("coverage", "coverage_guess"),
        ("budget", "unbounded_retry"),
        ("limits", "soft_limit"),
        ("usage", "estimated_cost"),
        ("artifact", "path"),
        ("telemetry", "semantic_digest"),
        ("state", "success_message"),
    ],
)
def test_ctr_024_closes_envelope_and_every_nested_object(
    run_envelope_schema: JsonObject,
    run_envelope_validator: _Validator,
    container_name: str,
    extra_field: str,
) -> None:
    valid = _run_envelope(state="incomplete", mode="replay")
    invalid = deepcopy(valid)
    if container_name == "root":
        invalid[extra_field] = "must-not-pass"
    elif container_name in {
        "execution",
        "semantic_projection",
        "source_snapshot",
        "recording_sets",
        "coverage",
        "budget",
        "telemetry",
        "state",
    }:
        _nested(invalid, container_name)[extra_field] = "must-not-pass"
    elif container_name in {"source", "model"}:
        _nested(_nested(invalid, "recording_sets"), container_name)[extra_field] = "must-not-pass"
    elif container_name in {"limits", "usage"}:
        _nested(_nested(invalid, "budget"), container_name)[extra_field] = "must-not-pass"
    else:
        _artifacts(invalid)[0][extra_field] = "must-not-pass"
    _assert_variant_rejected_for_its_change(
        run_envelope_schema, run_envelope_validator, valid, invalid
    )
