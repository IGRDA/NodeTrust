"""T063/T064: `nodetrust brain cycle`'s real composition, end to end.

Drives `RuntimeServices.brain_cycle` — not a fake `DueRunPort`/`DiagnosisPort` (that's
`test_brain_cycle.py`'s job, at the CLI-grammar layer) — against a real, disposable PostgreSQL
database and a real JSONL trace file. `nodetrust_api` is provisioned NOLOGIN by the base
migrations; this file grants it a throwaway LOGIN password on the disposable database only,
exactly mirroring what a real deployment's bootstrap already does in production (migration 0001's
own comment: "existing service identities may already have been provisioned with LOGIN by the
deployment bootstrap").
"""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import uuid4

import psycopg
import pytest
from nodetrust_observability import (
    JsonlTraceExporter,
    ModelUsage,
    SpanInput,
    TraceLinkage,
    TraceRecorder,
)
from psycopg.conninfo import make_conninfo

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

read_fixture = importlib.import_module("packages.storage.tests.integration.test_m1_read_models")
storage = importlib.import_module("nodetrust_storage")

_API_PASSWORD = "brain-cycle-live-test-password"  # noqa: S105 -- throwaway, disposable-DB only
_CONFIG_HASH = "c" * 64


def _mark_completed(database_url: str, run_id: object) -> None:
    with psycopg.connect(database_url) as connection:
        connection.execute(
            "UPDATE public.research_runs "
            "SET status = 'completed', "
            "    completed_at = now(), "
            "    state = jsonb_set(state, '{state}', '\"completed\"') "
            "WHERE run_id = %s",
            (run_id,),
        )
        connection.commit()


def _grant_api_login(database_url: str) -> str:
    with psycopg.connect(database_url, autocommit=True) as connection:
        connection.execute(
            psycopg.sql.SQL("ALTER ROLE nodetrust_api LOGIN PASSWORD {}").format(
                psycopg.sql.Literal(_API_PASSWORD)
            )
        )
    return make_conninfo(database_url, user="nodetrust_api", password=_API_PASSWORD)


def _write_failed_span(path: Path, *, run_id: str) -> None:
    started = datetime(2026, 9, 17, 9, 0, 0, tzinfo=UTC)
    ended = datetime(2026, 9, 17, 9, 0, 3, tzinfo=UTC)
    recorder = TraceRecorder(exporter=JsonlTraceExporter(path))
    recorder.record(
        SpanInput(
            trace_id=uuid4().hex,
            span_id=uuid4().hex[:16],
            parent_span_id=None,
            linkage=TraceLinkage(
                run_id=run_id,
                config_hash=_CONFIG_HASH,
                sim_date="2026-09-17",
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
            outcome="failed",
            usage=ModelUsage(
                provider="anthropic",
                model="claude-haiku-4-5-20251001",
                model_version="2025-10-01",
                tokens_in=0,
                tokens_out=0,
                cost_usd=0.0,
                latency_ms=3000,
            ),
            content={"prompt_sha256": "d" * 64},
        )
    )


@pytest.fixture
def _brain_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("NODETRUST_BRAIN_DATABASE_URL", raising=False)
    monkeypatch.delenv("NODETRUST_BRAIN_TRACE_PATH", raising=False)
    yield


def test_brain_cycle_proposes_from_a_real_completed_run_and_a_real_failed_span(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _brain_environment: None
) -> None:
    if os.environ.get("NODETRUST_TEST_DATABASE_URL") is None:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for PostgreSQL integration tests")

    from nodetrust_cli.runtime import RuntimeServices

    with read_fixture._knowledge_scenario() as (database_url, _scenario):
        _mark_completed(database_url, read_fixture.RUN_ID)
        api_url = _grant_api_login(database_url)

        trace_path = tmp_path / "traces" / "committer.jsonl"
        _write_failed_span(trace_path, run_id=str(read_fixture.RUN_ID))

        monkeypatch.setenv("NODETRUST_BRAIN_DATABASE_URL", api_url)
        monkeypatch.setenv("NODETRUST_BRAIN_TRACE_PATH", str(trace_path))

        result = RuntimeServices().brain_cycle(max_runs_per_cycle=10)

    assert cast(int, result["runs_examined"]) >= 1
    assert result["state"] == "proposed"
    proposals = result["proposals"]
    assert isinstance(proposals, list)
    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal["run_id"] == str(read_fixture.RUN_ID)
    assert proposal["owner_package"] == "apps/worker"
    assert proposal["change_key"] == "OBS-900"
    assert proposal["diagnostic_model"] == {
        "provider": "anthropic",
        "model": "claude-haiku-4-5-20251001",
        "version": "2025-10-01",
    }


def test_brain_cycle_reports_unchanged_when_no_run_has_a_failed_span(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _brain_environment: None
) -> None:
    if os.environ.get("NODETRUST_TEST_DATABASE_URL") is None:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for PostgreSQL integration tests")

    from nodetrust_cli.runtime import RuntimeServices

    with read_fixture._knowledge_scenario() as (database_url, _scenario):
        _mark_completed(database_url, read_fixture.RUN_ID)
        api_url = _grant_api_login(database_url)

        trace_path = tmp_path / "traces" / "committer.jsonl"

        monkeypatch.setenv("NODETRUST_BRAIN_DATABASE_URL", api_url)
        monkeypatch.setenv("NODETRUST_BRAIN_TRACE_PATH", str(trace_path))

        result = RuntimeServices().brain_cycle(max_runs_per_cycle=10)

    assert cast(int, result["runs_examined"]) >= 1
    assert result["state"] == "unchanged"
    assert result["proposals"] == []
