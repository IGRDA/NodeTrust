"""Run one real, traced, bounded daily-ingestion evaluation and record it durably.

The research-agent path (`eval_canary.py`) and the daily corpus-ingestion path measure two
different things and must never be collapsed into one score: one is a live model judging
prose evidence (EVAL-008 quadrant ④, bounded judgement), the other is a deterministic refresh
of retained source documents (quadrant ②, invariant — no model, no judgement, no ground truth
needed). This module evaluates the second: it runs the same `corpus refresh` an operator would
run, from the retained cache so it is fast and network-free, twice in a row (idempotence needs
two observations of the same input), then runs the corpus's own eleven integrity gates
(`corpus verify`). Every metric here is T0/② by construction — see EVAL-001/EVAL-008.

Traced and recorded the same way as `eval_canary.py` (`eval_support`, Langfuse only — see that
module's docstring for why there is no local duplicate) so the two evaluations are comparable in
shape even though what they measure is unrelated, and tagged distinctly (a different trace name,
different tags, a differently-named Langfuse Dataset) so an operator reading Langfuse sees two
clearly separate run kinds rather than one undifferentiated trace list.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast
from uuid import NAMESPACE_URL, uuid4, uuid5

from . import eval_support
from .corpus import cache_fetcher
from .corpus_delta import refresh_corpus
from .corpus_verify import verify_corpus
from .dev import DevCommandError

if TYPE_CHECKING:
    from nodetrust_observability.tracing import TraceLinkage, TraceRecorder

_DATASET_NAME = "daily-ingestion-refresh"


def _refresh_span(
    *,
    recorder: TraceRecorder,
    linkage: TraceLinkage,
    trace_id: str,
    parent_span_id: str | None,
    label: str,
    result: Mapping[str, object],
) -> tuple[str, dict[str, object]]:
    """Record one `corpus refresh` call as a span; return its span_id and a compact summary."""

    from nodetrust_observability.tracing import ModelUsage, SpanInput

    counts = cast(dict[str, object], result.get("counts", {}))
    retained = cast(Mapping[str, object] | None, result.get("retained_documents"))
    new_facts = retained.get("new_facts") if isinstance(retained, Mapping) else None
    snapshot = cast(Mapping[str, object] | None, result.get("snapshot"))
    snapshot_id = snapshot.get("snapshot_id") if isinstance(snapshot, Mapping) else None

    span_id = uuid4().hex[:16]
    now = datetime.now(UTC)
    recorder.record(
        SpanInput(
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent_span_id,
            linkage=linkage,
            operation="ingestion.refresh",
            adapter="cached-corpus-refresh-v1",
            prompt_version=None,
            tool_name=None,
            started_at=now,
            ended_at=now,
            outcome="success",
            usage=ModelUsage(
                provider="nodetrust", model="corpus-refresh", model_version="1",
                tokens_in=0, tokens_out=0, cost_usd=0.0, latency_ms=0,
            ),
            content={"counts": counts},
            # A refresh tally and a snapshot id are already-retained, structured facts about our
            # own corpus, not raw fetched document bytes — safe to surface unredacted.
            outcome_detail={
                "changed": cast(int, counts.get("changed", 0)),
                "new": cast(int, counts.get("new", 0)),
                "unchanged": cast(int, counts.get("unchanged", 0)),
                "new_facts": new_facts if isinstance(new_facts, int) else -1,
            },
            public_input={"label": label, "snapshot_id": cast(str | None, snapshot_id) or ""},
        )
    )
    return span_id, {
        "label": label,
        "counts": counts,
        "new_facts": new_facts,
        "snapshot_id": snapshot_id,
    }


def run_eval_ingestion() -> dict[str, object]:
    """Refresh the cached corpus twice, verify it once, trace and record one real run to
    Langfuse — the sole recorder; see `eval_support`'s module docstring for why.
    """

    from nodetrust_observability.tracing import SpanInput, TraceLinkage

    run_id = str(uuid5(NAMESPACE_URL, f"nodetrust:eval-ingestion:{uuid4()}"))
    config_id = eval_support.digest("nodetrust:eval-ingestion:config:v1")
    started_at = datetime.now(UTC)

    recorder = eval_support.build_recorder(
        trace_name="daily-ingestion-refresh", tags=["daily-ingestion", "corpus-refresh"],
    )
    client = eval_support.dataset_client()
    client.ensure_dataset(
        name=_DATASET_NAME,
        description=(
            "Two cached `corpus refresh` calls back to back, then `corpus verify`'s "
            "eleven integrity gates. Every metric is T0/② (deterministic, no "
            "ground truth): idempotence (0 new facts on the repeat) and gate pass/fail. "
            "No model is called; this dataset is not comparable to "
            "`def14a-director-entailment-judge`."
        ),
    )
    client.upsert_item(
        dataset_name=_DATASET_NAME,
        item_id="repeat-refresh-idempotence",
        item_input={"fetch_mode": "cached", "calls": 2},
        expected_output={"new_facts_on_repeat": 0},
        metadata={"kind": "idempotence"},
    )
    client.upsert_item(
        dataset_name=_DATASET_NAME,
        item_id="corpus-integrity-gates",
        item_input={"gate_count": 11},
        expected_output={"passed": True},
        metadata={"kind": "invariant"},
    )

    linkage = TraceLinkage(
        run_id=run_id, config_hash=config_id, sim_date=started_at.date().isoformat(),
        role="researcher", agent="producer", entity_id=None,
    )

    fetch = cache_fetcher(from_cache=True)
    started_monotonic = time.monotonic()
    first = refresh_corpus(fetch=fetch)
    run_trace_id = uuid4().hex
    first_span_id, first_summary = _refresh_span(
        recorder=recorder, linkage=linkage, trace_id=run_trace_id, parent_span_id=None,
        label="first", result=first,
    )
    second = refresh_corpus(fetch=fetch)
    _second_span_id, second_summary = _refresh_span(
        recorder=recorder, linkage=linkage, trace_id=run_trace_id, parent_span_id=first_span_id,
        label="repeat", result=second,
    )
    refresh_latency_ms = max(0, int((time.monotonic() - started_monotonic) * 1000))

    client.link_run_item(
        run_name=f"cached-refresh@{run_id[:8]}",
        dataset_item_id="repeat-refresh-idempotence",
        trace_id=run_trace_id,
        observation_id=first_span_id,
    )

    # `verify_corpus()` fails closed: it raises rather than returning `passed: False` (its
    # existing contract, used by `nodetrust corpus verify`'s exit code). An evaluation run must
    # still finish and record what happened rather than crash, so a raised failure is caught and
    # reported as `passed: False` here, same as a failed judge call is a reported outcome, not a
    # crash, in `eval_canary.py`.
    verify_started = datetime.now(UTC)
    verify_error: str | None = None
    try:
        verification: Mapping[str, object] = verify_corpus()
    except DevCommandError as error:
        verification = {"passed": False, "gates": []}
        verify_error = str(error)[:256]
    verify_ended = datetime.now(UTC)
    gates = cast(list[Mapping[str, object]], verification.get("gates", []))
    verify_span_id = uuid4().hex[:16]
    from nodetrust_observability.tracing import ModelUsage

    recorder.record(
        SpanInput(
            trace_id=run_trace_id,
            span_id=verify_span_id,
            parent_span_id=first_span_id,
            linkage=TraceLinkage(
                run_id=run_id, config_hash=config_id, sim_date=started_at.date().isoformat(),
                role="resolver", agent="producer", entity_id=None,
            ),
            operation="ingestion.verify",
            adapter="corpus-verify-v1",
            prompt_version=None,
            tool_name=None,
            started_at=verify_started,
            ended_at=verify_ended,
            outcome="success" if verification.get("passed") else "failed",
            usage=ModelUsage(
                provider="nodetrust", model="corpus-verify", model_version="1",
                tokens_in=0, tokens_out=0, cost_usd=0.0, latency_ms=0,
            ),
            content={"gates": [dict(gate) for gate in gates]},
            outcome_detail={
                "passed": bool(verification.get("passed")),
                "gate_count": len(gates),
                "failed_gate_count": sum(1 for gate in gates if not gate.get("passed")),
                "error": verify_error,
            },
            public_input={"gate_count": len(gates)},
        )
    )
    client.link_run_item(
        run_name=f"cached-refresh@{run_id[:8]}",
        dataset_item_id="corpus-integrity-gates",
        trace_id=run_trace_id,
        observation_id=verify_span_id,
    )

    new_facts_on_repeat = second_summary.get("new_facts")
    idempotent = new_facts_on_repeat == 0
    gates_passed = bool(verification.get("passed"))

    metrics = {
        "document_type": "eval_result",
        "evaluated_kind": "daily_ingestion_refresh_canary",
        "refresh_latency_ms": refresh_latency_ms,
        "first_refresh": first_summary,
        "repeat_refresh": second_summary,
        "corpus_gates": {
            "passed": gates_passed,
            "gate_count": len(gates),
            "failed": [dict(gate) for gate in gates if not gate.get("passed")],
        },
        "metrics_tagged": [
            {
                "name": "idempotent_repeat_zero_new_facts",
                "value": 1.0 if idempotent else 0.0,
                "unit": "bool",
                "tier": "T0",
                "quadrant": "②",
                "dimensions": {"run_id": run_id, "new_facts_on_repeat": new_facts_on_repeat},
            },
            {
                "name": "corpus_integrity_gates_passed",
                "value": 1.0 if gates_passed else 0.0,
                "unit": "bool",
                "tier": "T0",
                "quadrant": "②",
                "dimensions": {"run_id": run_id, "gate_count": len(gates)},
            },
        ],
    }
    return {"run_id": run_id, "config_id": config_id, **metrics}
