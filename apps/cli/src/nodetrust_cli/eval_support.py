"""Shared plumbing for `nodetrust eval *` commands: Langfuse is their sole recorder.

Every `eval` command exports its spans and links its dataset items to Langfuse and nothing
else — no local Postgres duplicate. That used to exist (an `ExperimentTraceExporter` writing to
`packages/storage/src/nodetrust_storage/experiments.py`'s registry, read back by a `/evals` web
page) but it only ever re-implemented what Langfuse already does, without exercising that
registry's actual reason to exist (EVAL-006/ADR-0026: joining run metrics to the fact graph in
one SQL query, which Langfuse structurally cannot do). Since nothing here does that join either,
duplicating storage bought nothing but two places to look. The registry module itself is
untouched and still available for a future consumer that actually needs that join.

Because Langfuse is now the only record of a run, every `eval` command fails closed (raises
`LangfuseNotConfiguredError`) rather than silently running and recording nothing when
`LANGFUSE_PUBLIC_KEY`/`LANGFUSE_SECRET_KEY` are unset.

Kept free of module-level imports of `nodetrust_observability`: under the scrubbed,
PYTHONPATH-only subprocess environment some of this CLI's own tests construct, this package's
editable install resolves as a broken namespace package for any of its submodules — and
`main.py` imports every `eval_*` module unconditionally, so a module-level import here would
break commands that have nothing to do with evaluation.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Sequence
from typing import Any


def digest(material: str) -> str:
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class LangfuseNotConfiguredError(RuntimeError):
    """Langfuse is the sole recorder for `eval` commands; without it, nothing is recorded."""


def _require_credentials() -> tuple[str, str, str]:
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY")
    if not public_key or not secret_key:
        raise LangfuseNotConfiguredError(
            "LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are required: Langfuse is the only "
            "place `eval` commands record traces and results. Log into your Langfuse project "
            "(default http://127.0.0.1:3000), copy its API keys from Settings -> API Keys, and "
            "export both (LANGFUSE_BASE_URL only if not running on the default address)."
        )
    base_url = os.environ.get("LANGFUSE_BASE_URL", "http://127.0.0.1:3000")
    return base_url, public_key, secret_key


def build_recorder(*, trace_name: str, tags: Sequence[str]) -> Any:
    """The one `TraceRecorder` for an `eval` command's whole run, exporting to Langfuse only.

    `trace_name`/`tags` identify which kind of evaluation produced a trace — with Langfuse as
    the sole record, its own Traces list is the one place an operator tells
    `research-agent-canary` runs apart from `daily-ingestion-refresh` ones, so every caller must
    set both rather than let a trace's name default to its last span's bare role.
    """

    from nodetrust_observability.langfuse import HttpLangfuseIngestionClient, LangfuseExporter
    from nodetrust_observability.tracing import TraceRecorder

    base_url, public_key, secret_key = _require_credentials()
    client = HttpLangfuseIngestionClient(
        base_url=base_url, public_key=public_key, secret_key=secret_key,
        environment="nodetrust-dev", trace_name=trace_name, tags=tags,
    )
    return TraceRecorder(exporter=LangfuseExporter(client=client))


def dataset_client() -> Any:
    """The Langfuse Dataset client, so repeated runs land as comparable dataset runs rather
    than an ever-growing flat trace list. Same required credentials as `build_recorder`.
    """

    from nodetrust_observability.langfuse import LangfuseDatasetClient

    base_url, public_key, secret_key = _require_credentials()
    return LangfuseDatasetClient(base_url=base_url, public_key=public_key, secret_key=secret_key)


__all__ = [
    "LangfuseNotConfiguredError",
    "build_recorder",
    "dataset_client",
    "digest",
]
