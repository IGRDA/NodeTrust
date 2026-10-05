"""Contract acceptance tests for CTR-040 richness reports."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from jsonschema import Draft202012Validator, FormatChecker

_REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
_SCHEMA_PATH = _REPOSITORY_ROOT / "contracts/schema/richness_report.schema.json"


def _validator() -> Draft202012Validator:
    assert _SCHEMA_PATH.is_file(), (
        "CTR-040 richness-report schema is missing; publish the contract at "
        "contracts/schema/richness_report.schema.json"
    )
    schema = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _assert_valid(value: object) -> None:
    errors = sorted(_validator().iter_errors(value), key=lambda error: list(error.path))
    assert not errors, "expected a valid CTR-040 document, got: " + "; ".join(
        error.message for error in errors
    )


def _assert_invalid(value: object) -> None:
    assert list(_validator().iter_errors(value)), (
        "CTR-040 accepted a report that must fail closed"
    )


def _valid_report() -> dict[str, Any]:
    return {
        "document_type": "richness_report",
        "schema_version": "1.0.0",
        "report_id": "46d95073-cec8-4bf2-aa47-5d39095ed570",
        "snapshot_id": "snapshot-2026-09-10",
        "dataset_version": "gleif-edgar-ofac-v2",
        "config_hash": "c" * 64,
        "generated_at": "2026-09-10T11:00:00Z",
        "metrics": [
            {
                "name": "evidence_presence_rate",
                "value": 1.0,
                "unit": "ratio",
                "tier": "T0",
                "quadrant": "②",
                "dimensions": {
                    "source": "all",
                    "jurisdiction": "all",
                },
            }
        ],
        "violations": [
            {
                "invariant_id": "INV-033",
                "count": 0,
                "references": [],
            }
        ],
        "ratchet_comparison": {
            "prior_report_id": "cf252694-3466-4bf5-b9cf-265dafb9e69a",
            "changes": [
                {
                    "metric_name": "evidence_presence_rate",
                    "direction": "equal",
                }
            ],
        },
    }


def test_canonical_multidimensional_report_is_valid() -> None:
    _assert_valid(_valid_report())


def test_first_report_can_explicitly_have_no_ratchet_comparison() -> None:
    report = _valid_report()
    report["ratchet_comparison"] = None
    _assert_valid(report)


@given(forbidden_name=st.sampled_from(["composite", "composite_score", "score", "grade"]))
def test_inv_112_forbids_composite_or_grade_fields(forbidden_name: str) -> None:
    report = _valid_report()
    report[forbidden_name] = 0.99
    _assert_invalid(report)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tier", "T1"),
        ("tier", "0"),
        ("quadrant", "2"),
        ("quadrant", "①"),
    ],
)
def test_every_richness_metric_is_explicitly_t0_quadrant_two(
    field: str, value: str
) -> None:
    report = _valid_report()
    report["metrics"][0][field] = value
    _assert_invalid(report)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("snapshot_id", "   "),
        ("dataset_version", ""),
        ("config_hash", "not-a-sha256"),
        ("metrics", []),
    ],
)
def test_report_rejects_missing_identity_or_an_empty_measurement_set(
    field: str, value: object
) -> None:
    report = _valid_report()
    report[field] = value
    _assert_invalid(report)


@pytest.mark.parametrize(
    ("location", "field"),
    [
        ("root", "claim_of_correctness"),
        ("metric", "weight"),
        ("violation", "detail"),
        ("ratchet", "passed"),
        ("change", "threshold"),
    ],
)
def test_every_declared_richness_shape_is_closed(location: str, field: str) -> None:
    report = _valid_report()
    targets = {
        "root": report,
        "metric": report["metrics"][0],
        "violation": report["violations"][0],
        "ratchet": report["ratchet_comparison"],
        "change": report["ratchet_comparison"]["changes"][0],
    }
    targets[location][field] = "must not be accepted"
    _assert_invalid(report)


def test_dimension_values_must_be_strings() -> None:
    report = _valid_report()
    report["metrics"][0]["dimensions"]["jurisdiction"] = ["US", "GB"]
    _assert_invalid(report)


@pytest.mark.parametrize("bad_id", ["033", "INV-33", "INV-0033", "inv-033"])
def test_violation_references_only_registered_invariant_identifiers(bad_id: str) -> None:
    report = _valid_report()
    report["violations"][0]["invariant_id"] = bad_id
    _assert_invalid(report)


def test_violation_counts_cannot_be_negative() -> None:
    report = _valid_report()
    report["violations"][0]["count"] = -1
    _assert_invalid(report)


@pytest.mark.parametrize(
    "direction", ["higher", "lower", "equal", "not_comparable"]
)
def test_each_honest_ratchet_direction_is_representable(direction: str) -> None:
    report = _valid_report()
    report["ratchet_comparison"]["changes"][0]["direction"] = direction
    _assert_valid(report)


def test_unknown_ratchet_direction_is_rejected() -> None:
    report = _valid_report()
    report["ratchet_comparison"]["changes"][0]["direction"] = "improved"
    _assert_invalid(report)
