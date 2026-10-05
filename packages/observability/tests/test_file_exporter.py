"""T063: `JsonlTraceExporter` — a real, durable home for spans a later `DiagnosisPort` reads back.

`TraceRecord.attributes` is already redacted (content is hashed, never raw); this exporter's own
job is narrower — never let a nested mapping fall through `json.dumps`'s `default=str` and get
silently flattened to a Python repr string instead of real JSON.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from nodetrust_observability import (
    JsonlTraceExporter,
    ModelUsage,
    SpanInput,
    TraceLinkage,
    TraceRecorder,
)

_CONFIG_HASH = "a" * 64


def _span(*, outcome: str = "success") -> SpanInput:
    started = datetime(2026, 9, 17, 9, 0, 0, tzinfo=UTC)
    ended = datetime(2026, 9, 17, 9, 0, 3, tzinfo=UTC)
    return SpanInput(
        trace_id=uuid4().hex,
        span_id=uuid4().hex[:16],
        parent_span_id=None,
        linkage=TraceLinkage(
            run_id=str(uuid4()),
            config_hash=_CONFIG_HASH,
            sim_date="2026-09-17",
            role="judge",
            agent="committer",
            entity_id=None,
        ),
        operation="judge.entailment",
        adapter="claude_cli",
        prompt_version="m1-judge-v1",
        tool_name=None,
        started_at=started,
        ended_at=ended,
        outcome=outcome,
        usage=ModelUsage(
            provider="anthropic",
            model="claude-haiku-4-5-20251001",
            model_version="2025-10-01",
            tokens_in=12,
            tokens_out=34,
            cost_usd=0.001,
            latency_ms=3000,
        ),
        content={"prompt_sha256": "b" * 64},
    )


def test_one_real_span_round_trips_as_one_valid_json_line(tmp_path: Path) -> None:
    path = tmp_path / "traces" / "run.jsonl"
    exporter = JsonlTraceExporter(path)
    recorder = TraceRecorder(exporter=exporter)

    record = recorder.record(_span())

    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    decoded = json.loads(lines[0])
    assert decoded["trace_id"] == record.trace_id
    assert decoded["span_id"] == record.span_id
    assert decoded["outcome"] == "success"
    assert decoded["linkage"]["run_id"] == record.linkage.run_id
    assert decoded["usage"]["provider"] == "anthropic"
    # The one bug this test exists to catch: attributes must be a real nested JSON object,
    # not a Python repr string produced by json.dumps's default=str fallback.
    assert isinstance(decoded["attributes"], dict)
    assert decoded["attributes"]["gen_ai.provider.name"] == "anthropic"


def test_repeated_exports_append_one_line_each_without_truncating_earlier_lines(
    tmp_path: Path,
) -> None:
    path = tmp_path / "run.jsonl"
    exporter = JsonlTraceExporter(path)
    recorder = TraceRecorder(exporter=exporter)

    first = recorder.record(_span(outcome="success"))
    second = recorder.record(_span(outcome="failed"))

    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    decoded = [json.loads(line) for line in lines]
    assert decoded[0]["span_id"] == first.span_id
    assert decoded[0]["outcome"] == "success"
    assert decoded[1]["span_id"] == second.span_id
    assert decoded[1]["outcome"] == "failed"


def test_export_rejects_a_non_trace_record() -> None:
    exporter = JsonlTraceExporter(Path("/tmp/should-not-be-created.jsonl"))
    try:
        exporter.export({"not": "a trace record"})
    except TypeError:
        pass
    else:
        raise AssertionError("export must reject a value that is not a TraceRecord")
