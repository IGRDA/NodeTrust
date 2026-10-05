"""Contract acceptance tests for CTR-039 runtime bindings.

These tests intentionally load the published JSON Schema instead of generated types so
the RED phase is a behavioural failure when the contract has not yet been published.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest
from hypothesis import given
from hypothesis import strategies as st
from jsonschema import Draft202012Validator, FormatChecker

_REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
_SCHEMA_PATH = _REPOSITORY_ROOT / "contracts/schema/runtime_binding.schema.json"
_SHA256 = "a" * 64


def _load_schema() -> dict[str, Any]:
    assert _SCHEMA_PATH.is_file(), (
        "CTR-039 runtime-binding schema is missing; publish the contract at "
        "contracts/schema/runtime_binding.schema.json"
    )
    schema = cast(
        dict[str, Any], json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    )
    Draft202012Validator.check_schema(schema)
    return schema


def _binding_validator() -> Draft202012Validator:
    return Draft202012Validator(_load_schema(), format_checker=FormatChecker())


def _outcome_validator() -> Draft202012Validator:
    schema = _load_schema()
    definitions = schema.get("$defs", {})
    assert "model_execution_outcome" in definitions, (
        "CTR-039 must publish $defs.model_execution_outcome"
    )
    outcome_schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": definitions,
        "$ref": "#/$defs/model_execution_outcome",
    }
    return Draft202012Validator(outcome_schema, format_checker=FormatChecker())


def _assert_valid(validator: Draft202012Validator, value: object) -> None:
    errors = sorted(validator.iter_errors(value), key=lambda error: list(error.path))
    assert not errors, "expected a valid CTR-039 document, got: " + "; ".join(
        error.message for error in errors
    )


def _assert_invalid(validator: Draft202012Validator, value: object) -> None:
    assert list(validator.iter_errors(value)), (
        "CTR-039 accepted a document that must fail closed"
    )


def _valid_binding() -> dict[str, Any]:
    return {
        "document_type": "runtime_binding",
        "schema_version": "1.0.0",
        "binding_id": _SHA256,
        "config_hash": "b" * 64,
        "role": "extractor",
        "provider": "OpenAI",
        "model": "subscription-small",
        "model_version": "2026-09-10",
        "transport": {
            "kind": "codex_cli",
            "executable": "/usr/local/bin/codex",
            "executable_version": "1.2.3",
            "structured_output_mode": "output_schema",
            "tool_policy": "forbid",
            "timeout_seconds": 120,
            "max_output_bytes": 131_072,
            "request_limit": 10,
            "token_limit": 20_000,
        },
        "fallback_policy": "forbid",
    }


def _valid_success_outcome() -> dict[str, Any]:
    return {
        "document_type": "model_execution_outcome",
        "schema_version": "1.0.0",
        "request_id": "96f2ed66-ded4-4f61-a874-89a5e7386ec3",
        "run_id": "79012eb9-6dc4-4169-b3e9-b21aeeefe583",
        "role": "extractor",
        "binding_id": _SHA256,
        "started_at": "2026-09-10T10:00:00Z",
        "finished_at": "2026-09-10T10:00:01Z",
        "success": {
            "response": {"claims": []},
            "provider_request_id": None,
            "usage": {"input_tokens": 10, "output_tokens": 4},
            "usage_unknown_reason": None,
        },
    }


def _valid_failure_outcome() -> dict[str, Any]:
    outcome = _valid_success_outcome()
    outcome.pop("success")
    outcome["failure"] = {
        "kind": "quota",
        "detail": "provider quota was exhausted; credential redacted",
    }
    return outcome


def test_runtime_binding_and_both_outcomes_have_valid_canonical_examples() -> None:
    _assert_valid(_binding_validator(), _valid_binding())
    _assert_valid(_outcome_validator(), _valid_success_outcome())
    _assert_valid(_outcome_validator(), _valid_failure_outcome())


@pytest.mark.parametrize(
    ("kind", "executable", "executable_version", "is_valid"),
    [
        ("litellm", None, None, True),
        ("litellm", "/usr/bin/model", "1.0", False),
        ("codex_cli", "/usr/bin/codex", "1.0", True),
        ("codex_cli", None, None, False),
        ("claude_cli", "/usr/bin/claude", "1.0", True),
        ("claude_cli", "/usr/bin/claude", None, False),
    ],
)
def test_transport_kind_controls_executable_identity(
    kind: str,
    executable: str | None,
    executable_version: str | None,
    is_valid: bool,
) -> None:
    binding = _valid_binding()
    binding["transport"].update(
        {
            "kind": kind,
            "executable": executable,
            "executable_version": executable_version,
        }
    )
    if is_valid:
        _assert_valid(_binding_validator(), binding)
    else:
        _assert_invalid(_binding_validator(), binding)


@given(
    field_and_value=st.sampled_from(
        [
            ("timeout_seconds", 0),
            ("timeout_seconds", 3601),
            ("max_output_bytes", 0),
            ("max_output_bytes", 10_485_761),
            ("request_limit", 0),
            ("request_limit", 101),
            ("token_limit", 0),
            ("token_limit", 1_000_001),
        ]
    )
)
def test_inv_110_rejects_execution_outside_its_fixed_bounds(
    field_and_value: tuple[str, int],
) -> None:
    field, value = field_and_value
    binding = _valid_binding()
    binding["transport"][field] = value
    _assert_invalid(_binding_validator(), binding)


@pytest.mark.parametrize(
    ("location", "field", "value"),
    [
        ("root", "fallback_policy", "allow"),
        ("root", "role", "researcher"),
        ("root", "config_hash", "not-a-sha256"),
        ("transport", "tool_policy", "allow"),
        ("transport", "structured_output_mode", "free_text"),
    ],
)
def test_runtime_binding_rejects_fallback_tools_and_unfixed_identity(
    location: str, field: str, value: object
) -> None:
    binding = _valid_binding()
    target = binding if location == "root" else binding["transport"]
    target[field] = value
    _assert_invalid(_binding_validator(), binding)


@pytest.mark.parametrize("location", ["root", "transport"])
def test_runtime_binding_objects_are_closed(location: str) -> None:
    binding = _valid_binding()
    target = binding if location == "root" else binding["transport"]
    target["credential"] = "must-never-be-accepted"
    _assert_invalid(_binding_validator(), binding)


def test_model_execution_outcome_requires_exactly_one_terminal_branch() -> None:
    neither = _valid_success_outcome()
    neither.pop("success")

    both = _valid_success_outcome()
    both["failure"] = {"kind": "timeout", "detail": "deadline exceeded"}

    _assert_invalid(_outcome_validator(), neither)
    _assert_invalid(_outcome_validator(), both)


@pytest.mark.parametrize(
    ("branch", "extra_field"),
    [
        (None, "credential"),
        ("success", "tool_calls"),
        ("failure", "raw_provider_error"),
    ],
)
def test_model_execution_outcome_objects_are_closed(
    branch: str | None, extra_field: str
) -> None:
    outcome = (
        _valid_success_outcome() if branch != "failure" else _valid_failure_outcome()
    )
    target = outcome if branch is None else outcome[branch]
    target[extra_field] = "hostile or secret-bearing material"
    _assert_invalid(_outcome_validator(), outcome)


@pytest.mark.parametrize(
    "failure_kind",
    [
        "unavailable",
        "unauthenticated",
        "quota",
        "timeout",
        "malformed",
        "tool_event",
        "provider_error",
        "policy_violation",
    ],
)
def test_every_typed_failure_kind_is_representable(failure_kind: str) -> None:
    outcome = _valid_failure_outcome()
    outcome["failure"]["kind"] = failure_kind
    _assert_valid(_outcome_validator(), outcome)


def test_unknown_failure_kind_and_blank_detail_are_rejected() -> None:
    unknown = _valid_failure_outcome()
    unknown["failure"]["kind"] = "retry_elsewhere"
    blank = _valid_failure_outcome()
    blank["failure"]["detail"] = "   "

    _assert_invalid(_outcome_validator(), unknown)
    _assert_invalid(_outcome_validator(), blank)
