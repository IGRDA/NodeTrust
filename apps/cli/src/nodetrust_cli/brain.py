"""Bounded monitoring and diagnosis using public storage and trace ports."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import cast

import nodetrust_storage


class PostgresDueRunPort:
    """Real Postgres-backed `DueRunPort`: the most recently completed runs, newest first."""

    def __init__(self, *, database_url: str) -> None:
        if not database_url.strip():
            raise ValueError("database_url must be non-blank")
        self._port = nodetrust_storage.create_api_read_port(database_url)

    def due_runs(self, *, as_of: datetime, limit: int) -> Sequence[Mapping[str, object]]:
        del as_of  # list_due_runs already orders by completed_at desc; nothing further to filter
        records = self._port.list_due_runs(limit=limit)
        return tuple(
            {
                "run_id": str(record.run_id),
                "completed_at": (
                    record.completed_at.isoformat() if record.completed_at is not None else None
                ),
            }
            for record in records
        )


class TraceFileDiagnosisPort:
    """Real trace-evidence-backed `DiagnosisPort`: one failed span becomes one diagnosis."""

    def __init__(self, *, trace_path: Path) -> None:
        self._trace_path = trace_path

    def diagnose(self, *, run: Mapping[str, object]) -> Mapping[str, object] | None:
        run_id = run.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            raise ValueError("a due run must carry a run_id")
        if not self._trace_path.is_file():
            return None

        for line in self._trace_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = cast(dict[str, object], json.loads(line))
            linkage = cast(Mapping[str, object], record.get("linkage", {}))
            if linkage.get("run_id") != run_id or record.get("outcome") != "failed":
                continue
            usage = cast(Mapping[str, object], record.get("usage", {}))
            operation = record.get("operation", "unknown operation")
            return {
                "diagnostic_model": {
                    "provider": str(usage.get("provider", "unknown")),
                    "model": str(usage.get("model", "unknown")),
                    "version": str(usage.get("model_version", "unknown")),
                },
                "evidence_references": [f"trace:{record.get('trace_id')}:{record.get('span_id')}"],
                "owner_package": "apps/worker",
                "change_key": "OBS-900",
                "acceptance_scenario": (
                    f"A {operation} span for run {run_id} completes without a failed outcome."
                ),
                "expected_benefit": (
                    "Surfaces a real failed model span to an operator instead of leaving it "
                    "visible only in the raw trace file."
                ),
            }
        return None


__all__ = ["PostgresDueRunPort", "TraceFileDiagnosisPort"]
