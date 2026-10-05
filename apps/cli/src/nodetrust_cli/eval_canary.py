"""Run one real, traced, bounded research-agent evaluation and record it durably.

Three pieces this repo had never connected: a real extraction step, a real live judge call
(cheapest available model per provider), and `packages/observability`'s tracing — which has had
zero production callers since it was built. This wires all three together and records the result
through the experiment registry (`packages/storage/src/nodetrust_storage/experiments.py`), so a
web UI can read it back without recomputing anything.

Scope, stated plainly: this evaluates the one real prose research-agent step that exists in this
codebase today — DEF 14A director extraction, judged for entailment — using real retained SEC
content. It is not a claim about extraction quality at scale (see
`experiments/results/006-live-agent-canary.md`).
"""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from uuid import NAMESPACE_URL, uuid4, uuid5

from nodetrust_sources.edgar_proxy import extract_proxy_directors

from . import eval_support

if TYPE_CHECKING:
    # Deferred to a lazy import at call time (see `run_eval_canary`/`_judged_call`): under the
    # scrubbed, PYTHONPATH-only subprocess environment some of this CLI's own tests construct,
    # this package's editable install resolves as a broken namespace package for *any* of its
    # submodules — and `main.py` imports this module unconditionally for every command, so a
    # module-level import here would break commands that have nothing to do with evaluation.
    from nodetrust_observability.tracing import TraceLinkage, TraceRecorder

_REPO_ROOT = Path(__file__).resolve().parents[4]
_FIXTURE = _REPO_ROOT / "packages/sources/fixtures/corpus/edgar/proxy/aapl-def14a-excerpt.htm"
_JUDGE_PROMPT_PATH = _REPO_ROOT / "packages/models/prompts/m1/judge.md"
_ISSUER = {"cik": "0000320193", "name": "Apple Inc."}

# The cheapest available tier per provider, on the operator's own subscription — no API key,
# no metered per-call charge. Haiku is Anthropic's smallest Claude Code model; Codex has no
# models-list command to confirm a smaller tier than the one already proven working this
# session, so it is reused rather than guessed.
_CODEX_MODEL = ("openai", "gpt-5.6-luna", "2026-09-10")
_CLAUDE_MODEL = ("anthropic", "claude-haiku-4-5-20251001", "2025-10-01")


def _load_contracts_codegen() -> Any:
    """`nodetrust_contracts_codegen` resolves as an empty namespace package outside pytest's
    own import machinery under this workspace's editable install; load its real module by
    file path instead of fighting that resolution.
    """

    spec = importlib.util.spec_from_file_location(
        "nodetrust_contracts_codegen",
        _REPO_ROOT / "packages/contracts-codegen/src/nodetrust_contracts_codegen/__init__.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("nodetrust_contracts_codegen", module)
    spec.loader.exec_module(module)
    return module


def _binding(*, tag: str, provider: str, model: str, model_version: str, kind: str, executable: str) -> dict[str, object]:
    return {
        "document_type": "runtime_binding",
        "schema_version": "1.0.0",
        "binding_id": eval_support.digest(f"nodetrust:eval-canary:{tag}:binding"),
        "config_hash": eval_support.digest(f"nodetrust:eval-canary:{tag}:config"),
        "role": "judge",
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
            "token_limit": 4096,
        },
        "fallback_policy": "forbid",
    }


_DATASET_NAME = "def14a-director-entailment-judge"


