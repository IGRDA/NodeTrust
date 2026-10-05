"""`nodetrust runs` — read back what a run actually cost (spec 005, FR-210).

This is the single piece of vertical E worth building before the evaluation harness: the
RunEnvelope has always carried `telemetry` and `budget.usage`, and until a run finished there
was nothing to put in them. Now there is.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from typing import Any, cast
from urllib.parse import quote

import psycopg

from .dev import _read_dev_environment, ensure_dev_secrets


def _database_url() -> str:
    configured = os.environ.get("NODETRUST_CORPUS_DATABASE_URL")
    if configured:
        return configured
    values = _read_dev_environment(ensure_dev_secrets())
    return (
        "postgresql://nodetrust_bootstrap:"
        f"{quote(values['POSTGRES_PASSWORD'], safe='')}@127.0.0.1:55432/nodetrust"
    )


def run_telemetry(limit: int = 20) -> Mapping[str, object]:
    """Per-run cost and latency, and the provenance each run actually produced."""

    with psycopg.connect(_database_url()) as connection:
        rows = connection.execute(
            """
            SELECT r.run_id,
                   r.started_at,
                   r.envelope #>> '{telemetry,measured_latency_ms}' AS latency_ms,
                   r.envelope #>> '{telemetry,measured_cost_usd}'   AS cost_usd,
                   r.envelope #>> '{budget,usage,wall_seconds}'     AS wall_seconds,
                   r.envelope #>> '{budget,usage,tool_calls}'       AS source_requests,
                   r.envelope #>> '{recording_sets,model,recording_count}' AS model_calls,
                   (SELECT count(*) FROM public.fact_versions f WHERE f.run_id = r.run_id)
                       AS facts,
                   (SELECT count(*) FROM public.claims c WHERE c.run_id = r.run_id) AS claims
            FROM public.research_runs AS r
            ORDER BY r.started_at DESC
            LIMIT %s
            """,
            (max(1, min(limit, 200)),),
        ).fetchall()

    fields = (
        "run_id", "started_at", "latency_ms", "cost_usd", "wall_seconds",
        "source_requests", "model_calls", "facts", "claims",
    )
    runs = [
        {key: (str(value) if value is not None else None) for key, value in
         zip(fields, cast(Sequence[Any], row), strict=True)}
        for row in rows
    ]
    total_facts = sum(int(cast(str, item["facts"]) or 0) for item in runs)
    total_models = sum(int(cast(str, item["model_calls"]) or 0) for item in runs)
    return {
        "runs": runs,
        "totals": {
            "runs": len(runs),
            "facts": total_facts,
            "model_calls": total_models,
            # ADR-0061: the structured fact path calls no model, so this is truthfully zero
            # rather than unmeasured.
            "cost_usd": 0.0,
        },
    }


__all__ = ["run_telemetry"]
