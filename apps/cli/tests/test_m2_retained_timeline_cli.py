"""Installed-CLI convergence for the retained MIL-2 timeline (T442)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SCENARIO_ID = "86000000-0000-4000-8000-000000000001"
CONFIG_PATH = REPOSITORY_ROOT / "experiments/configs/mil-2-synthetic.json"
TIMELINE_PATH = REPOSITORY_ROOT / f"experiments/scenarios/{SCENARIO_ID}.timeline.json"
RECORDINGS_ROOT = REPOSITORY_ROOT / "experiments/recordings" / SCENARIO_ID
DATES = tuple(f"2026-06-{day:02d}" for day in range(1, 8))


def _closed_environment(overrides: Mapping[str, str]) -> dict[str, str]:
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("NODETRUST_")
    }
    environment.update(overrides)
    return environment


def _invoke_retained_timeline(root: Path) -> tuple[dict[str, Any], Path, str]:
    corpus_root = root / "corpus"
    checkpoints_root = root / "checkpoints"
    corpus_root.mkdir(parents=True)
    checkpoints_root.mkdir()
    shutil.copyfile(TIMELINE_PATH, corpus_root / TIMELINE_PATH.name)

    executable = shutil.which("nodetrust")
    assert executable is not None, "the installed nodetrust console script is required"
    result = subprocess.run(
        [
            executable,
            "replay",
            "--scenario",
            SCENARIO_ID,
            "--days",
            "7",
            "--config",
            str(CONFIG_PATH),
        ],
        cwd=REPOSITORY_ROOT,
        env=_closed_environment(
            {
                "NODETRUST_REPLAY_SCENARIO_ROOT": str(corpus_root),
                "NODETRUST_REPLAY_RECORDINGS_ROOT": str(RECORDINGS_ROOT),
                "NODETRUST_REPLAY_CHECKPOINTS_ROOT": str(checkpoints_root),
                "NODETRUST_REPLAY_MAX_FILE_BYTES": "67108864",
                "NODETRUST_REPLAY_MAX_RECORDINGS": "7",
            }
        ),
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert result.returncode == 0, (
        f"retained replay exited {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert result.stderr == ""
    assert result.stdout.count("\n") == 1
    try:
        decoded: object = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        pytest.fail(f"successful retained replay did not emit one JSON object: {error}")
    assert isinstance(decoded, dict)
    payload = cast(dict[str, Any], decoded)
    assert result.stdout == json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ) + "\n"
    return payload, checkpoints_root, result.stdout


def _assert_completed_projection(payload: Mapping[str, Any], checkpoints_root: Path) -> None:
    descriptor = json.loads(TIMELINE_PATH.read_text(encoding="utf-8"))
    assert set(payload) == {
        "corpus_digest",
        "day_results",
        "next_uncommitted_date",
        "status",
    }
    assert payload["status"] == "completed"
    assert payload["corpus_digest"] == descriptor["corpus_digest"]
    assert payload["next_uncommitted_date"] is None

    raw_results = payload["day_results"]
    assert isinstance(raw_results, list)
    results = cast(list[dict[str, Any]], raw_results)
    assert [result["simulated_date"] for result in results] == list(DATES)
    assert len({result["semantic_digest"] for result in results}) == 7
    for result in results:
        assert set(result) == {"coverage", "envelope", "semantic_digest", "simulated_date"}
        assert result["coverage"] == {"missing_request_hashes": [], "status": "complete"}
        envelope = cast(dict[str, Any], result["envelope"])
        assert envelope["mode"] == "replay"
        assert envelope["status"] == "completed"
        assert envelope["semantic_digest"] == result["semantic_digest"]

    checkpoints = sorted(checkpoints_root.glob("completed-*.json"))
    assert [path.stem.removeprefix("completed-") for path in checkpoints] == list(DATES)
    by_date = {result["simulated_date"]: result for result in results}
    for checkpoint_path in checkpoints:
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        simulated_date = checkpoint["simulated_date"]
        assert checkpoint["envelope"] == by_date[simulated_date]["envelope"]
        assert checkpoint["semantic_artifact"]["status"] == "completed"

    partial_checkpoint = json.loads(
        (checkpoints_root / "completed-2026-06-04.json").read_text(encoding="utf-8")
    )
    partial_coverage = partial_checkpoint["semantic_artifact"]["coverage"]
    assert partial_coverage == [
        {
            "scope": "source:86000000-0000-4000-8000-000000000011:2026-06-04",
            "status": "partial",
        }
    ]
    assert partial_checkpoint["semantic_artifact"]["failure_categories"] == []


def test_installed_retained_timeline_preserves_partial_domain_coverage_without_a_miss(
    tmp_path: Path,
) -> None:
    """A source-dark observation is partial knowledge, not an absent replay recording."""

    first, first_checkpoints, first_stdout = _invoke_retained_timeline(tmp_path / "first")
    second, second_checkpoints, second_stdout = _invoke_retained_timeline(tmp_path / "second")

    _assert_completed_projection(first, first_checkpoints)
    _assert_completed_projection(second, second_checkpoints)
    first_days = cast(list[dict[str, Any]], first["day_results"])
    second_days = cast(list[dict[str, Any]], second["day_results"])
    assert [day["semantic_digest"] for day in first_days] == [
        day["semantic_digest"] for day in second_days
    ]
    assert [day["envelope"]["run_id"] for day in first_days] != [
        day["envelope"]["run_id"] for day in second_days
    ]
    assert first_stdout != second_stdout, "fresh replay envelopes must remain distinguishable"