def _judged_call(
    *,
    recorder: TraceRecorder,
    linkage: TraceLinkage,
    binding: dict[str, object],
    kind: str,
    schema_validator: Any,
    nodetrust_contracts: Any,
    claim: dict[str, object],
    quoted_text: str,
    span_label: str,
    trace_id: str,
    parent_span_id: str | None,
) -> dict[str, object]:
    from nodetrust_models import SubscriptionCLITransport
    from nodetrust_observability.tracing import ModelUsage, SpanInput

    transport = SubscriptionCLITransport(
        binding=binding, profile="local-experimental", schema_validator=schema_validator
    )
    judge_instructions = _JUDGE_PROMPT_PATH.read_text(encoding="utf-8")
    provider, model, model_version = binding["provider"], binding["model"], binding["model_version"]
    runtime_input = {
        "trusted_assignment": {
            "judge_provider": provider,
            "judge_model": model,
            "judge_model_version": model_version,
            "judge_prompt_version": "m1-judge-v1",
            "judged_at": datetime.now(UTC).isoformat(),
        },
        "claim": claim,
        "evidence_proposal": {
            "quoted_text": quoted_text,
            "document": "Apple Inc. DEF 14A (2026), director nominee summary table",
        },
    }
    prompt = judge_instructions + "\n\n" + json.dumps(runtime_input, ensure_ascii=False, sort_keys=True)

    started = datetime.now(UTC)
    started_monotonic = time.monotonic()
    outcome = "failed"
    verdict: dict[str, object] | None = None
    error_text: str | None = None
    try:
        response = transport.complete(
            provider=cast(str, provider),
            model=cast(str, model),
            version=cast(str, model_version),
            prompt=prompt,
            schema=nodetrust_contracts.EvidenceSpanEntailment,
            parameters={"max_output_tokens": 1024},
        )
        verdict = cast(dict[str, object], response.get("output"))
        outcome = "success"
    except Exception as error:  # noqa: BLE001 -- every failure is still a traced, reported outcome
        error_text = str(error)
    ended = datetime.now(UTC)
    latency_ms = max(0, int((time.monotonic() - started_monotonic) * 1000))

    span_id = uuid4().hex[:16]
    recorder.record(
        SpanInput(
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent_span_id,
            linkage=linkage,
            operation="judge.entailment",
            adapter=kind,
            prompt_version="m1-judge-v1",
            tool_name=None,
            started_at=started,
            ended_at=ended,
            outcome=outcome,
            usage=ModelUsage(
                provider=cast(str, provider),
                model=cast(str, model),
                model_version=cast(str, model_version),
                tokens_in=0,
                tokens_out=0,
                cost_usd=0.0,
                latency_ms=latency_ms,
            ),
            content={"prompt_sha256": eval_support.digest(prompt)},
            outcome_detail={
                "verdict": verdict.get("verdict") if verdict else None,
                "span_label": span_label,
                "issuer": _ISSUER["name"],
                "error": error_text[:256] if error_text else None,
            },
            # Same claim/quoted_text already sent unredacted as the matching dataset item's
            # `input` (retained SEC filing text and our own extracted claim, not raw model
            # output) — mirrored here so the trace's own input isn't blank next to it.
            public_input={"claim": claim, "quoted_text": quoted_text},
        )
    )
    return {
        "span_label": span_label,
        "provider": provider,
        "model": model,
        "trace_id": trace_id,
        "span_id": span_id,
        "outcome": outcome,
        "verdict": verdict.get("verdict") if verdict else None,
        "error": error_text,
    }


