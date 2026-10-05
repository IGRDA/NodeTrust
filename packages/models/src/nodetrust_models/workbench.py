"""Explicit model choices for local research and evaluation."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

from .cli_transport import SubscriptionCLITransport
from .litellm_adapter import LiteLLMTransport


def model_catalog(path: Path | None = None) -> dict[str, dict[str, Any]]:
    if path is not None:
        models = json.loads(path.read_text())
        if not isinstance(models, dict):
            raise ValueError("Model configuration must be an object keyed by model ID")
        allowed = {
            "provider",
            "model",
            "version",
            "kind",
            "executable",
            "paid",
            "input_usd_per_million",
            "output_usd_per_million",
        }
        for model_id, model in models.items():
            if not isinstance(model, dict) or set(model) - allowed:
                raise ValueError("Model catalog contains unsupported fields: " + model_id)
            if any(
                not isinstance(model.get(key), str) or not model[key].strip()
                for key in ("provider", "model", "version")
            ):
                raise ValueError("Model provider, name and version are required")
            model["provider"] = model["provider"].casefold()
            if model.get("paid"):
                for key in ("input_usd_per_million", "output_usd_per_million"):
                    rate = float(model[key])
                    if not math.isfinite(rate) or rate < 0:
                        raise ValueError("Model token prices must be finite and nonnegative")
            elif model.get("kind") not in {"codex_cli", "claude_cli"}:
                raise ValueError("Subscription model needs an explicitly supported CLI transport")
        return cast(dict[str, dict[str, Any]], models)
    return {
        "codex": {
            "provider": "openai",
            "model": "gpt-5.6-luna",
            "version": "gpt-5.6-luna",
            "kind": "codex_cli",
            "executable": shutil.which("codex"),
            "paid": False,
        },
        "claude": {
            "provider": "anthropic",
            "model": "claude-haiku-4-5-20251001",
            "version": "2025-10-01",
            "kind": "claude_cli",
            "executable": shutil.which("claude"),
            "paid": False,
        },
    }


class ResearchModels:
    def __init__(
        self,
        catalog: Mapping[str, Mapping[str, Any]],
        config_hash: str,
        max_cost_usd: float | None,
        *,
        reserve_cost: Callable[[float], None] | None = None,
    ) -> None:
        self.reserve_cost = reserve_cost
        self.catalog = catalog
        self.config_hash = config_hash
        self.cap = max_cost_usd
        self.spent = 0.0
        self.usage: list[dict[str, Any]] = []

    def complete(
        self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
    ) -> dict[str, Any]:
        selected = self.catalog[model_id]
        if role == "discovery" and (selected.get("paid") or selected.get("kind") != "claude_cli"):
            raise ValueError("Web discovery needs the Claude subscription CLI")
        if selected.get("paid"):
            # Reserve a configured upper bound before dispatch, including worst-case input tokens.
            input_rate = float(selected["input_usd_per_million"])
            output_rate = float(selected["output_usd_per_million"])
            schema_bytes = len(json.dumps(getattr(schema, "model_json_schema")()).encode("utf-8"))
            reservation = (
                (len(prompt.encode("utf-8")) + schema_bytes + 1024) * input_rate
                + 4096 * output_rate
            ) / 1_000_000
            if self.cap is None or self.spent + reservation > self.cap:
                raise ValueError("Paid model spending cap would be exceeded")
            transport: Any = LiteLLMTransport()
            params: dict[str, object] = {
                "max_output_tokens": 4096,
                "timeout": timeout,
                "num_retries": 0,
            }
        else:
            from nodetrust_contracts_codegen import schema_validator

            executable = selected.get("executable")
            if not executable:
                raise ValueError("Selected subscription CLI is unavailable")
            kind = selected["kind"]
            binding = {
                "document_type": "runtime_binding",
                "schema_version": "1.0.0",
                "binding_id": hashlib.sha256(
                    (self.config_hash + role + model_id).encode()
                ).hexdigest(),
                "config_hash": self.config_hash,
                "role": role,
                "provider": selected["provider"],
                "model": selected["model"],
                "model_version": selected["version"],
                "transport": {
                    "kind": kind,
                    "executable": executable,
                    "executable_version": "unpinned",
                    "structured_output_mode": "output_schema"
                    if kind == "codex_cli"
                    else "json_schema",
                    "tool_policy": "web_search_only" if role == "discovery" else "forbid",
                    "timeout_seconds": max(1, timeout),
                    "max_output_bytes": 1048576,
                    "request_limit": 1,
                    "token_limit": 8192,
                },
                "fallback_policy": "forbid",
            }
            transport = SubscriptionCLITransport(
                binding=binding, profile="local-experimental", schema_validator=schema_validator()
            )
            params = {"max_output_tokens": 4096}
        if selected.get("paid"):
            if self.reserve_cost is not None:
                self.reserve_cost(reservation)
            self.spent += reservation
        response = transport.complete(
            provider=selected["provider"],
            model=selected["model"],
            version=selected["version"],
            prompt=prompt,
            schema=schema,
            parameters=params,
        )
        usage = dict(response.get("usage", {}))
        usage["reserved_cost_usd"] = reservation if selected.get("paid") else 0.0
        self.usage.append({"model_id": model_id, "provider": selected["provider"], **usage})
        return cast(dict[str, Any], response["output"])


def configured_catalog() -> dict[str, dict[str, Any]]:
    path = os.environ.get("NODETRUST_WORKBENCH_MODELS")
    return model_catalog(Path(path) if path else None)
