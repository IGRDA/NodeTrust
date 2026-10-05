"""Structured-first context selection for grounded ASK generation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence


def retrieve_ask_context(
    *,
    question: str,
    question_kind: str,
    graph_facts: Sequence[Mapping[str, object]],
    evidence_spans: Sequence[Mapping[str, object]],
    trace_events: Sequence[Mapping[str, object]],
    prompt_version: str,
    schema_version: str,
) -> dict[str, object]:
    """Select graph facts first; narrative fallback exposes only retained evidence spans.

    Trace events remain accounting/debug material. They can be reported as ignored references,
    but never create an assertable fact or inject their text into returned context.
    """

    if not isinstance(question, str) or not question.strip():
        raise ValueError("ASK question must be nonblank")
    if question_kind not in {"structural", "narrative"}:
        raise ValueError("ASK question_kind must be structural or narrative")
    if not isinstance(prompt_version, str) or not prompt_version:
        raise ValueError("ASK prompt_version must be nonblank")
    if not isinstance(schema_version, str) or not schema_version:
        raise ValueError("ASK schema_version must be nonblank")
    fact_ids = _fact_ids(graph_facts)
    sanitized_spans = _spans(evidence_spans)
    route = "structured" if question_kind == "structural" else "evidence_span"
    return {
        "route": route,
        "fact_ids": fact_ids,
        "evidence_ids": [span["evidence_id"] for span in sanitized_spans],
        "evidence_spans": sanitized_spans if route == "evidence_span" else [],
        "fallback_used": route == "evidence_span",
        "assertion_state": "answerable" if fact_ids else "abstain",
        "trace_fact_ids_ignored": _ignored_trace_fact_ids(trace_events),
        "prompt_version": prompt_version,
        "schema_version": schema_version,
    }


def _fact_ids(facts: Sequence[Mapping[str, object]]) -> list[str]:
    result: list[str] = []
    for fact in facts:
        fact_id = fact.get("fact_id")
        if isinstance(fact_id, str) and fact_id:
            result.append(fact_id)
    return result


def _spans(spans: Sequence[Mapping[str, object]]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for span in spans:
        evidence_id, text = span.get("evidence_id"), span.get("text")
        if isinstance(evidence_id, str) and evidence_id and isinstance(text, str):
            result.append({"evidence_id": evidence_id, "text": text})
    return result


def _ignored_trace_fact_ids(events: Sequence[Mapping[str, object]]) -> list[str]:
    return [
        reference
        for event in events
        if isinstance(reference := event.get("claimed_fact_id"), str) and reference
    ]
