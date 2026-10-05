"""Contract tests for CTR-014 watch targets."""

from __future__ import annotations

import json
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
_SCHEMA_PATH = _REPOSITORY_ROOT / "contracts/schema/watch_target.schema.json"
_POLICY_HASH = "8a" * 32

_VALIDITY_ORDER = {
    "operation": "date_time_not_before",
    "left": "valid_to",
    "right": "valid_from",
    "when": "both_non_null",
}
_RECORDED_ORDER = {
    "operation": "date_time_not_before",
    "left": "recorded_to",
    "right": "recorded_from",
    "when": "both_non_null",
}
_QUARANTINE_SCHEDULE_ORDER = {
    "operation": "date_time_not_before",
    "left": "next_check_at",
    "right": "status.backoff_until",
    "when": "both_non_null",
}
_REQUIRED_CROSS_FIELD_CONSTRAINTS = (
    _VALIDITY_ORDER,
    _RECORDED_ORDER,
    _QUARANTINE_SCHEDULE_ORDER,
)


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
        return True
    if (
        re.fullmatch(
            r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})",
            value,
        )
        is None
    ):
        return False
    return _parse_rfc3339(value) is not None


def _load_schema() -> JsonObject:
    if not _SCHEMA_PATH.is_file():
        pytest.skip("CTR-014 schema creation is the T036 implementation step")
    try:
        document = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        pytest.fail(f"CTR-014 schema is not readable JSON: {error}", pytrace=False)
    assert isinstance(document, dict), "CTR-014 schema root must be a JSON object"
    return cast(JsonObject, document)


def _build_validator(schema: JsonObject) -> _Validator:
    jsonschema = import_module("jsonschema")
    validator_class = jsonschema.Draft202012Validator
    format_checker = jsonschema.FormatChecker()
    format_checker.checks("date-time")(_is_rfc3339_datetime)
    try:
        validator_class.check_schema(schema)
    except Exception as error:
        pytest.fail(f"CTR-014 must be valid Draft 2020-12 JSON Schema: {error}")
    return cast(
        _Validator,
        validator_class(schema, format_checker=format_checker),
    )


@pytest.fixture(scope="module")
def watch_target_schema() -> JsonObject:
    return _load_schema()


@pytest.fixture(scope="module")
def watch_target_validator(watch_target_schema: JsonObject) -> _Validator:
    return _build_validator(watch_target_schema)


def _target(kind: str) -> JsonObject:
    if kind == "portfolio":
        return {
            "kind": "portfolio",
            "portfolio_id": "3363a216-c6dd-42e8-8a5e-87bb04f609c7",
        }
    return {
        "kind": kind,
        "party_id": "bc199bd4-5fc4-4d1f-b220-885bfaa467a9",
    }


def _status(state: str) -> JsonObject:
    if state == "demoted":
        return {
            "state": "demoted",
            "reason": "three scheduled checks produced no useful evidence",
            "demoted_at": "2026-09-08T08:00:00Z",
        }
    if state == "quarantined":
        return {
            "state": "quarantined",
            "reason": "three consecutive source failures",
            "quarantined_at": "2026-09-08T08:00:00Z",
            "backoff_until": "2026-09-15T08:00:00Z",
        }
    if state == "ended":
        return {
            "state": "ended",
            "reason": "operator_deactivated",
        }
    return {"state": "active"}


def _watch_target(
    *,
    kind: str = "company",
    state: str = "active",
    verification_state: str = "never_checked",
) -> JsonObject:
    if verification_state == "verified":
        verification: JsonObject = {
            "state": "verified",
            "last_verified_at": "2026-09-08T07:00:00Z",
        }
    elif verification_state == "unknown":
        verification = {
            "state": "unknown",
            "reason": "legacy target imported without verification history",
        }
    else:
        verification = {
            "state": "never_checked",
            "reason": "not_yet_checked",
        }

    ended = state == "ended"
    return {
        "watch_target_id": "144b1e5a-e346-48ca-b866-3af98665ee76",
        "target": _target(kind),
        "predicate_scope": ["SANCTIONED_BY", "OWNS"],
        "source_policy": {
            "policy_id": "approved-public-sources-v4",
            "hash_algorithm": "sha256",
            "policy_hash": _POLICY_HASH,
        },
        "cadence_days": 7,
        "next_check_at": None if ended else "2026-09-15T08:00:00Z",
        "priority": {
            "rank": 80,
            "reason": "sanctions and ownership predicates are decision-relevant",
        },
        "yield_score": 0.0,
        "consecutive_empty": 0,
        "consecutive_failures": 0,
        "verification": verification,
        "status": _status(state),
        "valid_from": "2026-09-08T08:00:00Z",
        "valid_from_unknown_reason": None,
        "valid_to": "2026-09-16T08:00:00Z" if ended else None,
        "recorded_from": "2026-09-08T08:00:00Z",
        "recorded_to": None,
    }


