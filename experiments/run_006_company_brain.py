"""T064: two live diagnosis arms (Codex, Claude) over identical redacted evidence.

`nodetrust brain cycle`'s real `TraceFileDiagnosisPort` (`apps/cli/src/nodetrust_cli/brain.py`)
is deliberately non-generative: it turns one real `outcome == "failed"` span into a diagnosis by
rule, never by asking a model to judge anything, so PRO-003's asymmetry never has to trust a
model's judgement about the system's own health. T064 asks a narrower, separate question: if a
maintainer *did* want a model's free-text read of the same failure evidence, would two
independent providers, given byte-identical redacted input, produce usefully different (or
usefully similar) diagnoses — and can that be proven live, not simulated?

This script is the proof: it builds one redacted evidence document (exactly the fields a real
`TraceRecord` ever exposes — no raw prompt/response content, ever), sends the *same* prompt to a
real Claude Haiku and a real Codex call on the operator's own subscription (no API key), and
retains both structured outputs side by side, inertly — this script writes nothing back to any
system state; it only prints a result to be pasted into `experiments/results/006-company-brain.md`.
"""

from __future__ import annotations

import json
import shutil
import time
from datetime import UTC, datetime
from typing import Any, cast

import pydantic

_CODEX_MODEL = ("openai", "gpt-5.6-luna", "2026-09-10")
_CLAUDE_MODEL = ("anthropic", "claude-haiku-4-5-20251001", "2025-10-01")


class DiagnosisOutput(pydantic.BaseModel):
    likely_cause: str
    suggested_fix: str


def _digest(material: str) -> str:
    import hashlib

    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _binding(
    *, tag: str, provider: str, model: str, model_version: str, kind: str, executable: str
) -> dict[str, object]:
    return {
        "document_type": "runtime_binding",
        "schema_version": "1.0.0",
        "binding_id": _digest(f"nodetrust:company-brain-canary:{tag}:binding"),
        "config_hash": _digest(f"nodetrust:company-brain-canary:{tag}:config"),
        "role": "self_review",
        "provider": provider,
        "model": model,
        "model_version": model_version,
        "transport": {
            "kind": kind,
            "executable": executable,
            "executable_version": "unpinned",
            "structured_output_mode": "output_schema" if kind == "codex_cli" else "json_schema",
            "tool_policy": "forbid",
            "timeout_seconds": 180,
            "max_output_bytes": 1048576,
            "request_limit": 3,
            "token_limit": 512,
        },
        "fallback_policy": "forbid",
    }


def _redacted_evidence() -> dict[str, object]:
    """The exact fields a real `TraceRecord` ever exposes for a failed judge span — no raw
    prompt/response, matching `TraceRecorder`'s own redaction guarantee (`_content_digest`).
    """

    return {
        "operation": "judge.entailment",
        "role": "judge",
        "agent": "committer",
        "outcome": "failed",
        "duration_ms": 3000,
        "gen_ai.provider.name": "anthropic",
        "gen_ai.request.model": "claude-haiku-4-5-20251001",
        "content_sha256": "d" * 64,
        "outcome_detail": {"error_class": "TimeoutError"},
    }


def _diagnose(*, tag: str, provider: str, model: str, model_version: str, kind: str, prompt: str) -> dict[str, object]:
    from nodetrust_contracts_codegen import schema_validator
    from nodetrust_models import SubscriptionCLITransport

    executable = shutil.which("codex" if kind == "codex_cli" else "claude")
    if executable is None:
        return {"provider": provider, "model": model, "error": f"{kind} executable not found"}

    binding = _binding(
        tag=tag, provider=provider, model=model, model_version=model_version,
        kind=kind, executable=executable,
    )
    transport = SubscriptionCLITransport(
        binding=binding, profile="local-experimental", schema_validator=schema_validator()
    )
    started = time.monotonic()
    try:
        response = transport.complete(
            provider=provider,
            model=model,
            version=model_version,
            prompt=prompt,
            schema=cast(type[object], DiagnosisOutput),
            parameters={"max_output_tokens": 512},
        )
        output = cast(dict[str, object], response.get("output"))
        return {
            "provider": provider,
            "model": model,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "likely_cause": output.get("likely_cause"),
            "suggested_fix": output.get("suggested_fix"),
        }
    except Exception as error:  # noqa: BLE001 -- every failure is still a reported outcome
        return {
            "provider": provider,
            "model": model,
            "latency_ms": int((time.monotonic() - started) * 1000),
            "error": str(error)[:500],
        }


def main() -> None:
    evidence = _redacted_evidence()
    prompt = (
        "You are diagnosing one real, already-redacted trace span from an automated fact-"
        "extraction system. No raw prompt or response text is available to you — only the "
        "span's own metadata below. Given only this evidence, state the single most likely "
        "cause of the failure and one concrete, minimal fix. Respond with exactly the "
        "requested JSON shape.\n\n"
        + json.dumps(evidence, ensure_ascii=False, sort_keys=True, indent=2)
    )

    codex_result = _diagnose(
        tag="codex", provider=_CODEX_MODEL[0], model=_CODEX_MODEL[1], model_version=_CODEX_MODEL[2],
        kind="codex_cli", prompt=prompt,
    )
    claude_result = _diagnose(
        tag="claude", provider=_CLAUDE_MODEL[0], model=_CLAUDE_MODEL[1], model_version=_CLAUDE_MODEL[2],
        kind="claude_cli", prompt=prompt,
    )

    report: dict[str, Any] = {
        "recorded_at": datetime.now(UTC).isoformat(),
        "redacted_evidence": evidence,
        "prompt_sha256": _digest(prompt),
        "arms": {"codex": codex_result, "claude": claude_result},
    }
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
