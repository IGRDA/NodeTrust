"""T050/T054: per-role worker span emission and secret redaction."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import pytest
from nodetrust_observability import TraceRecord, TraceRecorder
from nodetrust_worker.trace_instrumentation import SpanContext, TracedModelPort

_RUN_ID = "11111111-1111-4111-8111-111111111111"
_CONFIG_HASH = "a" * 64
_SIM_DATE = "2026-09-17"


@dataclass(frozen=True, slots=True)
class _FakeResponse:
    role: str
    provider: str
    model: str
    version: str
    output: dict[str, object]
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: float | None
    latency_ms: float
    usage_unknown_reason: str | None = None


@dataclass
class _Recording:
    records: list[TraceRecord] = field(default_factory=list)

    def export(self, record: object) -> None:
        assert isinstance(record, TraceRecord)
        self.records.append(record)


@dataclass
class _Delegate:
    response: object
    calls: list[tuple[str, str]] = field(default_factory=list)

    def complete(self, *, role: str, prompt: str, schema: type[object]) -> object:
        del schema
        self.calls.append((role, prompt))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


@dataclass
class _JudgeDelegate:
    verdict: object
    provider: str = "Anthropic"
    model: str = "claude-haiku-4-5-20251001"
    model_version: str = "2025-10-01"
    calls: list[tuple[Mapping[str, object], Mapping[str, object]]] = field(default_factory=list)

    def judge(
        self, *, claim: Mapping[str, object], proposal: Mapping[str, object]
    ) -> Mapping[str, object]:
        self.calls.append((claim, proposal))
        if isinstance(self.verdict, Exception):
            raise self.verdict
        assert isinstance(self.verdict, Mapping)
        return self.verdict


def _context(**overrides: object) -> SpanContext:
    fields: dict[str, object] = {
        "run_id": _RUN_ID,
        "config_hash": _CONFIG_HASH,
        "sim_date": _SIM_DATE,
        "agent": "committer",
    }
    fields.update(overrides)
    return SpanContext(**fields)  # type: ignore[arg-type]


def test_a_successful_completion_emits_exactly_one_span_carrying_real_usage() -> None:
    response = _FakeResponse(
        role="judge",
        provider="Anthropic",
        model="claude-haiku-4-5-20251001",
        version="2025-10-01",
        output={"verdict": "entailed"},
        tokens_in=120,
        tokens_out=40,
        cost_usd=0.0002,
        latency_ms=850.0,
    )
    recording = _Recording()
    port = TracedModelPort(
        delegate=_Delegate(response=response),
        recorder=TraceRecorder(exporter=recording),
        context=_context(),
    )

    result = port.complete(role="judge", prompt="secret evidence text", schema=object)

    assert result is response
    assert len(recording.records) == 1
    record = recording.records[0]
    assert record.linkage.role == "judge"
    assert record.linkage.run_id == _RUN_ID
    assert record.linkage.agent == "committer"
    assert record.outcome == "success"
    assert record.attributes["gen_ai.provider.name"] == "Anthropic"
    assert record.attributes["gen_ai.usage.input_tokens"] == 120
    assert record.attributes["gen_ai.usage.output_tokens"] == 40


def test_the_span_never_carries_the_prompt_or_raw_provider_payload() -> None:
    response = _FakeResponse(
        role="judge", provider="Anthropic", model="claude-haiku-4-5-20251001",
        version="2025-10-01", output={"verdict": "entailed"}, tokens_in=1, tokens_out=1,
        cost_usd=0.0, latency_ms=1.0,
    )
    recording = _Recording()
    port = TracedModelPort(
        delegate=_Delegate(response=response),
        recorder=TraceRecorder(exporter=recording),
        context=_context(),
    )

    secret_prompt = "API_KEY=sk-live-do-not-leak-this exact evidence text"
    port.complete(role="judge", prompt=secret_prompt, schema=object)

    record = recording.records[0]
    serialized = repr(record.attributes)
    assert secret_prompt not in serialized
    assert "sk-live-do-not-leak-this" not in serialized
    # Only the digest of the model's own already-trusted output crosses into the span, not an
    # arbitrary raw provider payload.
    assert "content_sha256" in record.attributes


def test_a_delegate_failure_propagates_unchanged_and_still_emits_a_failed_span() -> None:
    recording = _Recording()
    port = TracedModelPort(
        delegate=_Delegate(response=RuntimeError("subscription CLI exceeded its timeout")),
        recorder=TraceRecorder(exporter=recording),
        context=_context(),
    )

    with pytest.raises(RuntimeError, match="exceeded its timeout"):
        port.complete(role="judge", prompt="text", schema=object)

    assert len(recording.records) == 1
    assert recording.records[0].outcome == "failed"


def test_each_call_gets_its_own_span_id_but_shares_one_trace_id() -> None:
    response = _FakeResponse(
        role="extractor", provider="OpenAI", model="gpt-5.6-luna", version="2026-09-10",
        output={}, tokens_in=1, tokens_out=1, cost_usd=0.0, latency_ms=1.0,
    )
    recording = _Recording()
    port = TracedModelPort(
        delegate=_Delegate(response=response),
        recorder=TraceRecorder(exporter=recording),
        context=_context(agent="producer"),
    )

    port.complete(role="extractor", prompt="a", schema=object)
    port.complete(role="extractor", prompt="b", schema=object)

    assert len(recording.records) == 2
    first, second = recording.records
    assert first.trace_id == second.trace_id
    assert first.span_id != second.span_id


def test_a_judge_verdict_emits_one_span_carrying_the_real_judge_identity_and_outcome() -> None:
    verdict = {
        "verdict": "entailed",
        "judged_against": "original",
        "judge_provider": "Anthropic",
        "judge_model": "claude-haiku-4-5-20251001",
        "judge_model_version": "2025-10-01",
    }
    recording = _Recording()
    port = TracedModelPort(
        delegate=_JudgeDelegate(verdict=verdict),
        recorder=TraceRecorder(exporter=recording),
        context=_context(),
    )

    result = port.judge(
        claim={"predicate": "DIRECTOR_OF"}, proposal={"quoted_text": "secret span text"}
    )

    assert result == verdict
    assert len(recording.records) == 1
    record = recording.records[0]
    assert record.linkage.role == "judge"
    assert record.outcome == "success"
    assert record.attributes["gen_ai.provider.name"] == "Anthropic"
    assert record.attributes["gen_ai.request.model"] == "claude-haiku-4-5-20251001"
    serialized = repr(record.attributes)
    assert "secret span text" not in serialized


def test_a_judge_failure_propagates_unchanged_and_still_emits_a_failed_span() -> None:
    recording = _Recording()
    port = TracedModelPort(
        delegate=_JudgeDelegate(verdict=RuntimeError("judge quota exhausted")),
        recorder=TraceRecorder(exporter=recording),
        context=_context(),
    )

    with pytest.raises(RuntimeError, match="quota exhausted"):
        port.judge(claim={}, proposal={})

    assert len(recording.records) == 1
    assert recording.records[0].outcome == "failed"
    assert recording.records[0].linkage.role == "judge"
