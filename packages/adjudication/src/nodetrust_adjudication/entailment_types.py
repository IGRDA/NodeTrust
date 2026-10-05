"""Value objects crossing the M3 evidence-policy boundary."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

_VERDICTS = frozenset({"entailed", "not_entailed", "partially_entailed"})


def _nonblank(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-blank string")
    return value


@dataclass(frozen=True, slots=True)
class EvidenceItem:
    """One judged evidence span with recorded provenance and authority metadata."""

    source_id: str
    predicate: str
    independence_group: str
    authority_rank: int
    extractor_provider: str
    judge_provider: str
    verdict: str

    def __post_init__(self) -> None:
        for field_name in (
            "source_id",
            "predicate",
            "independence_group",
            "extractor_provider",
            "judge_provider",
        ):
            _nonblank(getattr(self, field_name), field_name)
        if isinstance(self.authority_rank, bool) or self.authority_rank <= 0:
            raise ValueError("authority_rank must be a positive integer")
        if self.verdict not in _VERDICTS:
            raise ValueError("verdict must be an entailment verdict")


@dataclass(frozen=True, slots=True)
class EvidenceAssessment:
    """A deterministic, non-committing evidence-policy outcome."""

    disposition: Literal["accept", "abstain"]
    independent_group_count: int
    authoritative: bool
    reason: str | None

    def __post_init__(self) -> None:
        if self.independent_group_count < 0:
            raise ValueError("independent_group_count must be non-negative")
        if self.disposition == "accept" and self.reason is not None:
            raise ValueError("accepted evidence has no abstention reason")
        if self.disposition == "abstain" and not self.reason:
            raise ValueError("abstained evidence requires a reason")
