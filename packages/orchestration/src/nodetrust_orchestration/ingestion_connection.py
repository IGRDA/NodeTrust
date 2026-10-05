"""Read-only ingestion readiness shared by the UI and proposal authorization."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def ingestion_connection() -> dict[str, Any]:
    required = (
        "NODETRUST_WORKBENCH_INGEST_CONFIG",
        "NODETRUST_WORKBENCH_UNSIGNED_MAILBOX",
        "NODETRUST_WORKBENCH_COMMANDS",
        "NODETRUST_WORKBENCH_RECEIPTS",
    )
    if any(not os.environ.get(key) for key in required):
        return {
            "ready": False,
            "reason": "The database ingestion connection has not been configured.",
        }
    config_path = Path(os.environ[required[0]])
    try:
        config = json.loads(config_path.read_text())
        if not isinstance(config, dict):
            raise ValueError("Invalid ingestion configuration")
        if config["world_clock"]["mode"] != "live":
            return {"ready": False, "reason": "Database ingestion requires a live configuration."}
        health_root = os.environ.get("NODETRUST_WORKBENCH_CONNECTION_HEALTH")
        if not health_root:
            return {
                "ready": False,
                "reason": "Signer and committer health checks are not configured.",
            }
        for role in ("signer", "committer"):
            path = Path(health_root) / (role + ".json")
            health = json.loads(path.read_text())
            if not isinstance(health, dict):
                raise ValueError("Invalid process health")
            age = (datetime.now(UTC) - datetime.fromisoformat(health["updated_at"])).total_seconds()
            if (
                health.get("config_hash") != config["config_hash"]
                or health.get("ready") is not True
                or not 0 <= age < 30
            ):
                return {
                    "ready": False,
                    "reason": f"The {role} is not ready. Check its connection status.",
                }
        return {"ready": True, "reason": None, "config_hash": config["config_hash"]}
    except (OSError, KeyError, ValueError, TypeError):
        return {
            "ready": False,
            "reason": "The ingestion configuration or process health check is unavailable.",
        }
