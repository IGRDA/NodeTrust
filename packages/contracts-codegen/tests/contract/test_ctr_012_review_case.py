"""CTR-012: future-compatible ambiguity records without an MVP human-review dependency."""

from __future__ import annotations

from typing import Any

import nodetrust_contracts as contracts
import pytest
from pydantic import ValidationError


def _review_case_type() -> type[Any]:
    review_case = getattr(contracts, "ReviewCase", None)
    assert review_case is not None, "CTR-012 must generate and export ReviewCase"
    assert isinstance(review_case, type)
    return review_case


def _ambiguous_identity_case(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "review_case_id": "10000000-0000-4000-8000-000000000012",
        "schema_version": "1.0.0",
        "case_type": "ambiguous_identity",
        "status": "open",
        "subject_refs": ["20000000-0000-4000-8000-000000000001"],
        "candidate_refs": [
            "20000000-0000-4000-8000-000000000002",
            "20000000-0000-4000-8000-000000000003",
        ],
        "evidence_ids": ["30000000-0000-4000-8000-000000000001"],
        "reason": "Two registry records conflict on the legal name.",
        "created_at": "2026-09-09T12:00:00Z",
        "run_id": "40000000-0000-4000-8000-000000000001",
    }
    payload.update(overrides)
    return payload


def test_ambiguity_record_is_closed_and_needs_no_human_assignment_to_be_valid() -> None:
    """CTR-012 preserves ambiguity now while reserving machine resolution for later."""

    review_case_type = _review_case_type()
    record = review_case_type.model_validate(
        _ambiguous_identity_case(
            resolution_ref="50000000-0000-4000-8000-000000000001",
        ),
    )
    exported = record.model_dump(exclude_none=True)

    assert exported["case_type"] == "ambiguous_identity"
    assert exported["status"] == "open"
    assert exported["candidate_refs"] == [
        "20000000-0000-4000-8000-000000000002",
        "20000000-0000-4000-8000-000000000003",
    ]
    assert exported["evidence_ids"] == ["30000000-0000-4000-8000-000000000001"]
    assert exported["resolution_ref"] == "50000000-0000-4000-8000-000000000001"
    assert not {
        "assignment",
        "assignee",
        "human",
        "approval",
        "reviewer",
        "queue",
    }.intersection(exported)


@pytest.mark.parametrize(
    "human_dependency",
    ("assignment", "assignee", "human", "approval", "reviewer", "queue"),
)
def test_human_queue_and_approval_fields_are_forbidden(human_dependency: str) -> None:
    """ADR-0018: MVP records ambiguity but must never require human routing to proceed."""

    review_case_type = _review_case_type()

    with pytest.raises(ValidationError):
        review_case_type.model_validate(
            _ambiguous_identity_case(**{human_dependency: "human-reviewer"}),
        )


@pytest.mark.parametrize(
    ("field", "value"),
    (("candidate_refs", []), ("evidence_ids", [])),
)
def test_ambiguous_identity_requires_candidates_and_evidence_linkage(
    field: str,
    value: list[str],
) -> None:
    """A review record without machine-verifiable ambiguity context is not future-compatible."""

    review_case_type = _review_case_type()

    with pytest.raises(ValidationError):
        review_case_type.model_validate(_ambiguous_identity_case(**{field: value}))