def run_eval_canary() -> dict[str, object]:
    """Extract, judge (Codex and Claude, narrow and wide span), trace, and record one real run
    to Langfuse — the sole recorder; see `eval_support`'s module docstring for why.
    """

    from nodetrust_observability.tracing import ModelUsage, SpanInput, TraceLinkage

    nodetrust_contracts_codegen = _load_contracts_codegen()
    import nodetrust_contracts

    document = _FIXTURE.read_bytes()
    extraction_started = datetime.now(UTC)
    extraction_started_monotonic = time.monotonic()
    extracted = extract_proxy_directors(document, issuer=_ISSUER)
    extraction_ended = datetime.now(UTC)
    relationships = cast(list[dict[str, Any]], extracted["relationships"])
    candidate = next(r for r in relationships if r["person_name"] == "Tim Cook")
    span = cast(dict[str, int], candidate["span"])
    wide_text = document[span["start"]:span["end"]].decode("utf-8")
    narrow_start = document.find(b"Tim Cook")
    narrow_text = document[narrow_start:narrow_start + len(b"Tim Cook")].decode("utf-8")

    claim = {
        "predicate": candidate["predicate"],
        "subject": candidate["person_name"],
        "object": _ISSUER["name"],
        "extractor_provider": "nodetrust",
        "extractor_version": "edgar-def14a-table-v1",
    }

    run_id = str(uuid5(NAMESPACE_URL, f"nodetrust:eval-canary:{uuid4()}"))
    config_id = eval_support.digest("nodetrust:eval-canary:config:v1")

    recorder = eval_support.build_recorder(
        trace_name="research-agent-canary", tags=["research-agent", "entailment-judge"],
    )
    client = eval_support.dataset_client()
    client.ensure_dataset(
        name=_DATASET_NAME,
        description=(
            "One claim (Tim Cook, DIRECTOR_OF, Apple Inc.), two evidence spans: a "
            "narrow span with no supporting predicate (expected not_entailed) and a "
            "wide span quoting the actual director table row (expected entailed). "
            "Every canary run links its live judge traces here as a dataset run, one "
            "run per provider/model."
        ),
    )
    for item_span_label, item_text, expected_verdict in (
        ("wide", wide_text, "entailed"),
        ("narrow", narrow_text, "not_entailed"),
    ):
        client.upsert_item(
            dataset_name=_DATASET_NAME,
            item_id=f"{item_span_label}-span",
            item_input={"claim": claim, "quoted_text": item_text},
            expected_output={"verdict": expected_verdict},
            metadata={"span_label": item_span_label, "issuer": _ISSUER["name"]},
        )

    # One trace_id for the whole canary run — extraction is the root span, every judge call
    # nests under it as a child. Before this, each of the five spans a run emits opened its own
    # disconnected trace, which is why a Langfuse trace list showed flat, unrelated rows instead
    # of one navigable run.
    run_trace_id = uuid4().hex
    extraction_span_id = uuid4().hex[:16]
    linkage = TraceLinkage(
        run_id=run_id,
        config_hash=config_id,
        sim_date=extraction_started.date().isoformat(),
        role="extractor",
        agent="producer",
        entity_id=None,
    )
    recorder.record(
        SpanInput(
            trace_id=run_trace_id,
            span_id=extraction_span_id,
            parent_span_id=None,
            linkage=linkage,
            operation="extract.director_table",
            adapter="edgar-def14a-table-v1",
            prompt_version=None,
            tool_name=None,
            started_at=extraction_started,
            ended_at=extraction_ended,
            outcome="success" if relationships else "partial",
            usage=ModelUsage(
                provider="nodetrust", model="edgar-def14a-table-v1", model_version="1",
                tokens_in=0, tokens_out=0, cost_usd=0.0,
                latency_ms=max(0, int((time.monotonic() - extraction_started_monotonic) * 1000)),
            ),
            content={"candidate_count": len(relationships)},
            # Structured facts already known and safe to surface (a candidate count and the
            # issuer we extracted for), not raw filing text — so this row is legible in Langfuse
            # without opening a nested observation, matching the judge spans below.
            outcome_detail={
                "candidate_count": len(relationships),
                "predicate": cast(str, candidate["predicate"]),
            },
            public_input={"issuer": _ISSUER["name"], "extractor_version": "edgar-def14a-table-v1"},
        )
    )

    schema_validator = nodetrust_contracts_codegen.schema_validator()
    judge_linkage = TraceLinkage(
        run_id=run_id, config_hash=config_id,
        sim_date=extraction_started.date().isoformat(), role="judge", agent="committer",
        entity_id=None,
    )
    results: list[dict[str, object]] = []
    for tag, (provider, model, model_version), kind, executable in (
        ("codex-narrow", _CODEX_MODEL, "codex_cli", "codex"),
        ("codex-wide", _CODEX_MODEL, "codex_cli", "codex"),
        ("claude-narrow", _CLAUDE_MODEL, "claude_cli", "claude"),
        ("claude-wide", _CLAUDE_MODEL, "claude_cli", "claude"),
    ):
        span_label = "wide" if tag.endswith("wide") else "narrow"
        quoted_text = wide_text if span_label == "wide" else narrow_text
        binding = _binding(
            tag=tag, provider=provider, model=model, model_version=model_version,
            kind=kind, executable=executable,
        )
        judged = _judged_call(
            recorder=recorder, linkage=judge_linkage, binding=binding, kind=kind,
            schema_validator=schema_validator, nodetrust_contracts=nodetrust_contracts,
            claim=claim, quoted_text=quoted_text, span_label=span_label,
            trace_id=run_trace_id, parent_span_id=extraction_span_id,
        )
        results.append(judged)
        client.link_run_item(
            run_name=f"{provider}-{model}@{run_id[:8]}",
            dataset_item_id=f"{span_label}-span",
            trace_id=cast(str, judged["trace_id"]),
            observation_id=cast(str, judged["span_id"]),
        )

    def verdict_for(provider: str, label: str) -> str | None:
        return cast(
            "str | None",
            next(
                (r["verdict"] for r in results if r["provider"] == provider and r["span_label"] == label),
                None,
            ),
        )

    # EVAL-008 quadrant ①/tier T1: exact match of the live verdict against this fixture's two
    # author-curated expected labels. Deliberately not called T3 — that name is reserved for the
    # ~100-fact hand-curated slice in `../NodeTrust-eval-sealed`; this is a small, always-available
    # regression check that exists only so a provider/prompt change that flips a known-obvious
    # verdict is caught immediately rather than only in the (infrequent) T3 run.
    _expected_verdict = {"wide": "entailed", "narrow": "not_entailed"}

    def _matches_expected(result: dict[str, object]) -> bool | None:
        verdict = result.get("verdict")
        if verdict is None:
            return None
        return verdict == _expected_verdict[cast(str, result["span_label"])]

    graded = [(cast(str, r["provider"]), _matches_expected(r)) for r in results]
    scored = [correct for _, correct in graded if correct is not None]
    accuracy_by_provider: dict[str, float | None] = {}
    for provider_name in ("openai", "anthropic"):
        provider_scored = [correct for name, correct in graded if name == provider_name and correct is not None]
        accuracy_by_provider[provider_name] = (
            sum(1 for correct in provider_scored if correct) / len(provider_scored)
            if provider_scored
            else None
        )

    metrics = {
        "document_type": "eval_result",
        "evaluated_kind": "research_agent_judge_canary",
        "total_judge_calls": len(results),
        "successful_judge_calls": sum(1 for r in results if r["outcome"] == "success"),
        "wide_span_verdicts": {
            "openai": verdict_for("openai", "wide"),
            "anthropic": verdict_for("anthropic", "wide"),
        },
        "narrow_span_verdicts": {
            "openai": verdict_for("openai", "narrow"),
            "anthropic": verdict_for("anthropic", "narrow"),
        },
        "providers_agree_wide_span_is_entailed": (
            verdict_for("openai", "wide") == "entailed" and verdict_for("anthropic", "wide") == "entailed"
        ),
        "gold_label_accuracy": {
            "value": (sum(1 for correct in scored if correct) / len(scored)) if scored else None,
            "by_provider": accuracy_by_provider,
            "tier": "T1",
            "quadrant": "①",
            "scope": (
                "exact match vs. this fixture's 2 author-curated expected verdicts "
                "(wide=entailed, narrow=not_entailed); not the T3 sealed gold slice"
            ),
        },
        "extraction_candidate_count": len(relationships),
        "results": results,
    }
    return {"run_id": run_id, "config_id": config_id, **metrics}
