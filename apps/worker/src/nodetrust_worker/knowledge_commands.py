"""Operator commands enter the isolated Committer through a separate, API-owned directory."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from nodetrust_orchestration import atomic_json
from nodetrust_sources.approvals import SourceApprovals, approval_path


class ChangePort(Protocol):
    def decide_knowledge_change(self, run_id: str, batch_hash: str, action: str) -> object: ...


def require_control_paths() -> tuple[Path, Path]:
    commands = os.environ.get("NODETRUST_WORKBENCH_COMMANDS")
    receipts = os.environ.get("NODETRUST_WORKBENCH_RECEIPTS")
    if not commands or not receipts:
        raise ValueError("Configure separate operator-command and committer-receipt directories")
    command_root, receipt_root = Path(commands), Path(receipts)
    if command_root.resolve() == receipt_root.resolve():
        raise ValueError("Operator commands and committer receipts must have separate owners")
    return command_root, receipt_root


def write_receipt(root: Path, receipt: Mapping[str, Any]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    atomic_json(root / (str(UUID(str(receipt["run_id"]))) + ".json"), dict(receipt))


def process_commands(port: ChangePort) -> None:
    if not os.environ.get("NODETRUST_WORKBENCH_COMMANDS"):
        return
    commands, receipts = require_control_paths()
    acknowledgements = receipts / "commands"
    acknowledgements.mkdir(parents=True, exist_ok=True)
    pending = (
        path
        for path in sorted(commands.glob("*.json"))
        if not (acknowledgements / path.name).exists()
    )
    for index, path in enumerate(pending):
        if index >= 100:
            break
        command = json.loads(path.read_text())
        identifier = str(UUID(command["run_id"]))
        receipt_path = receipts / (identifier + ".json")
        if not receipt_path.exists():
            continue  # Preparation has not published its durable receipt yet.
        previous = json.loads(receipt_path.read_text())
        if previous.get("command_id") == path.stem:
            atomic_json(acknowledgements / path.name, previous)
            continue
        try:
            if command["action"] not in {"confirm", "cancel", "undo"}:
                raise ValueError("Unsupported operator action")
            policies = SourceApprovals(approval_path())
            with policies.locked():
                if command["action"] == "confirm":
                    policies.require_current(previous.get("source_policies", []))
                result = port.decide_knowledge_change(
                    identifier, command["batch_hash"], command["action"]
                )
            if not isinstance(result, Mapping):
                raise RuntimeError("Invalid database change receipt")
            receipt = {**previous, **dict(result), "command_id": path.stem, "error": None}
        except Exception as error:
            receipt = {
                **previous,
                "command_id": path.stem,
                "error": str(error)
                if isinstance(error, ValueError)
                else "Database action failed; retry after checking the committer",
            }
        write_receipt(receipts, receipt)
        atomic_json(acknowledgements / path.name, receipt)
    # Projection is asynchronous. Refresh pending receipts after the projector catches up.
    refreshed = 0
    for path in sorted(receipts.glob("*.json")):
        previous = json.loads(path.read_text())
        if previous.get("graph_status") != "pending" or "batch_hash" not in previous:
            continue
        if refreshed >= 100:
            break
        refreshed += 1
        result = port.decide_knowledge_change(previous["run_id"], previous["batch_hash"], "status")
        if isinstance(result, Mapping):
            write_receipt(receipts, {**previous, **dict(result)})
