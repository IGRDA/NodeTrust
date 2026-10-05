"""ASK retrieval boundary contract for T200."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

import nodetrust_models
from hypothesis import given, settings
from hypothesis import strategies as st


def test_t200_structural_questions_retrieve_from_the_graph_before_text() -> None:
    report = _retrieve(
        question="Who ultimately owns Northwind?",
        question_kind="structural",
        graph_facts=[_fact("fact-ownership", "Northwind is owned by Contoso")],
        evidence_spans=[_span("evidence-ownership", "Northwind ownership filing")],
        trace_events=[],
    )

    assert report["route"] == "structured"
    assert report["fact_ids"] == ["fact-ownership"]
    assert report["evidence_ids"] == ["evidence-ownership"]
    assert report["fallback_used"] is False


def test_t200_narrative_fallback_retrieves_evidence_spans_not_document_chunks() -> None:
    report = _retrieve(
        question="Why was Northwind sanctioned?",
        question_kind="narrative",
        graph_facts=[_fact("fact-sanction", "Northwind is sanctioned")],
        evidence_spans=[
            {
                **_span("evidence-sanction", "The regulator named Northwind."),
                "document_chunk": "This field must never be returned as retrieval context.",
            }
        ],
        trace_events=[],
    )

    assert report["route"] == "evidence_span"
    assert report["fact_ids"] == ["fact-sanction"]
    retrieved_spans = cast(Sequence[Mapping[str, object]], report["evidence_spans"])
    assert retrieved_spans == [
        {"evidence_id": "evidence-sanction", "text": "The regulator named Northwind."}
    ]
    assert "document_chunk" not in retrieved_spans[0]


def test_t200_retrieval_carries_the_prompt_and_schema_versions_used() -> None:
    report = _retrieve(
        question="Who owns Northwind?",
        question_kind="structural",
        graph_facts=[_fact("fact-ownership", "Northwind is owned by Contoso")],
        evidence_spans=[_span("evidence-ownership", "Northwind ownership filing")],
        trace_events=[],
        prompt_version="ask-router-v4",
        schema_version="ask-context-v2",
    )

    assert report["prompt_version"] == "ask-router-v4"
    assert report["schema_version"] == "ask-context-v2"


@settings(max_examples=12)
@given(trace_text=st.text(min_size=1, max_size=120))
def test_t200_trace_material_never_becomes_an_assertable_fact(trace_text: str) -> None:
    report = _retrieve(
        question="What happened to Northwind?",
        question_kind="narrative",
        graph_facts=[],
        evidence_spans=[],
        trace_events=[
            {
                "trace_id": "trace-1",
                "text": trace_text,
                "claimed_fact_id": "trace-invented-fact",
            }
        ],
    )

    assert report["fact_ids"] == []
    assert report["evidence_ids"] == []
    assert report["assertion_state"] == "abstain"
    assert report["trace_fact_ids_ignored"] == ["trace-invented-fact"]


def _retrieve(
    *,
    question: str,
    question_kind: str,
    graph_facts: Sequence[Mapping[str, object]],
    evidence_spans: Sequence[Mapping[str, object]],
    trace_events: Sequence[Mapping[str, object]],
    prompt_version: str = "ask-router-v1",
    schema_version: str = "ask-context-v1",
) -> Mapping[str, object]:
    retriever = getattr(nodetrust_models, "retrieve_ask_context", None)
    assert callable(retriever), "T200 requires public ASK context retrieval"
    report = retriever(
        question=question,
        question_kind=question_kind,
        graph_facts=graph_facts,
        evidence_spans=evidence_spans,
        trace_events=trace_events,
        prompt_version=prompt_version,
        schema_version=schema_version,
    )
    assert isinstance(report, Mapping)
    return cast(Mapping[str, object], report)


def _fact(fact_id: str, assertion: str) -> dict[str, object]:
    return {"fact_id": fact_id, "assertion": assertion}


def _span(evidence_id: str, text: str) -> dict[str, object]:
    return {"evidence_id": evidence_id, "text": text}
