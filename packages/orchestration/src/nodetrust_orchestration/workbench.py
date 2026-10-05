"""Durable operational runs. Domain facts never enter this store."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from nodetrust_contracts import ResearchRunRequest, WorkbenchRun, WorkbenchRunExecutionConfig

TERMINAL = frozenset({"completed", "partial", "failed", "cancelled"})


def now() -> str:
    return datetime.now(UTC).isoformat()


def atomic_json(path: Path, value: object) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        os.chmod(temporary, 0o600)
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, default=str)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


class RunStore:
    """Append-only events and immutable request snapshots, shared across local processes."""

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def directory(self, run_id: str) -> Path:
        return self.root / str(UUID(run_id))

    @contextmanager
    def lock(self, directory: Path) -> Iterator[None]:
        with (directory / ".lock").open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def submit(
        self, request: ResearchRunRequest, *, execution_config: Mapping[str, Any] | None = None
    ) -> WorkbenchRun:
        if not request.question.strip():
            raise ValueError("An objective is required")
        if request.workflow == "brain":
            if not request.coordinator_model_id:
                raise ValueError("Select a coordinator model")
            if request.output_mode != "preview":
                raise ValueError("Company Brain delegates preview research; ingest from Research")
        if request.source_mode in {"urls", "urls_web"} and not request.urls:
            raise ValueError("Supply at least one source URL")
        if request.source_mode == "web" and request.urls:
            raise ValueError("Web-only mode must not include supplied URLs")
        if request.parent_run_id:
            self.get(request.parent_run_id)
        data = request.model_dump(mode="json")
        config = {key: value for key, value in data.items() if key != "idempotency_key"}
        if execution_config is not None:
            config["execution_config"] = dict(execution_config)
        digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
        with self.lock(self.root):
            for run in self.recent(limit=100000):
                if run.request.idempotency_key == request.idempotency_key:
                    if run.config_hash != digest:
                        raise ValueError("Idempotency key already identifies a different request")
                    return run
            run_id = str(uuid4())
            directory = self.directory(run_id)
            directory.mkdir(mode=0o700)
            run = WorkbenchRun(
                run_id=run_id,
                created_at=now(),
                updated_at=now(),
                status="queued",
                config_hash=digest,
                request=request,
                execution_config=WorkbenchRunExecutionConfig.model_validate(execution_config)
                if execution_config is not None
                else None,
                result=None,
                error=None,
            )
            self.event(run_id, "user", "instruction", request.question)
            self.event(
                run_id,
                "coordinator" if request.workflow == "brain" else "researcher",
                "queued",
                "Investigation queued" if request.workflow == "brain" else "Research queued",
                {"config_hash": digest, "output_mode": request.output_mode},
            )
            atomic_json(directory / "run.json", run.model_dump(mode="json"))
        return run

    def get(self, run_id: str) -> WorkbenchRun:
        path = self.directory(run_id) / "run.json"
        if not path.is_file():
            raise KeyError("Run not found")
        return WorkbenchRun.model_validate_json(path.read_text())

    def recent(self, limit: int = 100) -> list[WorkbenchRun]:
        paths = sorted(self.root.glob("*/run.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [WorkbenchRun.model_validate_json(p.read_text()) for p in paths[:limit]]

    def events(self, run_id: str, after: int = 0) -> list[dict[str, Any]]:
        self.get(run_id)
        directory = self.directory(run_id)
        with self.lock(directory):
            path = directory / "events.jsonl"
            rows = (
                [json.loads(line) for line in path.read_text().splitlines()]
                if path.exists()
                else []
            )
        return [row for row in rows if row["sequence"] > after]

    def event(
        self,
        run_id: str,
        role: str,
        kind: str,
        message: str,
        data: Mapping[str, object] | None = None,
    ) -> dict[str, Any]:
        directory = self.directory(run_id)
        with self.lock(directory):
            return self._append_event(run_id, role, kind, message, data)

    def _append_event(
        self,
        run_id: str,
        role: str,
        kind: str,
        message: str,
        data: Mapping[str, object] | None = None,
    ) -> dict[str, Any]:
        directory = self.directory(run_id)
        path = directory / "events.jsonl"
        count = len(path.read_text().splitlines()) if path.exists() else 0
        event = {
            "sequence": count + 1,
            "run_id": run_id,
            "at": now(),
            "role": role,
            "kind": kind,
            "message": message,
            "data": dict(data or {}),
        }
        with path.open("a") as stream:
            stream.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

        return event

    def finish(
        self,
        run_id: str,
        status: str,
        *,
        result: Mapping[str, object] | None = None,
        error: str | None = None,
    ) -> WorkbenchRun:
        directory = self.directory(run_id)
        with self.lock(directory):
            run = self.get(run_id)
            if run.status in TERMINAL:
                return run
            data = run.model_dump(mode="json")
            data.update(status=status, updated_at=now(), result=result, error=error)
            updated = WorkbenchRun.model_validate(data)
            atomic_json(directory / "run.json", updated.model_dump(mode="json"))
        return updated

    def reserve_cost(self, run_id: str, amount: float, cap: float | None) -> None:
        """Share a conservative spending cap across research, retries and evaluations."""
        if cap is None or amount < 0:
            raise ValueError("A valid spending cap is required")
        owner = self.budget_owner(run_id)
        if owner.run_id != run_id:
            return self.reserve_cost(owner.run_id, amount, owner.request.max_cost_usd)
        directory = self.directory(run_id)
        with self.lock(directory):
            path = directory / "budget.json"
            spent = float(json.loads(path.read_text())["reserved_usd"]) if path.exists() else 0.0
            if spent + amount > cap:
                raise ValueError("Paid model spending cap would be exceeded")
            atomic_json(path, {"reserved_usd": spent + amount, "cap_usd": cap})

    def reconcile_ingestion(self, run_id: str, receipt: Mapping[str, Any]) -> bool:
        """Reconcile only matching isolated-committer receipts, including after a restart."""
        directory = self.directory(run_id)
        with self.lock(directory):
            run = self.get(run_id)
            previous = run.result.model_dump(mode="json") if run.result else {}
            if (
                run.request.output_mode != "ingest"
                or run.status not in {"running", "partial", "completed"}
                or not previous.get("claimset_id")
                or receipt.get("run_id") != run_id
                or receipt.get("claimset_id") != previous["claimset_id"]
                or receipt.get("ingestion_config_hash") != previous.get("ingestion_config_hash")
            ):
                return False
            if all(previous.get(key) == value for key, value in receipt.items()):
                return False
            data = run.model_dump(mode="json")
            self._append_event(
                run_id,
                "committer",
                str(receipt.get("status", "committed")),
                "Database change state updated by the isolated committer",
                receipt,
            )
            data.update(
                status="failed" if receipt.get("status") == "failed" else "completed",
                updated_at=now(),
                error=receipt.get("error") if receipt.get("status") == "failed" else None,
                result={**previous, **receipt},
            )
            updated = WorkbenchRun.model_validate(data)
            atomic_json(directory / "run.json", updated.model_dump(mode="json"))
            return True

    def claim(self, run_id: str) -> bool:
        directory = self.directory(run_id)
        with self.lock(directory):
            run = self.get(run_id)
            if run.status != "queued":
                return False
            data = run.model_dump(mode="json")
            data.update(status="running", updated_at=now())
            atomic_json(directory / "run.json", data)
        return True

    def cancel_queued(self, run_id: str) -> bool:
        directory = self.directory(run_id)
        with self.lock(directory):
            run = self.get(run_id)
            if run.status != "queued":
                return False
            data = run.model_dump(mode="json")
            data.update(status="cancelled", updated_at=now())
            self._append_event(
                run_id, "knowledge_steward", "cancelled", "Ingestion cancelled before execution"
            )
            atomic_json(directory / "run.json", data)
        return True

    def cancel(self, run_id: str) -> WorkbenchRun:
        run = self.get(run_id)
        if run.status not in TERMINAL:
            atomic_json(self.directory(run_id) / "cancel.json", {"at": now()})
            self.event(
                run_id,
                "user",
                "cancel_requested",
                "Stop requested; retained results remain available",
            )
            if run.status == "queued":
                return self.finish(run_id, "cancelled")
        return self.get(run_id)

    def budget_owner(self, run_id: str) -> WorkbenchRun:
        run = self.get(run_id)
        execution = run.execution_config.model_dump(mode="json") if run.execution_config else {}
        if execution.get("knowledge_proposal") and run.request.parent_run_id:
            return self.budget_owner(run.request.parent_run_id)
        if run.request.workflow != "brain" and run.request.parent_run_id:
            parent = self.get(run.request.parent_run_id)
            if parent.request.workflow == "brain":
                return parent
        return run

    def cancelled(self, run_id: str) -> bool:
        owner = self.budget_owner(run_id)
        return any(
            (self.directory(identifier) / "cancel.json").exists()
            for identifier in {run_id, owner.run_id}
        )

    def recover_interrupted(self) -> int:
        interrupted = [run for run in self.recent(100000) if run.status == "running"]
        for run in interrupted:
            self.event(
                run.run_id,
                "system",
                "interrupted",
                "Worker restarted; retry as a linked run to avoid duplicate effects",
            )
            self.finish(
                run.run_id,
                "partial",
                result=run.result.model_dump(mode="json") if run.result else None,
                error="Worker interrupted; retained events are available",
            )
        return len(interrupted)
