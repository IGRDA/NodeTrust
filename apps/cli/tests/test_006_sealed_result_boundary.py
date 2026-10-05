"""T052: the CLI and the eval package share one strict sealed-result ingestion shape.

Closes `006-RH-027`: `RuntimeScorer.score()` used to `json.loads` an external sealed-scorer
subprocess's stdout with only a weak dict-shape check, entirely bypassing
`nodetrust_evals.ingest_sealed_result` — a strict, closed-shape validator built for exactly this
untrusted boundary but never wired to it. This drives the real subprocess path end to end: a
real (fake) scorer executable, invoked exactly as production does, its output validated by the
real package function, not a re-implementation of its rules in the CLI.
"""

from __future__ import annotations

import json
import stat
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest
from nodetrust_cli.runtime import RuntimeCommandError, RuntimeScorer

_RUN_ID = "11111111-1111-4111-8111-111111111111"


def _valid_sealed_result() -> dict[str, object]:
    return {
        "schema_version": "1.0.0",
        "run_id": _RUN_ID,
        "dataset_version": "sealed-2026-09",
        "metrics": [
            {
                "name": "evidence_presence_rate",
                "value": 1.0,
                "tier": "T3",
                "quadrant": "①",
                "passed": True,
            }
        ],
        "failure_categories": {"resolution_abstention": 3},
    }


def _fake_scorer(tmp_path: Path, *, stdout: str, exit_code: int = 0) -> Path:
    script = tmp_path / "fake-sealed-scorer.sh"
    script.write_text(
        textwrap.dedent(
            f"""\
            #!/bin/sh
            cat <<'PAYLOAD'
            {stdout}
            PAYLOAD
            exit {exit_code}
            """
        ),
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


@pytest.fixture
def _scorer_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("NODETRUST_EVAL_SCORE_TIMEOUT_SECONDS", "5")
    yield
    monkeypatch.delenv("NODETRUST_EVAL_SCORE_EXECUTABLE", raising=False)


def test_a_valid_sealed_result_round_trips_through_the_real_strict_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _scorer_env: None
) -> None:
    executable = _fake_scorer(tmp_path, stdout=json.dumps(_valid_sealed_result()))
    monkeypatch.setenv("NODETRUST_EVAL_SCORE_EXECUTABLE", str(executable))

    result = RuntimeScorer().score(run_artifact="/opaque/run-artifacts/run-1.json")

    assert result["schema_version"] == "1.0.0"
    assert result["run_id"] == _RUN_ID
    metrics = result["metrics"]
    assert isinstance(metrics, list)
    assert metrics[0]["tier"] == "T3"
    assert metrics[0]["quadrant"] == "①"


@pytest.mark.parametrize(
    "corruption",
    [
        "extra_field",
        "wrong_tier",
        "duplicate_metric_name",
        "case_level_field",
        "not_json",
    ],
)
def test_a_malformed_sealed_result_is_rejected_before_it_reaches_the_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _scorer_env: None, corruption: str
) -> None:
    payload = _valid_sealed_result()
    if corruption == "extra_field":
        payload["n_cases"] = 9
    elif corruption == "wrong_tier":
        metrics = payload["metrics"]
        assert isinstance(metrics, list)
        metrics[0]["tier"] = "T0"
    elif corruption == "duplicate_metric_name":
        metrics = payload["metrics"]
        assert isinstance(metrics, list)
        metrics.append(dict(metrics[0]))
    elif corruption == "case_level_field":
        payload["gold_facts"] = ["should never appear here"]
    stdout = "not valid json at all" if corruption == "not_json" else json.dumps(payload)

    executable = _fake_scorer(tmp_path, stdout=stdout)
    monkeypatch.setenv("NODETRUST_EVAL_SCORE_EXECUTABLE", str(executable))

    with pytest.raises(RuntimeCommandError, match="validation"):
        RuntimeScorer().score(run_artifact="/opaque/run-artifacts/run-1.json")


def test_a_nonzero_exit_is_still_reported_before_any_json_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _scorer_env: None
) -> None:
    executable = _fake_scorer(tmp_path, stdout="", exit_code=1)
    monkeypatch.setenv("NODETRUST_EVAL_SCORE_EXECUTABLE", str(executable))

    with pytest.raises(RuntimeCommandError, match="exited 1"):
        RuntimeScorer().score(run_artifact="/opaque/run-artifacts/run-1.json")
