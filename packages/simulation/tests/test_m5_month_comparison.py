"""T164 EVAL-003 contract for deterministic 30-day retained replay."""

from __future__ import annotations

import importlib
import sys
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from typing import Any, cast
from uuid import UUID

_FIRST_DAY = date(2026, 6, 1)
_DAYS = 30
_TESTS_ROOT = Path(__file__).resolve().parent


def _m2_contract_helpers() -> Any:
    """Reuse the established one-day retained fixtures without a production shortcut."""

    if str(_TESTS_ROOT) not in sys.path:
        sys.path.insert(0, str(_TESTS_ROOT))
    return importlib.import_module("test_m2_replay")


def _month_day(helpers: Any, simulated_date: date) -> object:
    one_day = helpers._day_fixture(simulated_date)
    run_input = deepcopy(one_day.run_input)
    config = cast(dict[str, object], run_input["config"])
    config["config_version"] = "m5-thirty-day-v1"
    config["days"] = _DAYS
    config_hash = helpers._artifact_digest(config)
    run_input["config_hash"] = config_hash
    requests = cast(list[dict[str, object]], run_input["requests"])
    for request in requests:
        request["config_hash"] = config_hash
    responses = {
        helpers._artifact_digest(request): response
        for request, response in zip(requests, one_day.responses.values(), strict=True)
    }
    return helpers._DayFixture(
        simulated_date=simulated_date,
        run_input=run_input,
        request_hashes=tuple(sorted(responses)),
        responses=responses,
        scheduled_injections=one_day.scheduled_injections,
    )


def _month_fixture(helpers: Any) -> Any:
    return helpers._TimelineFixture(
        days=tuple(_month_day(helpers, _FIRST_DAY + timedelta(days=offset)) for offset in range(_DAYS))
    )


def _run_ids(helpers: Any, label: str) -> dict[date, UUID]:
    return {
        _FIRST_DAY + timedelta(days=offset): helpers._uuid(f"t164-{label}-{offset}")
        for offset in range(_DAYS)
    }


def _execution_orders(fixture: Any, *, reverse: bool) -> dict[date, tuple[str, str]]:
    return {
        day.simulated_date: (
            ("model.extract", "source.fetch")
            if reverse and index % 2
            else ("source.fetch", "model.extract")
        )
        for index, day in enumerate(fixture.days)
    }


def test_retained_month_replay_is_thirty_day_deterministic_and_network_free() -> None:
    helpers = _m2_contract_helpers()
    fixture = _month_fixture(helpers)
    corpus_a = helpers._capture_corpus(fixture, label="t164-a")
    corpus_b = helpers._capture_corpus(fixture, label="t164-b", reverse_days=True, reverse_maps=True)

    recordings_a = helpers._MemoryRecordings(records=fixture.recordings)
    recordings_b = helpers._MemoryRecordings(records=fixture.recordings)
    result_a = helpers._timeline_runner(recordings_a, helpers._MemoryCheckpoints()).run(
        corpus_a,
        run_ids=_run_ids(helpers, "a"),
        execution_orders=_execution_orders(fixture, reverse=False),
    )
    result_b = helpers._timeline_runner(recordings_b, helpers._MemoryCheckpoints()).run(
        corpus_b,
        run_ids=_run_ids(helpers, "b"),
        execution_orders=_execution_orders(fixture, reverse=True),
    )

    expected_dates = tuple(_FIRST_DAY + timedelta(days=offset) for offset in range(_DAYS))
    assert result_a.status == result_b.status == "completed"
    assert result_a.next_uncommitted_date is None
    assert result_b.next_uncommitted_date is None
    assert result_a.corpus_digest == result_b.corpus_digest
    assert len(result_a.day_results) == len(result_b.day_results) == _DAYS
    assert tuple(day.envelope.run_id for day in result_a.day_results) == tuple(
        _run_ids(helpers, "a")[day] for day in expected_dates
    )
    assert tuple(day.semantic_bytes for day in result_a.day_results) == tuple(
        day.semantic_bytes for day in result_b.day_results
    )
    assert tuple(day.semantic_digest for day in result_a.day_results) == tuple(
        day.semantic_digest for day in result_b.day_results
    )
    assert tuple(day.envelope.replay_of for day in result_a.day_results) == tuple(
        corpus_a.days[offset].capture_run_id for offset in range(_DAYS)
    )
    assert len(recordings_a.lookup_calls) == len(recordings_b.lookup_calls) == _DAYS * 2
