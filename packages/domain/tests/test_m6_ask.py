"""T199: DOM-007 ASK is a cited, temporal view over accepted graph facts only."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import nodetrust_domain as domain


def _ask() -> Any:
    ask = getattr(domain, "ask", None)
    assert callable(ask), "DOM-007 ASK must be exported from the public domain surface"
    return ask


def _fact(
    fact_id: str,
    *,
    status: str = "accepted",
    valid_from: str | None = "2020-01-01",
    valid_to: str | None = None,
    assertion: str = "Acme Holdings owns 60% of Target Co.",
    citation_chain_id: str = "citation-chain-1",
    trace: str | None = None,
    research_narrative: str | None = None,
) -> dict[str, object]:
    fact: dict[str, object] = {
        "fact_id": fact_id,
        "status": status,
        "valid_from": valid_from,
        "valid_to": valid_to,
        "assertion": assertion,
        "citation_chain_id": citation_chain_id,
    }
    if trace is not None:
        fact["trace"] = trace
    if research_narrative is not None:
        fact["research_narrative"] = research_narrative
    return fact


def _answer(question: str, facts: Sequence[Mapping[str, object]]) -> Mapping[str, object]:
    result = _ask()(question=question, facts=facts, as_of="2026-09-09")
    assert isinstance(result, Mapping)
    return result


def _items(answer: Mapping[str, object], field: str) -> list[object]:
    value = answer[field]
    assert isinstance(value, list)
    return value


def test_ask_uses_only_accepted_facts_and_cites_every_material_assertion() -> None:
    """DOM-007: ASK cannot surface proposed text, traces, or uncited narrative knowledge."""

    accepted = _fact(
        "fact-accepted",
        trace="The researcher secretly inferred another ownership chain.",
        research_narrative="Unaccepted analyst speculation must never be returned.",
    )
    rejected = _fact(
        "fact-rejected",
        status="rejected",
        assertion="Acme Holdings owns 100% of Target Co.",
        citation_chain_id="citation-chain-rejected",
    )

    answer = _answer("Who owns Target Co?", (accepted, rejected))

    assert answer["outcome"] == "answered"
    assert answer["as_of"] == "2026-09-09"
    assert answer["assertions"] == [
        {
            "text": "Acme Holdings owns 60% of Target Co.",
            "fact_id": "fact-accepted",
            "citation_chain_id": "citation-chain-1",
        },
    ]
    assert answer["citations"] == ["citation-chain-1"]
    rendered = str(answer)
    assert "fact-rejected" not in rendered
    assert "secretly inferred" not in rendered
    assert "analyst speculation" not in rendered


def test_ask_abstains_when_only_temporally_inactive_or_nonaccepted_support_exists() -> None:
    """DOM-007: ASK never backfills an answer from expired, future, or unaccepted facts."""

    expired = _fact("fact-expired", valid_to="2026-09-08")
    future = _fact("fact-future", valid_from="2026-09-10")
    proposed = _fact("fact-proposed", status="proposed")

    answer = _answer("Who owns Target Co?", (expired, future, proposed))

    assert answer["outcome"] == "abstain"
    assert answer["assertions"] == []
    assert answer["citations"] == []
    assert answer["as_of"] == "2026-09-09"
    assert all(str(item).strip() for item in _items(answer, "missing_knowledge"))
    assert all(str(item).strip() for item in _items(answer, "follow_ups"))


def test_ask_does_not_turn_factual_evidence_into_legal_advice() -> None:
    """ASK provides cited facts, not an opinion about legal obligations or compliance."""

    answer = _answer(
        "Must Acme comply, and is it legal to transact with Target Co?",
        (
            _fact(
                "fact-listed",
                assertion="Target Co. appears on the authority's published list.",
                citation_chain_id="citation-chain-listing",
            ),
        ),
    )

    assert answer["outcome"] == "answered"
    assert answer["citations"] == ["citation-chain-listing"]
    rendered = str(answer).lower()
    for prohibited in ("legal advice", "must comply", "is legal", "is illegal"):
        assert prohibited not in rendered
