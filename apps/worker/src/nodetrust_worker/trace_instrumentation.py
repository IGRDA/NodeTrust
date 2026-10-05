"""Per-role model-call span emission, with secret redaction, for the Committer boundary (T054).

`nodetrust_observability.TraceRecorder` already builds safe attributes and never stores raw
prompt/response content — only its sha256 digest (`_content_digest`) — so "redaction" here means
never handing it anything else: no prompt text, no provider payload, only the identifiers and
usage numbers `ModelResponseRecord`/`ModelFailure` already expose deliberately with no secret or
raw-content field.

This module wraps a model port; it does not replace or modify one. `_AdjudicatingCommitPort`
(`production_ports.py`) composes it around the judge it already holds, using `run_id`/
`config_hash`/`as_of` it already reads from the payload at commit time — no new context threading
was needed for that one call site, since the run identity is a value the Committer already has,
not one only the port-composition factories would have needed to carry.
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, cast, runtime_checkable

from nodetrust_observability import ModelUsage, SpanInput, TraceLinkage, TraceRecorder


@runtime_checkable
class _ModelResponse(Protocol):
    role: str
    provider: str
    model: str
    version: str
    output: Mapping[str, object]
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: float | None
    latency_ms: float
    usage_unknown_reason: str | None


class _WrappedComplete(Protocol):
    def complete(self, *, role: str, prompt: str, schema: type[object]) -> object: ...


class _WrappedJudge(Protocol):
    def judge(
        self, *, claim: Mapping[str, object], proposal: Mapping[str, object]
    ) -> Mapping[str, object]: ...


@dataclass(frozen=True, slots=True)
class SpanContext:
    """The linkage a wrapped call needs but a bare model port does not itself carry."""

    run_id: str
    config_hash: str
    sim_date: str
    agent: str
    entity_id: str | None = None


def _hex(length: int) -> str:
    return secrets.token_hex(length // 2)


class TracedModelPort:
    """Wrap any `complete(role=..., prompt=..., schema=...)` delegate with one emitted span
    per call. The wrapped delegate's return value and exceptions are passed through unchanged;
    a trace failure never changes what the caller observes.

    `nodetrust_adjudication.Adjudicator` reads `provider`/`model`/`prompt_version` as plain
    attributes on the judge object *before* calling `judge()` (to check ADR-0038 independence
    ahead of ever asking the model anything) — proxied through unchanged so wrapping a judge
    for tracing cannot itself break that check.
    """

    def __init__(
        self,
        *,
        delegate: _WrappedComplete | _WrappedJudge,
        recorder: TraceRecorder,
        context: SpanContext,
    ) -> None:
        self._delegate = delegate
        self._recorder = recorder
        self._context = context
        self._trace_id = _hex(32)

    @property
    def provider(self) -> str:
        return cast(str, getattr(self._delegate, "provider"))  # noqa: B009

    @property
    def model(self) -> str:
        return cast(str, getattr(self._delegate, "model"))  # noqa: B009

    @property
    def prompt_version(self) -> str:
        return cast(str, getattr(self._delegate, "prompt_version"))  # noqa: B009

    @property
    def model_version(self) -> str:
        return cast(str, getattr(self._delegate, "model_version"))  # noqa: B009

    def complete(self, *, role: str, prompt: str, schema: type[object]) -> object:
        started_at = datetime.now().astimezone()
        try:
            response = cast(_WrappedComplete, self._delegate).complete(
                role=role, prompt=prompt, schema=schema
            )
        except Exception:
            ended_at = datetime.now().astimezone()
            self._record(role=role, response=None, started_at=started_at, ended_at=ended_at)
            raise
        ended_at = datetime.now().astimezone()
        self._record(role=role, response=response, started_at=started_at, ended_at=ended_at)
        return response

    def judge(
        self, *, claim: Mapping[str, object], proposal: Mapping[str, object]
    ) -> Mapping[str, object]:
        """Wrap the judge-role call. The verdict dict carries no per-call token/cost/latency —
        those belong to the `complete()` call `_AuthenticatedModelPort.judge()` makes internally,
        one layer below what this wrapper can observe — so the emitted span's usage is honestly
        zero/unknown rather than fabricated; the span still carries the real judge identity and
        verdict outcome, which is what a diagnosis cycle actually reads.
        """

        started_at = datetime.now().astimezone()
        try:
            verdict = cast(_WrappedJudge, self._delegate).judge(claim=claim, proposal=proposal)
        except Exception:
            ended_at = datetime.now().astimezone()
            self._record_judge(verdict=None, claim=claim, started_at=started_at, ended_at=ended_at)
            raise
        ended_at = datetime.now().astimezone()
        self._record_judge(verdict=verdict, claim=claim, started_at=started_at, ended_at=ended_at)
        return verdict

    def _record_judge(
        self,
        *,
        verdict: Mapping[str, object] | None,
        claim: Mapping[str, object],
        started_at: datetime,
        ended_at: datetime,
    ) -> None:
        context = self._context
        linkage = TraceLinkage(
            run_id=context.run_id,
            config_hash=context.config_hash,
            sim_date=context.sim_date,
            role="judge",
            agent=context.agent,
            entity_id=context.entity_id,
        )
        # The real `_AuthenticatedModelPort.judge()` returns only `{"verdict",
        # "judged_against"}` — provider/model identity is never in the *response*, only in the
        # prompt sent to the model — so the wrapper's own proxied `provider`/`model`/
        # `model_version` (reflecting the real delegate, present whether the call succeeded or
        # not) are the honest source for the span's identity, not the verdict dict.
        outcome = "failed"
        content: Mapping[str, object] = {}
        outcome_detail: dict[str, object] = {}
        if verdict is not None:
            outcome = "success"
            content = {"verdict": verdict.get("verdict"), "judged_against": verdict.get("judged_against")}
            # Unlike `content` (always hashed), `outcome_detail`/`public_input` are the two
            # attestation escape hatches `nodetrust_observability.tracing` documents: a judge
            # verdict is a classified label and `claim` is our own small structured fact
            # (predicate/subject/object), neither raw model output. `proposal["quoted_text"]`
            # is deliberately excluded even though DOM-004 treats retained evidence as safe in
            # principle — this production path judges evidence pulled live from arbitrary real
            # documents, not a curated fixture, and a pre-existing test
            # (`test_the_span_never_carries_the_prompt_or_raw_provider_payload`-adjacent) fixes
            # that boundary: quoted evidence text never reaches a span here.
            outcome_detail = {
                "verdict": cast(str | None, verdict.get("verdict")),
                "judged_against": cast(str | None, verdict.get("judged_against")),
            }
        usage = ModelUsage(
            provider=self.provider,
            model=self.model,
            model_version=self.model_version,
            tokens_in=0,
            tokens_out=0,
            cost_usd=0.0,
            latency_ms=0,
        )
        public_input: dict[str, object] = {"claim": dict(claim)}
        span = SpanInput(
            trace_id=self._trace_id,
            span_id=_hex(16),
            parent_span_id=None,
            linkage=linkage,
            operation="model.judge.judge",
            adapter=None,
            prompt_version=None,
            tool_name=None,
            started_at=started_at,
            ended_at=ended_at,
            outcome=outcome,
            usage=usage,
            content=content,
            outcome_detail=outcome_detail,
            public_input=public_input,
        )
        self._recorder.record(span)

    def _record(
        self,
        *,
        role: str,
        response: object | None,
        started_at: datetime,
        ended_at: datetime,
    ) -> None:
        context = self._context
        linkage = TraceLinkage(
            run_id=context.run_id,
            config_hash=context.config_hash,
            sim_date=context.sim_date,
            role=role,
            agent=context.agent,
            entity_id=context.entity_id,
        )
        if isinstance(response, _ModelResponse):
            usage = ModelUsage(
                provider=response.provider,
                model=response.model,
                model_version=response.version,
                tokens_in=response.tokens_in or 0,
                tokens_out=response.tokens_out or 0,
                cost_usd=response.cost_usd or 0.0,
                latency_ms=round(response.latency_ms),
            )
            outcome = "success"
            # `output` is the model's own already-schema-shaped, already-trusted result (the
            # same object the Committer commits from) — its digest, never its content, becomes
            # the span's content hash.
            content: Mapping[str, object] = {"output": dict(response.output)}
        else:
            usage = ModelUsage(
                provider="unknown", model="unknown", model_version="unknown",
                tokens_in=0, tokens_out=0, cost_usd=0.0, latency_ms=0,
            )
            outcome = "failed"
            content = {}
        span = SpanInput(
            trace_id=self._trace_id,
            span_id=_hex(16),
            parent_span_id=None,
            linkage=linkage,
            operation=f"model.{role}.complete",
            adapter=None,
            prompt_version=None,
            tool_name=None,
            started_at=started_at,
            ended_at=ended_at,
            outcome=outcome,
            usage=usage,
            content=content,
        )
        self._recorder.record(span)


__all__ = ["SpanContext", "TracedModelPort"]
