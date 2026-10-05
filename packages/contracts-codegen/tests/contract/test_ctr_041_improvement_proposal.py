"""Contract acceptance tests for CTR-041 non-executable improvement proposals."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from jsonschema import Draft202012Validator, FormatChecker

_REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
_SCHEMA_PATH = _REPOSITORY_ROOT / "contracts/schema/improvement_proposal.schema.json"


def _validator() -> Draft202012Validator:
    assert _SCHEMA_PATH.is_file(), (
        "CTR-041 improvement-proposal schema is missing; publish the contract at "
        "contracts/schema/improvement_proposal.schema.json"
    )
    schema = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _assert_valid(value: object) -> None:
    errors = sorted(_validator().iter_errors(value), key=lambda error: list(error.path))
    assert not errors, "expected a valid CTR-041 document, got: " + "; ".join(
        error.message for error in errors
    )


def _assert_invalid(value: object) -> None:
    assert list(_validator().iter_errors(value)), (
        "CTR-041 accepted a proposal that must fail closed"
    )


def _valid_proposal() -> dict[str, Any]:
    return {
        "document_type": "improvement_proposal",
        "schema_version": "1.0.0",
        "proposal_id": "09283161-3f7a-4917-9a17-d603b561d81e",
        "run_id": "f54dfb43-d1bf-4e13-821d-dc3b879a9e74",
        "created_at": "2026-09-10T12:00:00Z",
        "diagnostic_model": {
            "provider": "Anthropic",
            "model": "subscription-small",
            "version": "2026-09-10",
        },
        "evidence_references": ["trace:run/f54dfb43/span/17"],
        "owner_package": "packages/maintainer",
        "change_key": "OPS-012",
        "acceptance_scenario": "A quota failure yields one explicit failed target outcome.",
        "expected_benefit": "No due target disappears when a provider quota is exhausted.",
        "state": "proposed",
    }


def test_canonical_non_executable_proposal_is_valid() -> None:
    _assert_valid(_valid_proposal())


@given(
    forbidden_field=st.sampled_from(
        [
            "patch",
            "diff",
            "code",
            "command",
            "credential",
            "gold_label",
            "promotion",
            "promotion_threshold",
        ]
    )
)
def test_inv_113_forbids_mutation_and_protected_state_fields(
    forbidden_field: str,
) -> None:
    proposal = _valid_proposal()
    proposal[forbidden_field] = "hostile payload"
    _assert_invalid(proposal)


def test_diagnostic_model_shape_is_closed() -> None:
    proposal = _valid_proposal()
    proposal["diagnostic_model"]["credential"] = "secret"
    _assert_invalid(proposal)


@pytest.mark.parametrize(
    "owner",
    [
        "maintainer",
        "packages/maintainer/subpackage",
        "docs/maintainer",
        "packages/Maintainer",
        "../packages/maintainer",
    ],
)
def test_owner_is_one_concrete_package_or_app(owner: str) -> None:
    proposal = _valid_proposal()
    proposal["owner_package"] = owner
    _assert_invalid(proposal)


@pytest.mark.parametrize("change_key", ["", "   ", "\t"])
def test_change_key_cannot_be_blank(change_key: str) -> None:
    proposal = _valid_proposal()
    proposal["change_key"] = change_key
    _assert_invalid(proposal)


@pytest.mark.parametrize(
    "state", ["proposed", "accepted_for_review", "rejected", "expired"]
)
def test_each_review_state_is_representable(state: str) -> None:
    proposal = _valid_proposal()
    proposal["state"] = state
    _assert_valid(proposal)


def test_executable_or_automatic_states_are_rejected() -> None:
    for state in ("approved", "executing", "applied", "merged"):
        proposal = _valid_proposal()
        proposal["state"] = state
        _assert_invalid(proposal)


def test_evidence_references_are_nonempty_and_unique() -> None:
    empty = _valid_proposal()
    empty["evidence_references"] = []

    duplicate = _valid_proposal()
    duplicate["evidence_references"] = ["trace:span/1", "trace:span/1"]

    _assert_invalid(empty)
    _assert_invalid(duplicate)


@pytest.mark.parametrize(
    "field",
    [
        "acceptance_scenario",
        "expected_benefit",
    ],
)
def test_proposal_intent_fields_cannot_be_blank(field: str) -> None:
    proposal = _valid_proposal()
    proposal[field] = "   "
    _assert_invalid(proposal)