def _nested(instance: JsonObject, field_name: str) -> JsonObject:
    value = instance[field_name]
    assert isinstance(value, dict)
    return cast(JsonObject, value)


def _resolve(instance: JsonObject, dotted_path: str) -> object:
    value: object = instance
    for part in dotted_path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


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
    declared = _declared_cross_field_constraints(schema)
    for constraint in _REQUIRED_CROSS_FIELD_CONSTRAINTS:
        if constraint not in declared:
            continue
        left = _resolve(instance, constraint["left"])
        right = _resolve(instance, constraint["right"])
        if isinstance(left, str) and isinstance(right, str):
            parsed_left = _parse_rfc3339(left)
            parsed_right = _parse_rfc3339(right)
            if parsed_left is None or parsed_right is None:
                continue
            out_of_order = parsed_left < parsed_right
            if out_of_order:
                errors.add(
                    (
                        (constraint["left"],),
                        "x-nodetrust-cross-field-constraints",
                        f"{constraint['left']} must not precede {constraint['right']}",
                    )
                )
    return errors


def _assert_accepted(schema: JsonObject, validator: _Validator, instance: JsonObject) -> None:
    errors = _contract_error_fingerprints(schema, validator, instance)
    assert not errors, "Expected valid CTR-014 watch target; errors were:\n" + "\n".join(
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
        "CTR-014-invalid variant introduced no contract error; baseline errors were "
        f"{sorted(baseline_errors)!r}"
    )


def test_ctr_014_registered_schema_exists() -> None:
    assert _SCHEMA_PATH.is_file(), (
        "CTR-014 requires contracts/schema/watch_target.schema.json; "
        "schema creation belongs to T036"
    )


@pytest.mark.parametrize(
    ("kind", "state", "verification_state"),
    [
        ("company", "active", "never_checked"),
        ("person", "demoted", "verified"),
        ("portfolio", "quarantined", "unknown"),
        ("company", "ended", "verified"),
    ],
)
def test_ctr_014_accepts_company_person_and_portfolio_watch_states(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    kind: str,
    state: str,
    verification_state: str,
) -> None:
    _assert_accepted(
        watch_target_schema,
        watch_target_validator,
        _watch_target(kind=kind, state=state, verification_state=verification_state),
    )


def test_ctr_014_requires_stable_watch_target_identity(
    watch_target_schema: JsonObject, watch_target_validator: _Validator
) -> None:
    valid = _watch_target()
    for invalid_id in ("", "not-a-uuid"):
        invalid = deepcopy(valid)
        invalid["watch_target_id"] = invalid_id
        _assert_variant_rejected_for_its_change(
            watch_target_schema, watch_target_validator, valid, invalid
        )

    missing = deepcopy(valid)
    del missing["watch_target_id"]
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, missing
    )


@pytest.mark.parametrize("kind", ["company", "person"])
def test_ctr_014_party_targets_require_only_a_party_reference(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    kind: str,
) -> None:
    valid = _watch_target(kind=kind)

    missing_reference = deepcopy(valid)
    del _nested(missing_reference, "target")["party_id"]
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, missing_reference
    )

    malformed_reference = deepcopy(valid)
    _nested(malformed_reference, "target")["party_id"] = "not-a-uuid"
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, malformed_reference
    )

    contradictory_reference = deepcopy(valid)
    _nested(contradictory_reference, "target")["portfolio_id"] = (
        "3363a216-c6dd-42e8-8a5e-87bb04f609c7"
    )
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, contradictory_reference
    )


def test_ctr_014_portfolio_target_requires_only_a_portfolio_reference(
    watch_target_schema: JsonObject, watch_target_validator: _Validator
) -> None:
    valid = _watch_target(kind="portfolio")

    missing_reference = deepcopy(valid)
    del _nested(missing_reference, "target")["portfolio_id"]
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, missing_reference
    )

    malformed_reference = deepcopy(valid)
    _nested(malformed_reference, "target")["portfolio_id"] = "not-a-uuid"
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, malformed_reference
    )

    contradictory_reference = deepcopy(valid)
    _nested(contradictory_reference, "target")["party_id"] = "bc199bd4-5fc4-4d1f-b220-885bfaa467a9"
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, contradictory_reference
    )


