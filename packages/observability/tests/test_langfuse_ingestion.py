"""HttpLangfuseIngestionClient: the real wire contract, not a guessed SDK method shape.

The Python SDK's own `create_event` creates an instantaneous OTEL "event" with no start/end
pair — it cannot carry a `TraceRecord`'s real duration. This is the actual reason
`LangfuseExporter` needed a purpose-built client rather than the SDK's `Langfuse` instance
directly: found by calling the real SDK, not by reading its docstring.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
from nodetrust_observability.langfuse import (
    HttpLangfuseIngestionClient,
    LangfuseDatasetClient,
    LangfuseExporter,
    LangfuseIngestionError,
)
from nodetrust_observability.tracing import ModelUsage, SpanInput, TraceLinkage, TraceRecorder

_CONFIG_HASH = "a" * 64


def _span(
    *,
    outcome: str = "success",
    outcome_detail: dict[str, object] | None = None,
    public_input: dict[str, object] | None = None,
) -> SpanInput:
    started = datetime(2026, 9, 14, 9, 0, 0, tzinfo=UTC)
    ended = datetime(2026, 9, 14, 9, 0, 12, tzinfo=UTC)
    return SpanInput(
        trace_id=uuid4().hex,
        span_id=uuid4().hex[:16],
        parent_span_id=None,
        linkage=TraceLinkage(
            run_id=str(uuid4()),
            config_hash=_CONFIG_HASH,
            sim_date="2026-09-14",
            role="judge",
            agent="committer",
            entity_id=None,
        ),
        operation="judge.entailment",
        adapter="claude_cli",
        prompt_version="m1-judge-v1",
        tool_name=None,
        started_at=started,
        ended_at=ended,
        outcome=outcome,
        usage=ModelUsage(
            provider="anthropic", model="claude-haiku-4-5-20251001", model_version="2025-10-01",
            tokens_in=0, tokens_out=0, cost_usd=0.0, latency_ms=12000,
        ),
        content={"prompt_sha256": "b" * 64},
        outcome_detail={} if outcome_detail is None else outcome_detail,
        public_input={} if public_input is None else public_input,
    )


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_a_real_span_becomes_a_trace_and_a_span_ingestion_event() -> None:
    client = HttpLangfuseIngestionClient(
        base_url="http://langfuse.local", public_key="pk-test", secret_key="sk-test",
    )
    captured: dict[str, Any] = {}

    def fake_urlopen(request: Any, timeout: float) -> _FakeResponse:
        captured["url"] = request.full_url
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.data)
        return _FakeResponse(json.dumps({"successes": [], "errors": []}).encode("utf-8"))

    span = _span()
    recorder = TraceRecorder(exporter=LangfuseExporter(client=client))

    with patch("nodetrust_observability.langfuse.urlopen", fake_urlopen):
        recorder.record(span)

    assert captured["url"] == "http://langfuse.local/api/public/ingestion"
    assert captured["headers"]["Authorization"].startswith("Basic ")
    events = captured["body"]["batch"]
    assert [event["type"] for event in events] == ["trace-create", "span-create"]

    trace_event, span_event = events
    assert trace_event["body"]["id"] == span.trace_id
    assert trace_event["body"]["name"] == "judge"

    assert span_event["body"]["id"] == span.span_id
    assert span_event["body"]["traceId"] == span.trace_id
    assert span_event["body"]["name"] == "judge.entailment"
    assert span_event["body"]["startTime"] == span.started_at.isoformat()
    assert span_event["body"]["endTime"] == span.ended_at.isoformat()
    assert span_event["body"]["level"] == "DEFAULT"
    # Content is never sent raw — only the hash the tracer already computed over it.
    content_hash = span_event["body"]["metadata"]["content_sha256"]
    assert isinstance(content_hash, str) and len(content_hash) == 64
    assert "prompt_sha256" not in json.dumps(span_event)


def test_trace_name_and_tags_identify_which_kind_of_run_this_is() -> None:
    """With Langfuse as the sole record of a run (no more Postgres registry fallback), an
    operator running more than one kind of evaluation needs the Traces list itself to say which
    is which, not just each span's bare role name.
    """

    client = HttpLangfuseIngestionClient(
        base_url="http://langfuse.local", public_key="pk-test", secret_key="sk-test",
        trace_name="daily-ingestion-refresh", tags=["daily-ingestion", "corpus-refresh"],
    )
    captured: dict[str, Any] = {}

    def fake_urlopen(request: Any, timeout: float) -> _FakeResponse:
        captured["body"] = json.loads(request.data)
        return _FakeResponse(json.dumps({"successes": [], "errors": []}).encode("utf-8"))

    recorder = TraceRecorder(exporter=LangfuseExporter(client=client))

    with patch("nodetrust_observability.langfuse.urlopen", fake_urlopen):
        recorder.record(_span())

    trace_event = captured["body"]["batch"][0]
    assert trace_event["body"]["name"] == "daily-ingestion-refresh"
    assert trace_event["body"]["tags"] == ["daily-ingestion", "corpus-refresh"]


def test_a_failed_span_is_reported_at_error_level() -> None:
    client = HttpLangfuseIngestionClient(
        base_url="http://langfuse.local", public_key="pk-test", secret_key="sk-test",
    )
    captured: dict[str, Any] = {}

    def fake_urlopen(request: Any, timeout: float) -> _FakeResponse:
        captured["body"] = json.loads(request.data)
        return _FakeResponse(json.dumps({"successes": [], "errors": []}).encode("utf-8"))

    recorder = TraceRecorder(exporter=LangfuseExporter(client=client))

    with patch("nodetrust_observability.langfuse.urlopen", fake_urlopen):
        recorder.record(_span(outcome="failed"))

    assert captured["body"]["batch"][1]["body"]["level"] == "ERROR"


def test_an_unreachable_endpoint_raises_a_typed_ingestion_error() -> None:
    from urllib.error import URLError

    client = HttpLangfuseIngestionClient(
        base_url="http://langfuse.local", public_key="pk-test", secret_key="sk-test",
    )
    recorder = TraceRecorder(exporter=LangfuseExporter(client=client))

    def failing_urlopen(request: Any, timeout: float) -> _FakeResponse:
        raise URLError("connection refused")

    with patch("nodetrust_observability.langfuse.urlopen", failing_urlopen), pytest.raises(
        LangfuseIngestionError
    ):
        recorder.record(_span())


@pytest.mark.parametrize(
    ("kwargs", "missing"),
    [
        ({"base_url": "", "public_key": "pk", "secret_key": "sk"}, "base_url"),
        ({"base_url": "http://x", "public_key": "", "secret_key": "sk"}, "public_key"),
        ({"base_url": "http://x", "public_key": "pk", "secret_key": ""}, "secret_key"),
    ],
)
def test_construction_requires_every_credential(kwargs: dict[str, str], missing: str) -> None:
    with pytest.raises(ValueError, match=missing.split("_")[0]):
        HttpLangfuseIngestionClient(
            base_url=kwargs["base_url"],
            public_key=kwargs["public_key"],
            secret_key=kwargs["secret_key"],
        )


def test_a_judge_verdict_becomes_visible_output_and_a_categorical_score() -> None:
    """The gap a real operator hit: traces with `null`/`null` input/output and no evaluation
    signal at all, because nothing populated them. `outcome_detail` is the attested-safe channel
    (see `tracing.py`) that fixes this — surfaced as `output` on both trace and span, and as a
    Langfuse Score so the verdict is native evaluation data, not just buried metadata.
    """
    client = HttpLangfuseIngestionClient(
        base_url="http://langfuse.local", public_key="pk-test", secret_key="sk-test",
    )
    captured: dict[str, Any] = {}

    def fake_urlopen(request: Any, timeout: float) -> _FakeResponse:
        captured["body"] = json.loads(request.data)
        return _FakeResponse(json.dumps({"successes": [], "errors": []}).encode("utf-8"))

    span = _span(outcome_detail={"verdict": "entailed", "span_label": "wide"})
    recorder = TraceRecorder(exporter=LangfuseExporter(client=client))

    with patch("nodetrust_observability.langfuse.urlopen", fake_urlopen):
        recorder.record(span)

    batch = captured["body"]["batch"]
    types = [event["type"] for event in batch]
    assert types == ["trace-create", "span-create", "score-create"]

    trace_event, span_event, score_event = batch
    assert trace_event["body"]["output"] == {"verdict": "entailed", "span_label": "wide"}
    assert span_event["body"]["output"] == {"verdict": "entailed", "span_label": "wide"}

    assert score_event["body"]["traceId"] == span.trace_id
    assert score_event["body"]["observationId"] == span.span_id
    assert score_event["body"]["name"] == "entailment"
    assert score_event["body"]["value"] == "entailed"
    assert score_event["body"]["dataType"] == "CATEGORICAL"


def test_ensure_dataset_creates_when_missing_and_reuses_when_present() -> None:
    client = LangfuseDatasetClient(
        base_url="http://langfuse.local", public_key="pk-test", secret_key="sk-test",
    )
    calls: list[str] = []

    def fake_urlopen(request: Any, timeout: float) -> _FakeResponse:
        calls.append(request.get_method())
        if request.get_method() == "GET":
            from urllib.error import HTTPError

            raise HTTPError(request.full_url, 404, "Not Found", None, None)  # type: ignore[arg-type]
        return _FakeResponse(
            json.dumps({"id": "ds-1", "name": "probe", "projectId": "p"}).encode("utf-8")
        )

    with patch("nodetrust_observability.langfuse.urlopen", fake_urlopen):
        created = client.ensure_dataset(name="probe", description="a probe dataset")

    assert calls == ["GET", "POST"]
    assert created["id"] == "ds-1"


def test_ensure_dataset_does_not_post_when_it_already_exists() -> None:
    client = LangfuseDatasetClient(
        base_url="http://langfuse.local", public_key="pk-test", secret_key="sk-test",
    )
    calls: list[str] = []

    def fake_urlopen(request: Any, timeout: float) -> _FakeResponse:
        calls.append(request.get_method())
        return _FakeResponse(
            json.dumps({"id": "ds-1", "name": "probe", "projectId": "p"}).encode("utf-8")
        )

    with patch("nodetrust_observability.langfuse.urlopen", fake_urlopen):
        client.ensure_dataset(name="probe")

    assert calls == ["GET"]


def test_upsert_item_sends_the_upsert_shape_langfuse_requires() -> None:
    client = LangfuseDatasetClient(
        base_url="http://langfuse.local", public_key="pk-test", secret_key="sk-test",
    )
    captured: dict[str, Any] = {}

    def fake_urlopen(request: Any, timeout: float) -> _FakeResponse:
        captured["body"] = json.loads(request.data)
        return _FakeResponse(json.dumps({"id": "wide-span"}).encode("utf-8"))

    with patch("nodetrust_observability.langfuse.urlopen", fake_urlopen):
        client.upsert_item(
            dataset_name="probe",
            item_id="wide-span",
            item_input={"claim": {"predicate": "DIRECTOR_OF"}},
            expected_output={"verdict": "entailed"},
            metadata={"span_label": "wide"},
        )

    assert captured["body"] == {
        "datasetName": "probe",
        "id": "wide-span",
        "input": {"claim": {"predicate": "DIRECTOR_OF"}},
        "expectedOutput": {"verdict": "entailed"},
        "metadata": {"span_label": "wide"},
    }


def test_link_run_item_sends_the_run_linkage_shape_langfuse_requires() -> None:
    client = LangfuseDatasetClient(
        base_url="http://langfuse.local", public_key="pk-test", secret_key="sk-test",
    )
    captured: dict[str, Any] = {}

    def fake_urlopen(request: Any, timeout: float) -> _FakeResponse:
        captured["body"] = json.loads(request.data)
        return _FakeResponse(json.dumps({"id": "run-item-1"}).encode("utf-8"))

    with patch("nodetrust_observability.langfuse.urlopen", fake_urlopen):
        client.link_run_item(
            run_name="claude-haiku@abcd1234",
            dataset_item_id="wide-span",
            trace_id="a" * 32,
            observation_id="b" * 16,
        )

    assert captured["body"] == {
        "runName": "claude-haiku@abcd1234",
        "datasetItemId": "wide-span",
        "traceId": "a" * 32,
        "observationId": "b" * 16,
    }


def test_a_span_with_no_outcome_detail_has_null_output_and_no_score() -> None:
    client = HttpLangfuseIngestionClient(
        base_url="http://langfuse.local", public_key="pk-test", secret_key="sk-test",
    )
    captured: dict[str, Any] = {}

    def fake_urlopen(request: Any, timeout: float) -> _FakeResponse:
        captured["body"] = json.loads(request.data)
        return _FakeResponse(json.dumps({"successes": [], "errors": []}).encode("utf-8"))

    recorder = TraceRecorder(exporter=LangfuseExporter(client=client))

    with patch("nodetrust_observability.langfuse.urlopen", fake_urlopen):
        recorder.record(_span())

    batch = captured["body"]["batch"]
    assert [event["type"] for event in batch] == ["trace-create", "span-create"]
    assert batch[0]["body"]["output"] is None
    assert batch[1]["body"]["output"] is None
    assert batch[0]["body"]["input"] is None
    assert batch[1]["body"]["input"] is None


def test_public_input_becomes_visible_trace_and_span_input() -> None:
    """The exact gap an operator found live: a Dataset Run's `Trace Input` column was blank on
    every row because nothing ever set `input` on the ingested trace/span, even though the same
    claim and quoted evidence were already being sent, unredacted, as the dataset item's own
    `input`. This asserts the trace's input now mirrors it, so the two are actually comparable.
    """
    client = HttpLangfuseIngestionClient(
        base_url="http://langfuse.local", public_key="pk-test", secret_key="sk-test",
    )
    captured: dict[str, Any] = {}

    def fake_urlopen(request: Any, timeout: float) -> _FakeResponse:
        captured["body"] = json.loads(request.data)
        return _FakeResponse(json.dumps({"successes": [], "errors": []}).encode("utf-8"))

    claim = {"predicate": "DIRECTOR_OF", "subject": "Tim Cook", "object": "Apple Inc."}
    recorder = TraceRecorder(exporter=LangfuseExporter(client=client))

    with patch("nodetrust_observability.langfuse.urlopen", fake_urlopen):
        recorder.record(_span(public_input={"claim": claim, "quoted_text": "Tim Cook"}))

    batch = captured["body"]["batch"]
    trace_event, span_event = batch
    expected_input = {"claim": claim, "quoted_text": "Tim Cook"}
    assert trace_event["body"]["input"] == expected_input
    assert span_event["body"]["input"] == expected_input
