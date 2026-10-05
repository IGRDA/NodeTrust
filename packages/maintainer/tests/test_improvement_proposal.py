"""T058: deterministic single-owner proposal policy and forbidden content (PRO-003)."""

from __future__ import annotations

from datetime import UTC, datetime

import nodetrust_contracts
import pytest
from nodetrust_maintainer import ForbiddenProposalTarget, create_proposal

_RUN_ID = "11111111-1111-4111-8111-111111111111"
_CREATED_AT = datetime(2026, 9, 16, 12, 0, 0, tzinfo=UTC)


def _proposal(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "run_id": _RUN_ID,
        "diagnostic_model": {"provider": "anthropic", "model": "claude-haiku-4-5", "version": "1"},
        "evidence_references": ["trace:22222222-2222-4222-8222-222222222222"],
        "owner_package": "packages/sources",
        "change_key": "FR-201",
        "acceptance_scenario": "A retained DEF 14A director table with an Occupation-only header is parsed.",
        "expected_benefit": "Recovers director candidates the current header match silently drops.",
        "created_at": _CREATED_AT,
    }
    fields.update(overrides)
    return create_proposal(**fields)  # type: ignore[arg-type]


def test_a_valid_diagnosis_produces_one_ctr_041_valid_inert_proposed_proposal() -> None:
    proposal = _proposal()

    nodetrust_contracts.ImprovementProposal.model_validate(proposal)
    assert proposal["state"] == "proposed"
    assert proposal["owner_package"] == "packages/sources"


def test_the_same_run_and_target_always_yields_the_same_proposal_id() -> None:
    first = _proposal()
    second = _proposal()

    assert first["proposal_id"] == second["proposal_id"]


def test_a_different_target_for_the_same_run_yields_a_different_proposal_id() -> None:
    first = _proposal(owner_package="packages/sources")
    second = _proposal(owner_package="packages/resolution", change_key="FR-202")

    assert first["proposal_id"] != second["proposal_id"]


def test_proposing_against_the_evaluator_package_is_refused() -> None:
    with pytest.raises(ForbiddenProposalTarget):
        _proposal(owner_package="packages/evals")


def test_proposing_an_eval_spec_target_is_refused() -> None:
    with pytest.raises(ForbiddenProposalTarget):
        _proposal(change_key="EVAL-002")


def test_a_proposal_with_no_cited_evidence_is_refused() -> None:
    with pytest.raises(ValueError, match="evidence"):
        _proposal(evidence_references=[])


def test_the_proposal_never_carries_a_state_other_than_proposed() -> None:
    proposal = _proposal()

    assert "accepted_for_review" != proposal["state"]
    assert "rejected" != proposal["state"]
    assert "expired" != proposal["state"]