def test_ctr_014_rejects_unknown_target_kind(
    watch_target_schema: JsonObject, watch_target_validator: _Validator
) -> None:
    valid = _watch_target()
    invalid = deepcopy(valid)
    _nested(invalid, "target")["kind"] = "website"
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize(
    "invalid_scope",
    [[], [""], ["   "], ["owns"], ["OWNS", "OWNS"], [1]],
)
def test_ctr_014_requires_explicit_nonempty_predicate_scope(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    invalid_scope: list[object],
) -> None:
    valid = _watch_target()
    invalid = deepcopy(valid)
    invalid["predicate_scope"] = invalid_scope
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize("missing_field", ["policy_id", "hash_algorithm", "policy_hash"])
def test_ctr_014_requires_complete_source_policy_reference_and_hash(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    missing_field: str,
) -> None:
    valid = _watch_target()
    invalid = deepcopy(valid)
    del _nested(invalid, "source_policy")[missing_field]
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("policy_id", ""),
        ("policy_id", "   "),
        ("hash_algorithm", "md5"),
        ("policy_hash", "abc123"),
        ("policy_hash", "A" * 64),
    ],
)
def test_ctr_014_rejects_blank_or_malformed_source_policy_identity(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    field_name: str,
    invalid_value: str,
) -> None:
    valid = _watch_target()
    invalid = deepcopy(valid)
    _nested(invalid, "source_policy")[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize("cadence_days", [0, -1, 91, 1.5, True])
def test_ctr_014_cadence_is_a_positive_bounded_whole_day_count(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    cadence_days: object,
) -> None:
    valid = _watch_target()
    invalid = deepcopy(valid)
    invalid["cadence_days"] = cadence_days
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize("cadence_days", [1, 90])
def test_ctr_014_accepts_freshness_policy_cadence_boundaries(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    cadence_days: int,
) -> None:
    target = _watch_target()
    target["cadence_days"] = cadence_days
    _assert_accepted(watch_target_schema, watch_target_validator, target)


@pytest.mark.parametrize("invalid_next_check", [None, "", "tomorrow"])
def test_ctr_014_live_target_requires_a_scheduled_next_check(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    invalid_next_check: object,
) -> None:
    valid = _watch_target()
    invalid = deepcopy(valid)
    invalid["next_check_at"] = invalid_next_check
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


def test_ctr_014_ended_target_forbids_a_next_check(
    watch_target_schema: JsonObject, watch_target_validator: _Validator
) -> None:
    valid = _watch_target(state="ended")
    invalid = deepcopy(valid)
    invalid["next_check_at"] = "2026-09-17T08:00:00Z"
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


def test_ctr_014_declares_temporal_order_constraints(
    watch_target_schema: JsonObject,
) -> None:
    declared = _declared_cross_field_constraints(watch_target_schema)
    for constraint in _REQUIRED_CROSS_FIELD_CONSTRAINTS:
        assert constraint in declared


def test_ctr_014_quarantine_next_check_respects_backoff(
    watch_target_schema: JsonObject, watch_target_validator: _Validator
) -> None:
    valid = _watch_target(state="quarantined")
    invalid = deepcopy(valid)
    invalid["next_check_at"] = "2026-09-14T08:00:00Z"
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize("invalid_rank", [-1, 1.5, True])
def test_ctr_014_priority_has_a_deterministic_nonnegative_whole_rank(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    invalid_rank: object,
) -> None:
    valid = _watch_target()
    invalid = deepcopy(valid)
    _nested(invalid, "priority")["rank"] = invalid_rank
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize("invalid_reason", ["", "   "])
def test_ctr_014_priority_requires_an_actionable_reason(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    invalid_reason: str,
) -> None:
    valid = _watch_target()
    invalid = deepcopy(valid)
    _nested(invalid, "priority")["reason"] = invalid_reason
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("state", "required_field"),
    [
        ("demoted", "reason"),
        ("demoted", "demoted_at"),
        ("quarantined", "reason"),
        ("quarantined", "quarantined_at"),
        ("quarantined", "backoff_until"),
        ("ended", "reason"),
    ],
)
def test_ctr_014_dispositions_require_their_specific_evidence(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    state: str,
    required_field: str,
) -> None:
    valid = _watch_target(state=state)
    invalid = deepcopy(valid)
    del _nested(invalid, "status")[required_field]
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize("state", ["demoted", "quarantined"])
@pytest.mark.parametrize("invalid_reason", ["", "   "])
def test_ctr_014_demoted_and_quarantined_reasons_are_nonempty(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    state: str,
    invalid_reason: str,
) -> None:
    valid = _watch_target(state=state)
    invalid = deepcopy(valid)
    _nested(invalid, "status")["reason"] = invalid_reason
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize("absence_reason", ["absence", "empty_results", "source_404"])
def test_ctr_014_absence_never_ends_a_watch_target(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    absence_reason: str,
) -> None:
    valid = _watch_target(state="ended")
    invalid = deepcopy(valid)
    _nested(invalid, "status")["reason"] = absence_reason
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize("live_state", ["active", "demoted", "quarantined"])
def test_ctr_014_live_state_has_an_open_validity_interval(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    live_state: str,
) -> None:
    valid = _watch_target(state=live_state)
    invalid = deepcopy(valid)
    invalid["valid_to"] = "2026-09-16T08:00:00Z"
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize("invalid_valid_to", [None, "", "next week"])
def test_ctr_014_ended_state_requires_a_known_validity_end(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    invalid_valid_to: object,
) -> None:
    valid = _watch_target(state="ended")
    invalid = deepcopy(valid)
    invalid["valid_to"] = invalid_valid_to
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


