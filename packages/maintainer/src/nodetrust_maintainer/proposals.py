"""Evidence-linked maintenance proposals cannot mutate code or evaluation ground truth."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from uuid import NAMESPACE_URL, UUID, uuid5

_FORBIDDEN_OWNER_PACKAGES = frozenset(
    {
        "packages/evals",
    }
)
_PROTECTED_TARGET_PREFIXES = (
    "EVAL-",
)


class ForbiddenProposalTarget(Exception):
    """A maintenance diagnosis targeted protected evaluation logic."""

    def __init__(self, target: str) -> None:
        self.target = target
        super().__init__(f"{target} requires explicit human review")


def _proposal_id(*, run_id: str, owner_package: str, change_key: str) -> str:
    return str(
        uuid5(
            NAMESPACE_URL,
            f"nodetrust:improvement-proposal:{run_id}:{owner_package}:{change_key}",
        )
    )


def create_proposal(
    *,
    run_id: str,
    diagnostic_model: Mapping[str, str],
    evidence_references: Sequence[str],
    owner_package: str,
    change_key: str,
    acceptance_scenario: str,
    expected_benefit: str,
    created_at: datetime,
) -> dict[str, object]:
    """Return one CTR-041-valid, single-owner, inert proposal — or refuse a forbidden target."""

    if owner_package in _FORBIDDEN_OWNER_PACKAGES or any(
        change_key.startswith(prefix) for prefix in _PROTECTED_TARGET_PREFIXES
    ):
        raise ForbiddenProposalTarget(owner_package)
    if not evidence_references:
        raise ValueError("a proposal must cite at least one piece of trace/failure evidence")

    return {
        "document_type": "improvement_proposal",
        "schema_version": "1.0.0",
        "proposal_id": _proposal_id(
            run_id=run_id,
            owner_package=owner_package,
            change_key=change_key,
        ),
        "run_id": str(UUID(run_id)),
        "created_at": created_at.isoformat(),
        "diagnostic_model": dict(diagnostic_model),
        "evidence_references": list(evidence_references),
        "owner_package": owner_package,
        "change_key": change_key,
        "acceptance_scenario": acceptance_scenario,
        "expected_benefit": expected_benefit,
        # The maintainer only ever proposes; acceptance, rejection and expiry are a human
        # reviewer's later decision recorded elsewhere, never written here.
        "state": "proposed",
    }


__all__ = ["ForbiddenProposalTarget", "create_proposal"]
