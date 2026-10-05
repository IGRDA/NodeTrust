"""M2 resumable multi-day replay contract for INV-080 (T0 / quadrant 2)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from importlib import import_module
from typing import Literal, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
import rfc8785
from hypothesis import given, settings
from hypothesis import strategies as st

_FIRST_DAY = date(2026, 6, 1)
_DAY_COUNT = 7
_SEED = 104_729

type _JsonValue = None | bool | int | float | str | list[_JsonValue] | dict[str, _JsonValue]


class _RunEnvelope(Protocol):
    @property
    def run_id(self) -> UUID: ...

    @property
    def mode(self) -> Literal["replay"]: ...

    @property
    def replay_of(self) -> UUID: ...

    @property
    def status(self) -> Literal["completed", "incomplete"]: ...

    @property
    def semantic_digest(self) -> str: ...


class _ReplayResult(Protocol):
    @property
    def envelope(self) -> _RunEnvelope: ...

    @property
    def semantic_artifact(self) -> Mapping[str, object]: ...

    @property
    def semantic_bytes(self) -> bytes: ...

    @property
    def semantic_digest(self) -> str: ...

    @property
    def request_hashes(self) -> tuple[str, ...]: ...


class _ReplayOnlyRunner(Protocol):
    def run_one_day(
        self,
        run_input: Mapping[str, object],
        *,
        run_id: UUID,
        replay_of: UUID,
        execution_order: Sequence[str],
    ) -> _ReplayResult: ...


class _RecordingStorePort(Protocol):
    def get_exact(self, request_hash: str) -> bytes | None: ...


class _ReplayOnlyRunnerFactory(Protocol):
    def __call__(self, *, recordings: _RecordingStorePort) -> _ReplayOnlyRunner: ...


class _DailyClockIterator(Protocol):
    def __call__(
        self,
        first_clock: Mapping[str, object],
        *,
        days: int,
    ) -> Iterable[Mapping[str, object]]: ...


class _CorpusDay(Protocol):
    @property
    def simulated_date(self) -> date: ...

    @property
    def capture_run_id(self) -> UUID: ...

    @property
    def run_input(self) -> Mapping[str, object]: ...


class _DatedReplayCorpus(Protocol):
    @property
    def corpus_id(self) -> UUID: ...

    @property
    def captured_at(self) -> datetime: ...

    @property
    def corpus_digest(self) -> str: ...

    @property
    def days(self) -> tuple[_CorpusDay, ...]: ...


class _DatedReplayCorpusType(Protocol):
    def capture(
        self,
        *,
        corpus_id: UUID,
        captured_at: datetime,
        daily_run_inputs: Sequence[Mapping[str, object]],
        capture_run_ids: Mapping[date, UUID],
    ) -> _DatedReplayCorpus: ...


class _TimelineCheckpointPort(Protocol):
    def get_completed(
        self,
        corpus_digest: str,
        simulated_date: date,
    ) -> _ReplayResult | None: ...

    def commit_completed(
        self,
        corpus_digest: str,
        simulated_date: date,
        result: _ReplayResult,
    ) -> None: ...


class _TimelineReplayResult(Protocol):
    @property
    def status(self) -> Literal["completed", "incomplete"]: ...

    @property
    def corpus_digest(self) -> str: ...

    @property
    def day_results(self) -> tuple[_ReplayResult, ...]: ...

    @property
    def next_uncommitted_date(self) -> date | None: ...


class _ReplayTimelineRunner(Protocol):
    def run(
        self,
        corpus: _DatedReplayCorpus,
        *,
        run_ids: Mapping[date, UUID],
        execution_orders: Mapping[date, Sequence[str]],
    ) -> _TimelineReplayResult: ...


class _ReplayTimelineRunnerFactory(Protocol):
    def __call__(
        self,
        *,
        day_runner: _ReplayOnlyRunner,
        checkpoints: _TimelineCheckpointPort,
    ) -> _ReplayTimelineRunner: ...


def _public_callable(name: str, reason: str) -> object:
    public = import_module("nodetrust_simulation")
    candidate = getattr(public, name, None)
    assert callable(candidate), f"INV-080 M2 requires public {name}: {reason}"
    return candidate


def _clock_iterator() -> _DailyClockIterator:
    return cast(
        _DailyClockIterator,
        _public_callable(
            "iter_daily_clocks",
            "derive every simulated day from one WorldClock without consulting wall time",
        ),
    )


def _corpus_type() -> _DatedReplayCorpusType:
    candidate = _public_callable(
        "DatedReplayCorpus",
        "capture a content-addressed, immutable sequence of dated one-day inputs",
    )
    capture = getattr(candidate, "capture", None)
    assert callable(capture), "DatedReplayCorpus must expose the deep capture(...) operation"
    return cast(_DatedReplayCorpusType, candidate)


def _timeline_runner_factory() -> _ReplayTimelineRunnerFactory:
    return cast(
        _ReplayTimelineRunnerFactory,
        _public_callable(
            "ReplayTimelineRunner",
            "resume chronological replay over the accepted one-day ReplayResult boundary",
        ),
    )


def _replay_only_runner(recordings: _RecordingStorePort) -> _ReplayOnlyRunner:
    public = import_module("nodetrust_simulation")
    factory = cast(_ReplayOnlyRunnerFactory, getattr(public, "ReplayOnlyRunner"))
    return factory(recordings=recordings)


def _canonical_bytes(value: object) -> bytes:
    return rfc8785.dumps(cast(_JsonValue, value))


def _artifact_digest(value: object) -> str:
    return f"sha256:{sha256(_canonical_bytes(value)).hexdigest()}"


def _bytes_digest(value: bytes) -> str:
    return f"sha256:{sha256(value).hexdigest()}"


def _uuid(label: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"https://nodetrust.local/tests/t125/{label}")


def _end_of_day(value: date) -> str:
    return datetime.combine(value, time(23, 59, 59), UTC).isoformat().replace("+00:00", "Z")


def _clock_for(value: date) -> dict[str, object]:
    return {
        "schema_version": "1.0.0",
        "mode": "synthetic",
        "as_of": _end_of_day(value),
        "seed": _SEED,
        "provenance": {
            "kind": "scenario",
            "reference": str(_uuid("seven-day-scenario")),
            "version": "m2-seven-day-v1",
        },
    }


def _reverse_mapping_order(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: _reverse_mapping_order(value[key])
            for key in reversed(tuple(value.keys()))
        }
    if isinstance(value, list):
        return [_reverse_mapping_order(item) for item in value]
    return value


def _as_mapping(value: object) -> Mapping[str, object]:
    assert isinstance(value, Mapping)
    return cast(Mapping[str, object], value)


def _as_list(value: object) -> list[object]:
    assert isinstance(value, list)
    return cast(list[object], value)


def _scheduled_injections(value: date, document_id: UUID) -> list[dict[str, object]]:
    schedule = (
        (1, "name_change"),
        (3, "contradiction"),
        (5, "source_dark"),
    )
    entity_id = _uuid("entity-acme")
    return [
        {
            "injection_id": str(_uuid(f"injection-{offset}")),
            "sequence": sequence,
            "kind": kind,
            "occurs_at": datetime.combine(
                _FIRST_DAY + timedelta(days=offset),
                time(12),
                UTC,
            )
            .isoformat()
            .replace("+00:00", "Z"),
            "affected_entity_ids": [str(entity_id)],
            "document_version_ids": [str(document_id)],
            "fixture_sha256": sha256(f"fixture-{offset}".encode()).hexdigest(),
        }
        for sequence, (offset, kind) in enumerate(schedule)
        if value == _FIRST_DAY + timedelta(days=offset)
    ]


@dataclass(frozen=True, slots=True)
class _DayFixture:
    simulated_date: date
    run_input: dict[str, object]
    request_hashes: tuple[str, ...]
    responses: Mapping[str, bytes]
    scheduled_injections: tuple[Mapping[str, object], ...]


@dataclass(frozen=True, slots=True)
class _TimelineFixture:
    days: tuple[_DayFixture, ...]

    @property
    def daily_run_inputs(self) -> tuple[dict[str, object], ...]:
        return tuple(day.run_input for day in self.days)

    @property
    def recordings(self) -> dict[str, bytes]:
        return {
            request_hash: response
            for day in self.days
            for request_hash, response in day.responses.items()
        }


def _day_fixture(value: date) -> _DayFixture:
    clock = _clock_for(value)
    snapshot_bytes = f"dated-source-snapshot:{value.isoformat()}".encode()
    snapshot_digest = _bytes_digest(snapshot_bytes)
    document_id = _uuid(f"document-{value.isoformat()}")
    document_digest = _bytes_digest(f"document:{value.isoformat()}".encode())
    scheduled = _scheduled_injections(value, document_id)
    config: dict[str, object] = {
        "config_version": "m2-seven-day-v1",
        "start_date": _FIRST_DAY.isoformat(),
        "days": _DAY_COUNT,
        "seed": _SEED,
    }
    config_hash = _artifact_digest(config)
    common_request: dict[str, object] = {
        "provider": "synthetic",
        "version": "1.0.0",
        "output_schema_hash": _artifact_digest({"schema": "m2-increment-v1"}),
        "parameters": {"temperature": 0},
        "seed": _SEED,
        "source_snapshot_digest": snapshot_digest,
        "config_hash": config_hash,
    }
    source_request: dict[str, object] = {
        **common_request,
        "request_id": "source.fetch",
        "kind": "source",
        "role": "researcher",
        "prompt_hash": None,
        "payload": {
            "scenario_id": str(_uuid("seven-day-scenario")),
            "as_of": clock["as_of"],
        },
    }
    model_request: dict[str, object] = {
        **common_request,
        "request_id": "model.extract",
        "kind": "model",
        "provider": "offline-extractor",
        "role": "extractor",
        "prompt_hash": _artifact_digest({"prompt": "m2-extract-v1"}),
        "payload": {"document_digest": document_digest},
    }
    requests = (source_request, model_request)
    source_response: dict[str, object] = {
        "request_id": "source.fetch",
        "typed_outputs": {
            "documents": [
                {
                    "document_version_id": str(document_id),
                    "source_id": "synthetic-registry",
                    "content_digest": document_digest,
                    "fetched_at": f"{value.isoformat()}T09:00:00Z",
                    "published_at": f"{value.isoformat()}T08:00:00Z",
                }
            ]
        },
        "coverage": [
            {"scope": f"source:synthetic-registry:{value.isoformat()}", "status": "complete"}
        ],
        "source_digests": [document_digest],
        "explicit_unknowns": [],
        "open_questions": [],
        "failure_categories": [],
    }
    model_response: dict[str, object] = {
        "request_id": "model.extract",
        "typed_outputs": {"claims": [], "evidence_proposals": []},
        "coverage": [],
        "source_digests": [],
        "explicit_unknowns": [],
        "open_questions": [],
        "failure_categories": [],
    }
    responses_by_id = {
        "source.fetch": _canonical_bytes(source_response),
        "model.extract": _canonical_bytes(model_response),
    }
    responses = {
        _artifact_digest(request): responses_by_id[cast(str, request["request_id"])]
        for request in requests
    }
    run_input: dict[str, object] = {
        "schema_version": "1.0.0",
        "contract_versions": {
            "claim": "1.0.0",
            "decision": "1.0.0",
            "document_version": "1.0.0",
            "evidence": "1.0.0",
            "evidence_proposal": "1.0.0",
            "run_envelope": "1.0.0",
        },
        "config": config,
        "config_hash": config_hash,
        "world_clock": clock,
        "source_snapshot": {
            "schema_version": "1.0.0",
            "snapshot_id": str(_uuid(f"snapshot-{value.isoformat()}")),
            "snapshot_version": f"release-{value.isoformat()}",
            "sha256": snapshot_digest.removeprefix("sha256:"),
            "generated_at": f"{value.isoformat()}T00:00:00Z",
            "source_ids": [str(_uuid("source-synthetic"))],
            "document_version_ids": [str(document_id)],
        },
        "source_snapshot_digest": snapshot_digest,
        "seed": _SEED,
        "typed_input": {
            "scenario_id": str(_uuid("seven-day-scenario")),
            "simulated_date": value.isoformat(),
            "scheduled_injections": scheduled,
        },
        "requests": list(requests),
    }
    return _DayFixture(
        simulated_date=value,
        run_input=run_input,
        request_hashes=tuple(sorted(responses)),
        responses=responses,
        scheduled_injections=tuple(scheduled),
    )


def _fixture() -> _TimelineFixture:
    return _TimelineFixture(
        days=tuple(_day_fixture(_FIRST_DAY + timedelta(days=offset)) for offset in range(7))
    )


def _run_ids(label: str) -> dict[date, UUID]:
    return {
        _FIRST_DAY + timedelta(days=offset): _uuid(f"{label}-run-{offset}")
        for offset in range(_DAY_COUNT)
    }


def _execution_orders(
    fixture: _TimelineFixture,
    reverse_by_day: Sequence[bool],
) -> dict[date, tuple[str, ...]]:
    return {
        day.simulated_date: (
            ("model.extract", "source.fetch")
            if reverse_by_day[index]
            else ("source.fetch", "model.extract")
        )
        for index, day in enumerate(fixture.days)
    }


def _capture_corpus(
    fixture: _TimelineFixture,
    *,
    label: str,
    reverse_days: bool = False,
    reverse_maps: bool = False,
) -> _DatedReplayCorpus:
    inputs: list[Mapping[str, object]] = list(fixture.daily_run_inputs)
    if reverse_maps:
        inputs = [
            cast(Mapping[str, object], _reverse_mapping_order(deepcopy(run_input)))
            for run_input in inputs
        ]
    if reverse_days:
        inputs.reverse()
    capture_ids = {
        day.simulated_date: _uuid(f"{label}-capture-{day.simulated_date.isoformat()}")
        for day in fixture.days
    }
    return _corpus_type().capture(
        corpus_id=_uuid(f"{label}-corpus"),
        captured_at=datetime(2026, 7, 1, tzinfo=UTC)
        + timedelta(seconds=0 if label == "a" else 1),
        daily_run_inputs=inputs,
        capture_run_ids=capture_ids,
    )


@dataclass(slots=True)
class _MemoryRecordings:
    records: dict[str, bytes]
    lookup_calls: list[str] = field(default_factory=list)

    def get_exact(self, request_hash: str) -> bytes | None:
        self.lookup_calls.append(request_hash)
        return self.records.get(request_hash)


@dataclass(slots=True)
class _MemoryCheckpoints:
    records: dict[tuple[str, date], _ReplayResult] = field(default_factory=dict)
    get_calls: list[tuple[str, date]] = field(default_factory=list)
    commit_calls: list[tuple[str, date]] = field(default_factory=list)

    def get_completed(
        self,
        corpus_digest: str,
        simulated_date: date,
    ) -> _ReplayResult | None:
        key = (corpus_digest, simulated_date)
        self.get_calls.append(key)
        return self.records.get(key)

    def commit_completed(
        self,
        corpus_digest: str,
        simulated_date: date,
        result: _ReplayResult,
    ) -> None:
        assert result.envelope.status == "completed"
        key = (corpus_digest, simulated_date)
        existing = self.records.get(key)
        if existing is not None and existing != result:
            raise AssertionError("a committed daily checkpoint cannot be replaced")
        self.records[key] = result
        self.commit_calls.append(key)


def _timeline_runner(
    recordings: _MemoryRecordings,
    checkpoints: _MemoryCheckpoints,
) -> _ReplayTimelineRunner:
    factory = _timeline_runner_factory()
    return factory(
        day_runner=_replay_only_runner(recordings),
        checkpoints=checkpoints,
    )


@settings(max_examples=12, deadline=None)
@given(
    start=st.dates(min_value=date(2000, 1, 1), max_value=date(2030, 12, 24)),
    seed=st.integers(min_value=0, max_value=2**31 - 1),
)
def test_seven_daily_clocks_are_exact_deterministic_and_wall_clock_free(
    start: date,
    seed: int,
) -> None:
    first_clock = {
        **_clock_for(start),
        "seed": seed,
    }
    retained_first_clock = deepcopy(first_clock)

    first = tuple(_clock_iterator()(first_clock, days=_DAY_COUNT))
    second = tuple(_clock_iterator()(deepcopy(first_clock), days=_DAY_COUNT))

    assert first_clock == retained_first_clock
    assert len(first) == _DAY_COUNT
    assert _canonical_bytes(list(first)) == _canonical_bytes(list(second))
    for offset, clock in enumerate(first):
        simulated_date = start + timedelta(days=offset)
        assert clock["mode"] == "synthetic"
        assert clock["as_of"] == _end_of_day(simulated_date)
        assert clock["seed"] == seed
        assert clock["provenance"] == first_clock["provenance"]


def test_dated_corpus_capture_is_canonical_content_addressed_and_deeply_immutable() -> None:
    fixture = _fixture()
    corpus_a = _capture_corpus(fixture, label="a")
    corpus_b = _capture_corpus(
        fixture,
        label="b",
        reverse_days=True,
        reverse_maps=True,
    )

    assert corpus_a.corpus_id != corpus_b.corpus_id
    assert corpus_a.captured_at != corpus_b.captured_at
    assert corpus_a.corpus_digest == corpus_b.corpus_digest
    assert corpus_a.corpus_digest.startswith("sha256:")
    assert len(corpus_a.corpus_digest.removeprefix("sha256:")) == 64
    assert tuple(day.simulated_date for day in corpus_a.days) == tuple(
        _FIRST_DAY + timedelta(days=offset) for offset in range(_DAY_COUNT)
    )
    assert tuple(day.simulated_date for day in corpus_b.days) == tuple(
        day.simulated_date for day in corpus_a.days
    )

    captured_seed = corpus_a.days[0].run_input["seed"]
    retained_digest = corpus_a.corpus_digest
    fixture.daily_run_inputs[0]["seed"] = 0
    assert corpus_a.days[0].run_input["seed"] == captured_seed
    assert corpus_a.corpus_digest == retained_digest
    with pytest.raises((AttributeError, TypeError)):
        setattr(corpus_a, "captured_at", datetime.now(UTC))
    with pytest.raises((AttributeError, TypeError)):
        setattr(corpus_a.days[0], "capture_run_id", _uuid("replacement-capture"))
    with pytest.raises((AttributeError, TypeError)):
        cast(dict[str, object], corpus_a.days[0].run_input)["seed"] = 0

    changed_fixture = _fixture()
    changed_snapshot = cast(
        dict[str, object],
        changed_fixture.daily_run_inputs[0]["source_snapshot"],
    )
    changed_snapshot["sha256"] = "f" * 64
    changed_fixture.daily_run_inputs[0]["source_snapshot_digest"] = f"sha256:{'f' * 64}"
    changed_requests = _as_list(changed_fixture.daily_run_inputs[0]["requests"])
    for request in changed_requests:
        cast(dict[str, object], request)["source_snapshot_digest"] = f"sha256:{'f' * 64}"
    changed = _capture_corpus(changed_fixture, label="changed")
    assert changed.corpus_digest != corpus_a.corpus_digest

    future_fixture = _fixture()
    future_snapshot = cast(
        dict[str, object],
        future_fixture.daily_run_inputs[0]["source_snapshot"],
    )
    future_snapshot["generated_at"] = "2026-06-02T00:00:00Z"
    with pytest.raises(ValueError):
        _capture_corpus(future_fixture, label="future")


@settings(max_examples=8, deadline=None)
@given(
    reverse_days=st.booleans(),
    reverse_maps=st.booleans(),
    reverse_execution=st.lists(st.booleans(), min_size=_DAY_COUNT, max_size=_DAY_COUNT),
)
def test_seven_day_replay_has_stable_daily_increments_and_scheduled_injections(
    reverse_days: bool,
    reverse_maps: bool,
    reverse_execution: list[bool],
) -> None:
    fixture = _fixture()
    runner_factory = _timeline_runner_factory()
    corpus_a = _capture_corpus(fixture, label="a")
    corpus_b = _capture_corpus(
        fixture,
        label="b",
        reverse_days=reverse_days,
        reverse_maps=reverse_maps,
    )
    recordings_a = _MemoryRecordings(records=fixture.recordings)
    recordings_b = _MemoryRecordings(records=fixture.recordings)
    checkpoints_a = _MemoryCheckpoints()
    checkpoints_b = _MemoryCheckpoints()
    runner_a = runner_factory(
        day_runner=_replay_only_runner(recordings_a),
        checkpoints=checkpoints_a,
    )
    runner_b = runner_factory(
        day_runner=_replay_only_runner(recordings_b),
        checkpoints=checkpoints_b,
    )

    result_a = runner_a.run(
        corpus_a,
        run_ids=_run_ids("execution-a"),
        execution_orders=_execution_orders(fixture, [False] * _DAY_COUNT),
    )
    result_b = runner_b.run(
        corpus_b,
        run_ids=_run_ids("execution-b"),
        execution_orders=_execution_orders(fixture, reverse_execution),
    )

    assert result_a.status == result_b.status == "completed"
    assert result_a.next_uncommitted_date is None
    assert result_b.next_uncommitted_date is None
    assert result_a.corpus_digest == result_b.corpus_digest == corpus_a.corpus_digest
    assert len(result_a.day_results) == len(result_b.day_results) == _DAY_COUNT
    assert tuple(day.semantic_bytes for day in result_a.day_results) == tuple(
        day.semantic_bytes for day in result_b.day_results
    )
    assert tuple(day.semantic_digest for day in result_a.day_results) == tuple(
        day.semantic_digest for day in result_b.day_results
    )

    observed_sequences: list[int] = []
    for index, (day_a, day_b, expected) in enumerate(
        zip(result_a.day_results, result_b.day_results, fixture.days, strict=True)
    ):
        assert day_a.semantic_bytes == _canonical_bytes(day_a.semantic_artifact)
        assert day_a.semantic_digest == _bytes_digest(day_a.semantic_bytes)
        assert day_a.envelope.semantic_digest == day_a.semantic_digest
        assert day_b.envelope.semantic_digest == day_b.semantic_digest
        assert day_a.envelope.run_id != day_b.envelope.run_id
        assert day_a.envelope != day_b.envelope
        assert day_a.envelope.replay_of == corpus_a.days[index].capture_run_id
        assert day_b.envelope.replay_of == corpus_b.days[index].capture_run_id
        assert day_a.request_hashes == day_b.request_hashes == expected.request_hashes

        artifact_input = _as_mapping(day_a.semantic_artifact["typed_input"])
        assert artifact_input["simulated_date"] == expected.simulated_date.isoformat()
        observed = [_as_mapping(item) for item in _as_list(artifact_input["scheduled_injections"])]
        assert observed == list(expected.scheduled_injections)
        observed_sequences.extend(cast(int, injection["sequence"]) for injection in observed)

    assert observed_sequences == [0, 1, 2]
    expected_dates = tuple(day.simulated_date for day in fixture.days)
    assert tuple(key[1] for key in checkpoints_a.commit_calls) == expected_dates
    assert tuple(key[1] for key in checkpoints_b.commit_calls) == expected_dates


def test_recording_miss_is_exact_incomplete_and_resume_never_reruns_committed_days() -> None:
    fixture = _fixture()
    runner_factory = _timeline_runner_factory()
    corpus = _capture_corpus(fixture, label="resume")
    missed_day = fixture.days[3]
    missing_hash = missed_day.request_hashes[1]
    missing_response = fixture.recordings[missing_hash]
    near_hash = f"{missing_hash[:-1]}{'0' if missing_hash[-1] != '0' else '1'}"
    available_records = dict(fixture.recordings)
    del available_records[missing_hash]
    available_records[near_hash] = missing_response
    recordings = _MemoryRecordings(records=available_records)
    checkpoints = _MemoryCheckpoints()
    runner = runner_factory(
        day_runner=_replay_only_runner(recordings),
        checkpoints=checkpoints,
    )
    first_run_ids = _run_ids("before-miss")

    incomplete = runner.run(
        corpus,
        run_ids=first_run_ids,
        execution_orders=_execution_orders(fixture, [False, True, False, True, False, True, False]),
    )

    assert incomplete.status == "incomplete"
    assert incomplete.next_uncommitted_date == missed_day.simulated_date
    assert len(incomplete.day_results) == 4
    assert incomplete.day_results[-1].envelope.status == "incomplete"
    assert incomplete.day_results[-1].envelope.run_id == first_run_ids[missed_day.simulated_date]
    assert incomplete.day_results[-1].envelope.replay_of == corpus.days[3].capture_run_id
    failures = _as_list(incomplete.day_results[-1].semantic_artifact["failure_categories"])
    assert [_as_mapping(item) for item in failures] == [
        {
            "code": "recording_miss",
            "missing_request_hash": missing_hash,
            "coverage_impact": {"available_requests": 1, "total_requests": 2},
            "actionable_options": [
                {
                    "action": "authorized_capture",
                    "request_hash": missing_hash,
                    "requires_authorization": True,
                }
            ],
        }
    ]
    assert missing_hash in recordings.lookup_calls
    assert near_hash not in recordings.lookup_calls
    later_hashes = {
        request_hash
        for day in fixture.days[4:]
        for request_hash in day.request_hashes
    }
    assert later_hashes.isdisjoint(recordings.lookup_calls)
    assert tuple(key[1] for key in checkpoints.commit_calls) == tuple(
        day.simulated_date for day in fixture.days[:3]
    )

    lookups_before_resume = len(recordings.lookup_calls)
    recordings.records[missing_hash] = missing_response
    second_run_ids = _run_ids("after-miss")
    completed = runner.run(
        corpus,
        run_ids=second_run_ids,
        execution_orders=_execution_orders(fixture, [True, False, True, False, True, False, True]),
    )

    assert completed.status == "completed"
    assert completed.next_uncommitted_date is None
    assert len(completed.day_results) == _DAY_COUNT
    assert tuple(result.envelope.run_id for result in completed.day_results[:3]) == tuple(
        first_run_ids[day.simulated_date] for day in fixture.days[:3]
    )
    assert tuple(result.envelope.run_id for result in completed.day_results[3:]) == tuple(
        second_run_ids[day.simulated_date] for day in fixture.days[3:]
    )
    resumed_lookups = recordings.lookup_calls[lookups_before_resume:]
    committed_hashes = {
        request_hash
        for day in fixture.days[:3]
        for request_hash in day.request_hashes
    }
    assert committed_hashes.isdisjoint(resumed_lookups)
    assert tuple(key[1] for key in checkpoints.commit_calls) == tuple(
        day.simulated_date for day in fixture.days
    )

    fresh_recordings = _MemoryRecordings(records=fixture.recordings)
    fresh = _timeline_runner(fresh_recordings, _MemoryCheckpoints()).run(
        corpus,
        run_ids=_run_ids("fresh-comparison"),
        execution_orders=_execution_orders(fixture, [False] * _DAY_COUNT),
    )
    assert tuple(day.semantic_bytes for day in completed.day_results) == tuple(
        day.semantic_bytes for day in fresh.day_results
    )
    assert tuple(day.semantic_digest for day in completed.day_results) == tuple(
        day.semantic_digest for day in fresh.day_results
    )
