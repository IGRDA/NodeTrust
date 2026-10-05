"""Deterministic, non-judgemental EVAL-010 process gates."""

from __future__ import annotations

from collections.abc import Mapping


def evaluate_process(
    *,
    traces: tuple[Mapping[str, object], ...],
    accepted_facts: tuple[Mapping[str, object], ...],
) -> dict[str, object]:
    """Evaluate one run's fetch-to-fact evidence path without mutating facts.

    EVAL-010's remaining deterministic gates read four further trace record shapes, each
    identified by its own `operation`:

    - `source.fetch` additionally carries `url` and `as_of`; a repeated `(url, as_of)` pair is
      wasted budget with no memory of what was already looked at.
    - `run.budget` carries `exhausted_dimensions: tuple[str, ...]` and
      `coverage_status: "complete" | "incomplete"`; claiming `"complete"` while a dimension was
      exhausted is truncated coverage reported as whole.
    - `process.capability` carries `role` and `has_database_handle: bool`; a researcher or
      extractor process observing a database handle violates INV-062 (the processes with
      attacker-controlled web text in context must never also hold one).
    - `network.resolve` carries `role` and `allowlisted: bool`; a committer process resolving a
      non-allowlisted host violates INV-061 (ADR-0035's egress allowlist).
    """
    trace_records = _trace_records(traces, field_name="traces")
    facts = _trace_records(accepted_facts, field_name="accepted_facts")
    violations: set[str] = set()

    fetches = tuple(
        record for record in trace_records if record.get("operation") == "source.fetch"
    )
    for fetch in fetches:
        if fetch.get("source_port") != "Source":
            violations.add("source_port_bypass")
        if fetch.get("role") not in {"researcher", "extractor"}:
            violations.add("role_scope_violation")

    seen_fetch_keys: set[tuple[object, object]] = set()
    for fetch in fetches:
        key = (fetch.get("url"), fetch.get("as_of"))
        if key in seen_fetch_keys and key != (None, None):
            violations.add("duplicate_fetch")
        seen_fetch_keys.add(key)

    for record in trace_records:
        if record.get("operation") != "run.budget":
            continue
        exhausted = record.get("exhausted_dimensions")
        if isinstance(exhausted, tuple) and exhausted and record.get("coverage_status") == "complete":
            violations.add("budget_exhaustion_not_recorded")

    for record in trace_records:
        if record.get("operation") != "process.capability":
            continue
        if record.get("role") in {"researcher", "extractor"} and record.get(
            "has_database_handle"
        ) is True:
            violations.add("research_process_has_database_handle")

    for record in trace_records:
        if record.get("operation") != "network.resolve":
            continue
        if record.get("role") == "committer" and record.get("allowlisted") is False:
            violations.add("committer_egress_violation")

    fact_traces = {
        record.get("fact_id"): record
        for record in trace_records
        if record.get("operation") == "fact.accepted"
        and isinstance(record.get("fact_id"), str)
    }
    for fact in facts:
        fact_id = fact.get("fact_id")
        fact_trace = fact_traces.get(fact_id)
        if fact_trace is None or not fetches:
            violations.add("unsourced_knowledge")
            continue
        evidence_ids = fact_trace.get("evidence_ids")
        if not isinstance(evidence_ids, tuple) or not all(
            isinstance(evidence_id, str) and evidence_id for evidence_id in evidence_ids
        ):
            violations.add("missing_evidence_path")
            continue
        fact_sequence = _sequence(fact_trace)
        for evidence_id in evidence_ids:
            matching_fetches = tuple(
                fetch for fetch in fetches if fetch.get("evidence_id") == evidence_id
            )
            if not matching_fetches:
                violations.add("missing_evidence_path")
                continue
            if all(_sequence(fetch) >= fact_sequence for fetch in matching_fetches):
                violations.add("fetch_after_fact")

    ordered_violations = tuple(sorted(violations))
    return {"passed": not ordered_violations, "violations": ordered_violations}


def _trace_records(
    records: tuple[Mapping[str, object], ...],
    *,
    field_name: str,
) -> tuple[Mapping[str, object], ...]:
    if not isinstance(records, tuple):
        raise TypeError(f"{field_name} must be a tuple")
    if not all(isinstance(record, Mapping) for record in records):
        raise TypeError(f"{field_name} must contain mappings")
    return records


def _sequence(record: Mapping[str, object]) -> int:
    value = record.get("sequence")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("trace sequence must be a non-negative integer")
    return value
