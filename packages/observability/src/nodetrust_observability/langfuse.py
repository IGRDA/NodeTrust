"""Thin optional adapter for a self-hosted Langfuse-compatible client."""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Protocol, cast
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .tracing import TraceRecord


class LangfuseClient(Protocol):
    def create_event(self, **fields: object) -> object: ...


class LangfuseExporter:
    """Export safe trace metadata; client construction and transport remain injected."""

    def __init__(self, *, client: LangfuseClient) -> None:
        if not callable(getattr(client, "create_event", None)):
            raise TypeError("client must implement create_event")
        self._client = client

    def export(self, record: object) -> None:
        if not isinstance(record, TraceRecord):
            raise TypeError("record must be TraceRecord")
        self._client.create_event(
            trace_id=record.trace_id,
            span_id=record.span_id,
            operation=record.operation,
            started_at=record.started_at.isoformat(),
            ended_at=record.ended_at.isoformat(),
            attributes=dict(record.attributes),
        )


class LangfuseIngestionError(RuntimeError):
    """The ingestion API rejected a batch, or was unreachable."""


class HttpLangfuseIngestionClient:
    """A real `LangfuseClient` against Langfuse's public ingestion API — the stable wire
    contract every first-party SDK ultimately sends, not the Python SDK's own surface (which
    has no `create_event` matching this shape: its real `create_event` creates a single
    instantaneous OTEL "event" observation with no explicit start/end pair, so it cannot carry
    a `TraceRecord`'s real duration at all). One batch of two events — `trace-create` then
    `span-create` — groups every span under one durable trace per `trace_id`, resubmitted
    idempotently: Langfuse's ingestion upserts on the event's own `id`.
    """

    def __init__(
        self,
        *,
        base_url: str,
        public_key: str,
        secret_key: str,
        environment: str = "default",
        timeout_seconds: float = 10.0,
        trace_name: str | None = None,
        tags: Sequence[str] = (),
    ) -> None:
        """`trace_name`/`tags` identify *what kind of run* every span this client exports
        belongs to (e.g. "research-agent-canary" vs "daily-ingestion-refresh") — with Langfuse
        as the only place these runs are recorded, its own Traces list is the one place an
        operator tells them apart, so a caller running more than one kind of evaluation should
        always set both rather than let every trace default to its last span's bare role name.
        """

        if not base_url or not public_key or not secret_key:
            raise ValueError("base_url, public_key, and secret_key are all required")
        self._base_url = base_url.rstrip("/")
        credential = f"{public_key}:{secret_key}".encode("utf-8")
        self._authorization = "Basic " + base64.b64encode(credential).decode("ascii")
        self._environment = environment
        self._timeout_seconds = timeout_seconds
        self._trace_name = trace_name
        self._tags = tuple(tags)

    def create_event(self, **fields: object) -> object:
        trace_id = _required_str(fields, "trace_id")
        span_id = _required_str(fields, "span_id")
        operation = _required_str(fields, "operation")
        started_at = _required_str(fields, "started_at")
        ended_at = _required_str(fields, "ended_at")
        attributes = fields.get("attributes")
        if not isinstance(attributes, Mapping):
            raise TypeError("attributes must be a mapping")

        # `outcome_detail` and `public_input` are the two attributes a caller has explicitly
        # attested are safe to surface unredacted (see their docstrings in
        # `nodetrust_observability.tracing`) — a judge verdict and its curated evidence, not raw
        # model output or the full prompt. Both the trace and its span carry them as `output` and
        # `input` so a run is legible without opening a nested observation, and so a Dataset Run's
        # own Input/Output columns are actually populated instead of `null`.
        outcome_detail = attributes.get("outcome_detail")
        output = dict(cast(Mapping[str, object], outcome_detail)) if isinstance(
            outcome_detail, Mapping
        ) and outcome_detail else None
        public_input = attributes.get("public_input")
        trace_input = dict(cast(Mapping[str, object], public_input)) if isinstance(
            public_input, Mapping
        ) and public_input else None

        events: list[dict[str, object]] = [
            {
                "id": str(uuid.uuid4()),
                "timestamp": started_at,
                "type": "trace-create",
                "body": {
                    "id": trace_id,
                    "timestamp": started_at,
                    "name": self._trace_name or cast(str, attributes.get("role", operation)),
                    "environment": self._environment,
                    "input": trace_input,
                    "output": output,
                    "tags": list(self._tags) if self._tags else None,
                    "metadata": {
                        "config_hash": attributes.get("config_hash"),
                        "run_id": attributes.get("run_id"),
                    },
                },
            },
            {
                "id": str(uuid.uuid4()),
                "timestamp": ended_at,
                "type": "span-create",
                "body": {
                    "id": span_id,
                    "traceId": trace_id,
                    "environment": self._environment,
                    "name": operation,
                    "startTime": started_at,
                    "endTime": ended_at,
                    "input": trace_input,
                    "output": output,
                    "level": "ERROR" if attributes.get("outcome") == "failed" else "DEFAULT",
                    "metadata": dict(attributes),
                },
            },
        ]
        if isinstance(outcome_detail, Mapping) and isinstance(
            outcome_detail.get("verdict"), str
        ):
            events.append(
                {
                    "id": str(uuid.uuid4()),
                    "timestamp": ended_at,
                    "type": "score-create",
                    "body": {
                        "id": str(uuid.uuid4()),
                        "traceId": trace_id,
                        "observationId": span_id,
                        "name": "entailment",
                        "value": outcome_detail["verdict"],
                        "dataType": "CATEGORICAL",
                    },
                }
            )
        return self._post("/api/public/ingestion", {"batch": events})

    def _post(self, path: str, body: Mapping[str, object]) -> Mapping[str, object]:
        request = Request(
            f"{self._base_url}{path}",
            data=json.dumps(body, default=str).encode("utf-8"),
            headers={
                "Authorization": self._authorization,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=self._timeout_seconds) as response:
                content = response.read()
        except HTTPError as error:
            raise LangfuseIngestionError(
                f"Langfuse ingestion returned HTTP {error.code}"
            ) from error
        except URLError as error:
            raise LangfuseIngestionError("Langfuse ingestion request failed") from error
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as error:
            raise LangfuseIngestionError("Langfuse ingestion response is not valid JSON") from error
        if not isinstance(parsed, dict):
            raise LangfuseIngestionError("Langfuse ingestion response must be one JSON object")
        return cast(Mapping[str, object], parsed)


def _required_str(fields: Mapping[str, object], name: str) -> str:
    value = fields.get(name)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _authorization_header(*, public_key: str, secret_key: str) -> str:
    credential = f"{public_key}:{secret_key}".encode("utf-8")
    return "Basic " + base64.b64encode(credential).decode("ascii")


class LangfuseDatasetClient:
    """Manage Langfuse Datasets: a named, fixed set of test-case items with expected outputs, so
    a run's traces can be scored against a known answer and compared with other runs over time —
    distinct from `HttpLangfuseIngestionClient`, which only ever appends spans with no notion of
    "the same test case, run again". Verified directly against a live server's own
    `/generated/api/openapi.yml`, not assumed from documentation (the endpoints live under
    `/api/public/v2/datasets`, not `/api/public/datasets` — an easy wrong guess).
    """

    def __init__(
        self,
        *,
        base_url: str,
        public_key: str,
        secret_key: str,
        timeout_seconds: float = 10.0,
    ) -> None:
        if not base_url or not public_key or not secret_key:
            raise ValueError("base_url, public_key, and secret_key are all required")
        self._base_url = base_url.rstrip("/")
        self._authorization = _authorization_header(public_key=public_key, secret_key=secret_key)
        self._timeout_seconds = timeout_seconds

    def ensure_dataset(self, *, name: str, description: str | None = None) -> Mapping[str, object]:
        """Idempotent: returns the existing dataset if one by this name is already there."""
        existing = self._get(f"/api/public/v2/datasets/{name}")
        if existing is not None:
            return existing
        return self._request(
            "/api/public/v2/datasets", method="POST", body={"name": name, "description": description}
        )

    def upsert_item(
        self,
        *,
        dataset_name: str,
        item_id: str,
        item_input: Mapping[str, object],
        expected_output: Mapping[str, object] | None = None,
        metadata: Mapping[str, object] | None = None,
    ) -> Mapping[str, object]:
        """Dataset items upsert on `id` (per Langfuse's own contract) — safe to call every run."""
        body: dict[str, object] = {
            "datasetName": dataset_name,
            "id": item_id,
            "input": dict(item_input),
        }
        if expected_output is not None:
            body["expectedOutput"] = dict(expected_output)
        if metadata is not None:
            body["metadata"] = dict(metadata)
        return self._request("/api/public/dataset-items", method="POST", body=body)

    def link_run_item(
        self,
        *,
        run_name: str,
        dataset_item_id: str,
        trace_id: str,
        observation_id: str | None = None,
    ) -> Mapping[str, object]:
        """Attach one already-recorded trace to one dataset item under one named run."""
        body: dict[str, object] = {
            "runName": run_name,
            "datasetItemId": dataset_item_id,
            "traceId": trace_id,
        }
        if observation_id is not None:
            body["observationId"] = observation_id
        return self._request("/api/public/dataset-run-items", method="POST", body=body)

    def _get(self, path: str) -> Mapping[str, object] | None:
        try:
            return self._request(path, method="GET", body=None)
        except LangfuseIngestionError as error:
            if "HTTP 404" in str(error):
                return None
            raise

    def _request(
        self, path: str, *, method: str, body: Mapping[str, object] | None
    ) -> Mapping[str, object]:
        request = Request(
            f"{self._base_url}{path}",
            data=None if body is None else json.dumps(body, default=str).encode("utf-8"),
            headers={
                "Authorization": self._authorization,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method=method,
        )
        try:
            with urlopen(request, timeout=self._timeout_seconds) as response:
                content = response.read()
        except HTTPError as error:
            raise LangfuseIngestionError(
                f"Langfuse dataset request returned HTTP {error.code}"
            ) from error
        except URLError as error:
            raise LangfuseIngestionError("Langfuse dataset request failed") from error
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as error:
            raise LangfuseIngestionError("Langfuse dataset response is not valid JSON") from error
        if not isinstance(parsed, dict):
            raise LangfuseIngestionError("Langfuse dataset response must be one JSON object")
        return cast(Mapping[str, object], parsed)
