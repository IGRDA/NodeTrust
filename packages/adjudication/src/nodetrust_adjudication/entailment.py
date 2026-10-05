"""Public, deterministic assessment of judged evidence without committing facts."""

from __future__ import annotations

from collections.abc import Sequence

from .authority import has_predicate_authority
from .entailment_types import EvidenceAssessment, EvidenceItem
from .errors import AdjudicationError
from .independence import independent_group_count
from .policy import EvidencePolicy


def evaluate_evidence(
    policy: EvidencePolicy,
    items: Sequence[EvidenceItem],
) -> EvidenceAssessment:
    """Accept only independently corroborated, authoritative full entailments.

    The function makes no fact decision and has no capability to commit.  It reduces
    recorded provenance to the fail-closed evidence bar the Adjudicator consumes.
    """
    if not isinstance(policy, EvidencePolicy):
        raise TypeError("policy must be an EvidencePolicy")
    if isinstance(items, (str, bytes, bytearray)):
        raise TypeError("items must be an evidence sequence")
    records = tuple(items)
    if not all(isinstance(item, EvidenceItem) for item in records):
        raise TypeError("items must contain EvidenceItem values")
    if any(
        item.extractor_provider.casefold() == item.judge_provider.casefold()
        for item in records
    ):
        raise AdjudicationError("judge-provider-independence-violation")

    entailed = tuple(item for item in records if item.verdict == "entailed")
    group_count = independent_group_count(entailed)
    authoritative = has_predicate_authority(policy, entailed)
    if not authoritative:
        return EvidenceAssessment(
            disposition="abstain",
            independent_group_count=group_count,
            authoritative=False,
            reason="insufficient_predicate_authority",
        )
    if group_count < policy.minimum_creation_independence_groups:
        return EvidenceAssessment(
            disposition="abstain",
            independent_group_count=group_count,
            authoritative=True,
            reason="insufficient_independent_groups",
        )
    return EvidenceAssessment(
        disposition="accept",
        independent_group_count=group_count,
        authoritative=True,
        reason=None,
    )
