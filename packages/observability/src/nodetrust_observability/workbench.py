"""Export durable run events through standard OpenTelemetry, without blocking research."""

from __future__ import annotations

import base64
import os
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags, set_span_in_context


def export_run_events(run: Mapping[str, Any], events: Sequence[Mapping[str, Any]]) -> bool:
    public, secret = os.environ.get("LANGFUSE_PUBLIC_KEY"), os.environ.get("LANGFUSE_SECRET_KEY")
    if not public or not secret:
        return False
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    endpoint = os.environ.get(
        "LANGFUSE_BASE_URL", os.environ.get("LANGFUSE_HOST", "http://127.0.0.1:3000")
    ).rstrip("/")
    credential = base64.b64encode(f"{public}:{secret}".encode()).decode()
    provider = TracerProvider(resource=Resource.create({"service.name": "nodetrust-workbench"}))
    provider.add_span_processor(
        BatchSpanProcessor(
            OTLPSpanExporter(
                endpoint=endpoint + "/api/public/otel/v1/traces",
                headers={"Authorization": "Basic " + credential},
                timeout=5,
            )
        )
    )
    tracer = provider.get_tracer("nodetrust.workbench", "1")
    parent = SpanContext(
        trace_id=UUID(run["run_id"]).int, span_id=1, is_remote=False, trace_flags=TraceFlags(1)
    )
    context = set_span_in_context(NonRecordingSpan(parent))
    for event in events:
        instant = int(datetime.fromisoformat(event["at"]).timestamp() * 1_000_000_000)
        span = tracer.start_span(
            event["kind"],
            context=context,
            start_time=instant,
            attributes={
                "run_id": run["run_id"],
                "config_hash": run["config_hash"],
                "role": event["role"],
                "langfuse.trace.name": "Research: " + run["request"]["question"][:120],
                "langfuse.session.id": run["request"].get("conversation_id") or run["run_id"],
                "gen_ai.operation.name": event["kind"],
                "gen_ai.agent.name": event["role"],
                "event.sequence": event["sequence"],
                "outcome": run["status"],
            },
        )
        span.end(end_time=instant)
    flushed = provider.force_flush(timeout_millis=5000)
    provider.shutdown()
    return flushed


def export_evaluation(result: Mapping[str, Any]) -> bool:
    """Use Langfuse's SDK score API; missing telemetry cannot change a verdict."""
    if not os.environ.get("LANGFUSE_PUBLIC_KEY") or not os.environ.get("LANGFUSE_SECRET_KEY"):
        return False
    from langfuse import get_client

    client = get_client()
    trace_id = UUID(result["run_id"]).hex
    metadata = {
        key: result[key] for key in ("config_hash", "evaluator_version", "tier", "quadrant")
    }
    for name, passed in result["checks"].items():
        client.create_score(
            name=name,
            value=float(passed),
            data_type="BOOLEAN",
            trace_id=trace_id,
            score_id=f"{result['run_id']}:{result['evaluator_version']}:{name}",
            metadata=metadata,
        )
    for verdict in result["judgments"]:
        if verdict.get("score") is not None:
            client.create_score(
                name=verdict["rubric"],
                value=float(verdict["score"]),
                trace_id=trace_id,
                comment=verdict["explanation"],
                metadata={**metadata, "quadrant": "③", "gating": False},
            )
    client.flush()
    return True
