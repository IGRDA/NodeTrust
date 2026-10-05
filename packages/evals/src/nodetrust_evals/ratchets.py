"""Identity-closed, non-decreasing metric ratchets."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from ._errors import EvaluationContractError
from .change_metrics import MetricIdentity


class RatchetViolation(EvaluationContractError):
    """Raised when a threshold proposal weakens or changes a ratchet set."""


@dataclass(frozen=True, slots=True)
class MetricThreshold:
    """An exact rational minimum bound for one complete metric identity."""

    identity: MetricIdentity
    minimum: Fraction

    def __post_init__(self) -> None:
        if not isinstance(self.identity, MetricIdentity):
            raise EvaluationContractError("identity must be a MetricIdentity")
        if not isinstance(self.minimum, Fraction):
            raise EvaluationContractError("minimum must be an exact Fraction")
        if not Fraction(0, 1) <= self.minimum <= Fraction(1, 1):
            raise EvaluationContractError("minimum must be between zero and one")


def _by_identity(
    values: Sequence[MetricThreshold],
    *,
    collection_name: str,
) -> dict[MetricIdentity, MetricThreshold]:
    indexed: dict[MetricIdentity, MetricThreshold] = {}
    for value in values:
        if not isinstance(value, MetricThreshold):
            raise RatchetViolation(f"{collection_name} must contain MetricThreshold values")
        if value.identity in indexed:
            raise RatchetViolation(
                f"duplicate metric identity in {collection_name}: {value.identity.metric_name}"
            )
        indexed[value.identity] = value
    return indexed


def advance_metric_ratchets(
    *,
    current: Sequence[MetricThreshold],
    proposed: Sequence[MetricThreshold],
) -> tuple[MetricThreshold, ...]:
    """Accept an exact-identity threshold set only when no minimum regresses."""

    current_by_identity = _by_identity(current, collection_name="current")
    proposed_by_identity = _by_identity(proposed, collection_name="proposed")
    current_identities = set(current_by_identity)
    proposed_identities = set(proposed_by_identity)
    if current_identities != proposed_identities:
        missing = current_identities - proposed_identities
        extra = proposed_identities - current_identities
        detail: list[str] = []
        if missing:
            detail.append("missing identity")
        if extra:
            detail.append("unexpected or mismatched identity")
        raise RatchetViolation("ratchet identity set differs: " + ", ".join(detail))

    for identity, old in current_by_identity.items():
        candidate = proposed_by_identity[identity]
        if candidate.minimum < old.minimum:
            raise RatchetViolation(
                f"metric threshold regressed for identity {identity.metric_name}"
            )

    return tuple(
        proposed_by_identity[identity]
        for identity in sorted(
            proposed_identities,
            key=lambda item: (
                item.metric_name,
                item.dataset_version,
                item.tier,
                item.quadrant,
            ),
        )
    )