def test_ctr_014_rejects_reversed_validity_interval(
    watch_target_schema: JsonObject, watch_target_validator: _Validator
) -> None:
    valid = _watch_target(state="ended")
    invalid = deepcopy(valid)
    invalid["valid_to"] = "2026-09-07T08:00:00Z"
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


def test_ctr_014_unknown_validity_start_requires_a_reason(
    watch_target_schema: JsonObject, watch_target_validator: _Validator
) -> None:
    valid = _watch_target()
    valid["valid_from"] = None
    valid["valid_from_unknown_reason"] = "historical activation date unavailable"
    _assert_accepted(watch_target_schema, watch_target_validator, valid)

    for invalid_reason in (None, "", "   "):
        invalid = deepcopy(valid)
        invalid["valid_from_unknown_reason"] = invalid_reason
        _assert_variant_rejected_for_its_change(
            watch_target_schema, watch_target_validator, valid, invalid
        )


def test_ctr_014_known_validity_start_forbids_an_unknown_reason(
    watch_target_schema: JsonObject, watch_target_validator: _Validator
) -> None:
    valid = _watch_target()
    invalid = deepcopy(valid)
    invalid["valid_from_unknown_reason"] = "guessed from crawl time"
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("verification_state", "missing_field"),
    [
        ("never_checked", "reason"),
        ("verified", "last_verified_at"),
        ("unknown", "reason"),
    ],
)
def test_ctr_014_verification_states_require_explicit_information(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    verification_state: str,
    missing_field: str,
) -> None:
    valid = _watch_target(verification_state=verification_state)
    invalid = deepcopy(valid)
    del _nested(invalid, "verification")[missing_field]
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


def test_ctr_014_unknown_verification_reason_is_not_blank(
    watch_target_schema: JsonObject, watch_target_validator: _Validator
) -> None:
    valid = _watch_target(verification_state="unknown")
    for invalid_reason in ("", "   "):
        invalid = deepcopy(valid)
        _nested(invalid, "verification")["reason"] = invalid_reason
        _assert_variant_rejected_for_its_change(
            watch_target_schema, watch_target_validator, valid, invalid
        )


def test_ctr_014_rejects_reversed_recorded_interval(
    watch_target_schema: JsonObject, watch_target_validator: _Validator
) -> None:
    valid = _watch_target()
    valid["recorded_to"] = "2026-09-09T08:00:00Z"
    invalid = deepcopy(valid)
    invalid["recorded_to"] = "2026-09-07T08:00:00Z"
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("yield_score", -0.01),
        ("yield_score", "unknown"),
        ("consecutive_empty", -1),
        ("consecutive_empty", 1.5),
        ("consecutive_empty", True),
        ("consecutive_failures", -1),
        ("consecutive_failures", 1.5),
        ("consecutive_failures", False),
    ],
)
def test_ctr_014_yield_and_outcome_counters_are_nonnegative_numbers(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    field_name: str,
    invalid_value: object,
) -> None:
    valid = _watch_target()
    invalid = deepcopy(valid)
    invalid[field_name] = invalid_value
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )


@pytest.mark.parametrize(
    ("container_name", "extra_field"),
    [
        ("root", "created_at"),
        ("target", "display_name"),
        ("source_policy", "unhashed_policy_text"),
        ("priority", "label"),
        ("verification", "guessed_at"),
        ("status", "deleted_because_absent"),
    ],
)
def test_ctr_014_closes_root_and_nested_objects(
    watch_target_schema: JsonObject,
    watch_target_validator: _Validator,
    container_name: str,
    extra_field: str,
) -> None:
    valid = _watch_target(state="quarantined")
    invalid = deepcopy(valid)
    if container_name == "root":
        invalid[extra_field] = "must-not-pass"
    else:
        _nested(invalid, container_name)[extra_field] = "must-not-pass"
    _assert_variant_rejected_for_its_change(
        watch_target_schema, watch_target_validator, valid, invalid
    )
