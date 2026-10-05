"""Pure accepted-fact ASK assembly (DOM-007)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date

_LEGAL_ADVICE_MARKERS = ("legal advice", "must comply", " is legal", " is illegal")


def ask(
    *, question: str, facts: Sequence[Mapping[str, object]], as_of: str
) -> dict[str, object]:
    """Answer only with active accepted facts, or explicitly abstain.

    The question is intentionally not used to synthesize any additional proposition. The
    returned text comes only from a retained assertion, and every assertion carries its
    accepted fact and closed citation-chain identity.
    """

    if not isinstance(question, str) or not question.strip():
        raise ValueError("ASK question must be nonblank")
    as_of_date = _as_of_date(as_of)
    assertions: list[dict[str, str]] = []
    citations: list[str] = []
    for fact in facts:
        item = _active_assertion(fact, as_of_date)
        if item is None:
            continue
        assertions.append(item)
        if item["citation_chain_id"] not in citations:
            citations.append(item["citation_chain_id"])
    if assertions:
        return {
            "outcome": "answered",
            "assertions": assertions,
            "citations": citations,
            "as_of": as_of,
        }
    return {
        "outcome": "abstain",
        "assertions": [],
        "citations": [],
        "missing_knowledge": ["No active accepted fact supports this question at the requested time."],
        "follow_ups": ["Request targeted research for an evidence-backed answer."],
        "as_of": as_of,
    }


def _active_assertion(fact: Mapping[str, object], as_of: date) -> dict[str, str] | None:
    if fact.get("status") != "accepted":
        return None
    fact_id, assertion, citation = (
        fact.get("fact_id"),
        fact.get("assertion"),
        fact.get("citation_chain_id"),
    )
    if (
        not isinstance(fact_id, str)
        or not fact_id
        or not isinstance(assertion, str)
        or not assertion
        or not isinstance(citation, str)
        or not citation
    ):
        return None
    assertion_lower = assertion.casefold()
    if any(marker in assertion_lower for marker in _LEGAL_ADVICE_MARKERS):
        return None
    valid_from = _optional_date(fact.get("valid_from"), field="valid_from")
    valid_to = _optional_date(fact.get("valid_to"), field="valid_to")
    if (valid_from is not None and valid_from > as_of) or (valid_to is not None and valid_to < as_of):
        return None
    return {"text": assertion, "fact_id": fact_id, "citation_chain_id": citation}


def _as_of_date(value: str) -> date:
    try:
        return date.fromisoformat(value[:10])
    except (TypeError, ValueError) as error:
        raise ValueError("ASK as_of must start with an ISO date") from error


def _optional_date(value: object, *, field: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO date or null")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO date or null") from error
