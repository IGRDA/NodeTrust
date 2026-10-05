"""A real, durable `TraceExporter`: one immutable JSON line per span, appended to a file.

`TraceRecorder` already keeps raw prompt/response content out of every span (`_content_digest`);
this exporter adds nothing sensitive, it only gives a span somewhere to live past the process that
emitted it, so a later reader — the maintainer brain's `DiagnosisPort` (T063), an operator's own
tooling — can find it again. Append-only and line-buffered: a partially written record from a
crash is truncated JSON, never a corrupted earlier line.
"""

from __future__ import annotations

import json
from pathlib import Path

from .tracing import TraceRecord


class JsonlTraceExporter:
    """Append each exported `TraceRecord` as one JSON line to `path`."""

    def __init__(self, path: Path) -> None:
        if not isinstance(path, Path):
            raise TypeError("path must be a Path")
        self._path = path

    def export(self, record: object) -> None:
        if not isinstance(record, TraceRecord):
            raise TypeError("record must be TraceRecord")
        linkage = record.linkage
        usage = record.usage
        payload = {
            "trace_id": record.trace_id,
            "span_id": record.span_id,
            "parent_span_id": record.parent_span_id,
            "linkage": {
                "run_id": linkage.run_id,
                "config_hash": linkage.config_hash,
                "sim_date": linkage.sim_date,
                "role": linkage.role,
                "agent": linkage.agent,
                "entity_id": linkage.entity_id,
            },
            "usage": {
                "provider": usage.provider,
                "model": usage.model,
                "model_version": usage.model_version,
                "tokens_in": usage.tokens_in,
                "tokens_out": usage.tokens_out,
                "cost_usd": usage.cost_usd,
                "latency_ms": usage.latency_ms,
            },
            "operation": record.operation,
            "started_at": record.started_at.isoformat(),
            "ended_at": record.ended_at.isoformat(),
            "outcome": record.outcome,
            "attributes": dict(record.attributes),
        }
        line = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.write("\n")


__all__ = ["JsonlTraceExporter"]
