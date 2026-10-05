"""File-backed seven-day replay composition contract for T413 and INV-080."""

from __future__ import annotations

import inspect
import json
import socket
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, NoReturn, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
import rfc8785
from hypothesis import given, settings
from hypothesis import strategies as st

_FIRST_DAY = date(2026, 6, 1)
_DAY_COUNT = 7
_SEED = 104_729
_CORPUS_NAME = "corpus.json"
_MANIFEST_NAME = "manifest.json"
_MAX_DAYS = 7
_MAX_RECORDINGS = 32
_MAX_FILE_BYTES = 512 * 1024
_FORBIDDEN_CAPABILITY_WORDS = (
    "capture",
    "client",
    "fallback",
    "http",
    "live",
    "model",
    "network",
    "source",
    "transport",
)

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


class _TimelineReplayResult(Protocol):
    @property
    def status(self) -> Literal["completed", "incomplete"]: ...

    @property
    def corpus_digest(self) -> str: ...

    @property
    def day_results(self) -> tuple[_ReplayResult, ...]: ...

    @property
    def next_uncommitted_date(self) -> date | None: ...


class _FileTimelineInvocation(Protocol):
    def __call__(
        self,
        *,
        corpus_root: Path,
        corpus_path: str,
        recordings_root: Path,
        checkpoints_root: Path,
        run_ids: Mapping[date, UUID],
        execution_orders: Mapping[date, Sequence[str]],
        max_days: int,
        max_recordings: int,
        max_file_bytes: int,
    ) -> _TimelineReplayResult: ...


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


def _file_timeline_invocation() -> _FileTimelineInvocation:
    public = import_module("nodetrust_simulation")
    candidate = getattr(public, "invoke_file_timeline", None)
    assert callable(candidate), (
        "T413 requires public invoke_file_timeline composition over the accepted "
        "one-day replay and timeline boundaries"
    )
    return cast(_FileTimelineInvocation, candidate)


def _corpus_type() -> _DatedReplayCorpusType:
    public = import_module("nodetrust_simulation")
    candidate = getattr(public, "DatedReplayCorpus", None)
    assert callable(candidate), "INV-080 requires public DatedReplayCorpus"
    capture = getattr(candidate, "capture", None)
    assert callable(capture), "DatedReplayCorpus must expose capture(...)"
    return cast(_DatedReplayCorpusType, candidate)


def _canonical_bytes(value: object) -> bytes:
    return rfc8785.dumps(cast(_JsonValue, value))


def _artifact_digest(value: object) -> str:
    return f"sha256:{sha256(_canonical_bytes(value)).hexdigest()}"


def _bytes_digest(value: bytes) -> str:
    return f"sha256:{sha256(value).hexdigest()}"


def _uuid(label: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"https://nodetrust.local/tests/t413/{label}")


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
            "version": "t413-seven-day-v1",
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


def _as_mutable_mapping(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast(dict[str, object], value)


def _as_list(value: object) -> list[object]:
    assert isinstance(value, list)
    return cast(list[object], value)


def _write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )


@dataclass(frozen=True, slots=True)
class _DayFixture:
    simulated_date: date
    run_input: dict[str, object]
    request_hashes: tuple[str, ...]
    responses: Mapping[str, bytes]


def _day_fixture(value: date) -> _DayFixture:
    clock = _clock_for(value)
    snapshot_digest = _bytes_digest(f"dated-source-snapshot:{value.isoformat()}".encode())
    document_id = _uuid(f"document-{value.isoformat()}")
    document_digest = _bytes_digest(f"document:{value.isoformat()}".encode())
    config: dict[str, object] = {
        "config_version": "t413-seven-day-v1",
        "start_date": _FIRST_DAY.isoformat(),
        "days": _DAY_COUNT,
        "seed": _SEED,
    }
    config_hash = _artifact_digest(config)
    common_request: dict[str, object] = {
        "provider": "synthetic",
        "version": "1.0.0",
        "output_schema_hash": _artifact_digest({"schema": "t413-increment-v1"}),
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
        "prompt_hash": _artifact_digest({"prompt": "t413-extract-v1"}),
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
            {
                "scope": f"source:synthetic-registry:{value.isoformat()}",
                "status": "complete",
            }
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
    response_by_id = {
        "source.fetch": _canonical_bytes(source_response),
        "model.extract": _canonical_bytes(model_response),
    }
    responses = {
        _artifact_digest(request): response_by_id[cast(str, request["request_id"])]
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
            "scheduled_injections": [],
        },
        "requests": list(requests),
    }
    return _DayFixture(
        simulated_date=value,
        run_input=run_input,
        request_hashes=tuple(sorted(responses)),
        responses=responses,
    )


@dataclass(frozen=True, slots=True)
class _FileCorpusFixture:
    corpus_root: Path
    recordings_root: Path
    checkpoints_root: Path
    descriptor: dict[str, object]
    manifest: dict[str, object]
    days: tuple[_DayFixture, ...]
    capture_run_ids: Mapping[date, UUID]

    @property
    def corpus_path(self) -> Path:
        return self.corpus_root / _CORPUS_NAME

    @property
    def manifest_path(self) -> Path:
        return self.recordings_root / _MANIFEST_NAME

    @property
    def corpus_digest(self) -> str:
        value = self.descriptor["corpus_digest"]
        assert isinstance(value, str)
        return value

    @property
    def responses(self) -> dict[str, bytes]:
        return {
            request_hash: response
            for day in self.days
            for request_hash, response in day.responses.items()
        }

    def response_path(self, request_hash: str) -> Path:
        return self.recordings_root / request_hash.removeprefix("sha256:")


def _normalized_manifest_digest(manifest: Mapping[str, object]) -> str:
    recordings = [_as_mapping(item) for item in _as_list(manifest["recordings"])]
    normalized = {
        "schema_version": manifest["schema_version"],
        "recordings": sorted(recordings, key=lambda item: cast(str, item["request_hash"])),
    }
    return _bytes_digest(_canonical_bytes(normalized))


def _file_fixture(
    root: Path,
    *,
    reverse_descriptor_days: bool = False,
    reverse_maps: bool = False,
    reverse_manifest: bool = False,
) -> _FileCorpusFixture:
    days = tuple(
        _day_fixture(_FIRST_DAY + timedelta(days=offset)) for offset in range(_DAY_COUNT)
    )
    capture_run_ids = {
        day.simulated_date: _uuid(f"capture-{day.simulated_date.isoformat()}")
        for day in days
    }
    corpus_id = _uuid("file-corpus")
    captured_at = datetime(2026, 7, 1, tzinfo=UTC)
    captured = _corpus_type().capture(
        corpus_id=corpus_id,
        captured_at=captured_at,
        daily_run_inputs=tuple(day.run_input for day in days),
        capture_run_ids=capture_run_ids,
    )

    manifest_entries: list[dict[str, object]] = [
        {
            "request_hash": request_hash,
            "response_sha256": sha256(response).hexdigest(),
        }
        for request_hash, response in sorted(
            (
                (request_hash, response)
                for day in days
                for request_hash, response in day.responses.items()
            ),
            key=lambda item: item[0],
        )
    ]
    if reverse_manifest:
        manifest_entries.reverse()
    manifest: dict[str, object] = {
        "schema_version": "1.0.0",
        "recordings": manifest_entries,
    }

    descriptor_days: list[dict[str, object]] = [
        {
            "simulated_date": day.simulated_date.isoformat(),
            "capture_run_id": str(capture_run_ids[day.simulated_date]),
            "run_input": (
                _reverse_mapping_order(deepcopy(day.run_input))
                if reverse_maps
                else deepcopy(day.run_input)
            ),
        }
        for day in days
    ]
    if reverse_descriptor_days:
        descriptor_days.reverse()
    descriptor: dict[str, object] = {
        "schema_version": "1.0.0",
        "corpus_id": str(corpus_id),
        "captured_at": captured_at.isoformat().replace("+00:00", "Z"),
        "corpus_digest": captured.corpus_digest,
        "recording_manifest_sha256": _normalized_manifest_digest(manifest),
        "start_date": _FIRST_DAY.isoformat(),
        "end_date": (_FIRST_DAY + timedelta(days=_DAY_COUNT - 1)).isoformat(),
        "day_count": _DAY_COUNT,
        "days": descriptor_days,
    }
    if reverse_maps:
        descriptor = cast(dict[str, object], _reverse_mapping_order(descriptor))

    corpus_root = root / "corpus"
    recordings_root = root / "recordings"
    checkpoints_root = root / "checkpoints"
    corpus_root.mkdir(parents=True)
    recordings_root.mkdir()
    checkpoints_root.mkdir()
    _write_json(corpus_root / _CORPUS_NAME, descriptor)
    _write_json(recordings_root / _MANIFEST_NAME, manifest)
    ordered_responses = list(
        (
            (request_hash, response)
            for day in days
            for request_hash, response in day.responses.items()
        )
    )
    if reverse_manifest:
        ordered_responses.reverse()
    for request_hash, response in ordered_responses:
        (recordings_root / request_hash.removeprefix("sha256:")).write_bytes(response)

    return _FileCorpusFixture(
        corpus_root=corpus_root,
        recordings_root=recordings_root,
        checkpoints_root=checkpoints_root,
        descriptor=descriptor,
        manifest=manifest,
        days=days,
        capture_run_ids=capture_run_ids,
    )


def _run_ids(label: str, *, reverse_keys: bool = False) -> dict[date, UUID]:
    items = [
        (
            _FIRST_DAY + timedelta(days=offset),
            _uuid(f"{label}-run-{offset}"),
        )
        for offset in range(_DAY_COUNT)
    ]
    if reverse_keys:
        items.reverse()
    return dict(items)


def _execution_orders(*, reverse_keys: bool, alternate: bool) -> dict[date, tuple[str, ...]]:
    items = [
        (
            _FIRST_DAY + timedelta(days=offset),
            (
                ("model.extract", "source.fetch")
                if alternate and offset % 2
                else ("source.fetch", "model.extract")
            ),
        )
        for offset in range(_DAY_COUNT)
    ]
    if reverse_keys:
        items.reverse()
    return dict(items)


def _invoke(
    fixture: _FileCorpusFixture,
    *,
    run_ids: Mapping[date, UUID],
    execution_orders: Mapping[date, Sequence[str]],
    corpus_root: Path | None = None,
    corpus_path: str = _CORPUS_NAME,
    recordings_root: Path | None = None,
    checkpoints_root: Path | None = None,
    max_days: int = _MAX_DAYS,
    max_recordings: int = _MAX_RECORDINGS,
    max_file_bytes: int = _MAX_FILE_BYTES,
) -> _TimelineReplayResult:
    return _file_timeline_invocation()(
        corpus_root=corpus_root or fixture.corpus_root,
        corpus_path=corpus_path,
        recordings_root=recordings_root or fixture.recordings_root,
        checkpoints_root=checkpoints_root or fixture.checkpoints_root,
        run_ids=run_ids,
        execution_orders=execution_orders,
        max_days=max_days,
        max_recordings=max_recordings,
        max_file_bytes=max_file_bytes,
    )


def _install_network_tripwire(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    attempts: list[str] = []

    def deny_network(*args: object, **kwargs: object) -> NoReturn:
        del args, kwargs
        attempts.append("network")
        raise AssertionError("file timeline attempted DNS or socket networking")

    for name in ("create_connection", "getaddrinfo", "socket"):
        monkeypatch.setattr(socket, name, deny_network)
    return attempts


def _tree_snapshot(root: Path) -> dict[str, bytes]:
    snapshot: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        assert not path.is_symlink()
        if path.is_file():
            snapshot[path.relative_to(root).as_posix()] = path.read_bytes()
    return snapshot


def _result_dates(result: _TimelineReplayResult) -> tuple[date, ...]:
    return tuple(
        date.fromisoformat(
            cast(
                str,
                _as_mapping(day.semantic_artifact["typed_input"])["simulated_date"],
            )
        )
        for day in result.day_results
    )


def _add_manifested_near_recording(
    fixture: _FileCorpusFixture,
    exact_hash: str,
) -> str:
    near_hash = f"{exact_hash[:-1]}{'0' if exact_hash[-1] != '0' else '1'}"
    response = fixture.responses[exact_hash]
    recordings = _as_list(fixture.manifest["recordings"])
    recordings.append(
        {
            "request_hash": near_hash,
            "response_sha256": sha256(response).hexdigest(),
        }
    )
    recordings.sort(key=lambda item: cast(str, _as_mapping(item)["request_hash"]))
    fixture.response_path(near_hash).write_bytes(response)
    fixture.descriptor["recording_manifest_sha256"] = _normalized_manifest_digest(
        fixture.manifest
    )
    _write_json(fixture.manifest_path, fixture.manifest)
    _write_json(fixture.corpus_path, fixture.descriptor)
    return near_hash


@settings(max_examples=8, deadline=None)
@given(
    reverse_descriptor_days=st.booleans(),
    reverse_maps=st.booleans(),
    reverse_manifest=st.booleans(),
    alternate_execution=st.booleans(),
)
def test_file_timeline_is_offline_deterministic_and_keeps_envelopes_distinct(
    reverse_descriptor_days: bool,
    reverse_maps: bool,
    reverse_manifest: bool,
    alternate_execution: bool,
) -> None:
    with TemporaryDirectory(prefix="nodetrust-t413-") as temporary_root:
        tmp_path = Path(temporary_root)
        fixture_a = _file_fixture(tmp_path / "a")
        fixture_b = _file_fixture(
            tmp_path / "b",
            reverse_descriptor_days=reverse_descriptor_days,
            reverse_maps=reverse_maps,
            reverse_manifest=reverse_manifest,
        )
        invoke = _file_timeline_invocation()
        parameters = inspect.signature(cast(Callable[..., object], invoke)).parameters
        assert not any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        )
        assert not {
            name
            for name in parameters
            if any(word in name.casefold() for word in _FORBIDDEN_CAPABILITY_WORDS)
        }
        assert {
            "corpus_root",
            "corpus_path",
            "recordings_root",
            "checkpoints_root",
            "run_ids",
            "execution_orders",
            "max_days",
            "max_recordings",
            "max_file_bytes",
        }.issubset(parameters)
        before_a = _tree_snapshot(fixture_a.recordings_root)
        before_b = _tree_snapshot(fixture_b.recordings_root)
        run_ids_a = _run_ids("execution-a")
        run_ids_b = _run_ids("execution-b", reverse_keys=True)

        with pytest.MonkeyPatch.context() as monkeypatch:
            network_attempts = _install_network_tripwire(monkeypatch)
            result_a = _invoke(
                fixture_a,
                run_ids=run_ids_a,
                execution_orders=_execution_orders(reverse_keys=False, alternate=False),
            )
            result_b = _invoke(
                fixture_b,
                run_ids=run_ids_b,
                execution_orders=_execution_orders(
                    reverse_keys=True,
                    alternate=alternate_execution,
                ),
            )

        assert network_attempts == []
        assert _tree_snapshot(fixture_a.recordings_root) == before_a
        assert _tree_snapshot(fixture_b.recordings_root) == before_b
        assert result_a.status == result_b.status == "completed"
        assert result_a.next_uncommitted_date is None
        assert result_b.next_uncommitted_date is None
        assert result_a.corpus_digest == result_b.corpus_digest == fixture_a.corpus_digest
        expected_dates = tuple(
            _FIRST_DAY + timedelta(days=offset) for offset in range(_DAY_COUNT)
        )
        assert _result_dates(result_a) == _result_dates(result_b) == expected_dates
        assert tuple(day.semantic_bytes for day in result_a.day_results) == tuple(
            day.semantic_bytes for day in result_b.day_results
        )
        assert tuple(day.semantic_digest for day in result_a.day_results) == tuple(
            day.semantic_digest for day in result_b.day_results
        )

        for expected_date, day_a, day_b in zip(
            expected_dates,
            result_a.day_results,
            result_b.day_results,
            strict=True,
        ):
            assert day_a.semantic_bytes == _canonical_bytes(day_a.semantic_artifact)
            assert day_a.semantic_digest == _bytes_digest(day_a.semantic_bytes)
            assert day_a.envelope.semantic_digest == day_a.semantic_digest
            assert day_b.envelope.semantic_digest == day_b.semantic_digest
            assert day_a.envelope.mode == day_b.envelope.mode == "replay"
            assert day_a.envelope.run_id == run_ids_a[expected_date]
            assert day_b.envelope.run_id == run_ids_b[expected_date]
            assert day_a.envelope.run_id != day_b.envelope.run_id
            assert day_a.envelope != day_b.envelope
            assert day_a.envelope.replay_of == fixture_a.capture_run_ids[expected_date]
            assert day_b.envelope.replay_of == fixture_b.capture_run_ids[expected_date]

        committed = _tree_snapshot(fixture_a.checkpoints_root)
        assert committed, "completed days must be durable outside process memory"
        for response_path in (
            fixture_a.response_path(request_hash)
            for day in fixture_a.days
            for request_hash in day.request_hashes
        ):
            response_path.unlink()
        replacement_ids = _run_ids("must-not-replace-committed")
        with pytest.MonkeyPatch.context() as monkeypatch:
            network_attempts = _install_network_tripwire(monkeypatch)
            resumed = _invoke(
                fixture_a,
                run_ids=replacement_ids,
                execution_orders=_execution_orders(reverse_keys=True, alternate=True),
            )

        assert network_attempts == []
        assert resumed.status == "completed"
        assert tuple(day.envelope.run_id for day in resumed.day_results) == tuple(
            run_ids_a[value] for value in expected_dates
        )
        assert tuple(day.semantic_digest for day in resumed.day_results) == tuple(
            day.semantic_digest for day in result_a.day_results
        )
        assert _tree_snapshot(fixture_a.checkpoints_root) == committed


def test_file_timeline_resumes_the_exact_committed_prefix_after_recording_miss(
    tmp_path: Path,
) -> None:
    fixture = _file_fixture(tmp_path / "resumable")
    missed_day = fixture.days[3]
    missing_hash = missed_day.request_hashes[1]
    missing_response = fixture.responses[missing_hash]
    near_hash = _add_manifested_near_recording(fixture, missing_hash)
    fixture.response_path(missing_hash).unlink()
    first_run_ids = _run_ids("before-miss")

    with pytest.MonkeyPatch.context() as monkeypatch:
        network_attempts = _install_network_tripwire(monkeypatch)
        incomplete = _invoke(
            fixture,
            run_ids=first_run_ids,
            execution_orders=_execution_orders(reverse_keys=False, alternate=True),
        )

    assert network_attempts == []
    assert fixture.response_path(near_hash).read_bytes() == missing_response
    assert incomplete.status == "incomplete"
    assert incomplete.next_uncommitted_date == missed_day.simulated_date
    assert len(incomplete.day_results) == 4
    assert incomplete.day_results[-1].envelope.status == "incomplete"
    assert incomplete.day_results[-1].envelope.run_id == first_run_ids[missed_day.simulated_date]
    assert incomplete.day_results[-1].envelope.replay_of == fixture.capture_run_ids[
        missed_day.simulated_date
    ]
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
    assert _tree_snapshot(fixture.checkpoints_root)

    for day in fixture.days[:3]:
        for request_hash in day.request_hashes:
            fixture.response_path(request_hash).unlink()
    fixture.response_path(missing_hash).write_bytes(missing_response)
    second_run_ids = _run_ids("after-miss", reverse_keys=True)
    with pytest.MonkeyPatch.context() as monkeypatch:
        network_attempts = _install_network_tripwire(monkeypatch)
        completed = _invoke(
            fixture,
            run_ids=second_run_ids,
            execution_orders=_execution_orders(reverse_keys=True, alternate=False),
        )

    assert network_attempts == []
    assert completed.status == "completed"
    assert completed.next_uncommitted_date is None
    assert len(completed.day_results) == _DAY_COUNT
    assert tuple(day.envelope.run_id for day in completed.day_results[:3]) == tuple(
        first_run_ids[day.simulated_date] for day in fixture.days[:3]
    )
    assert tuple(day.envelope.run_id for day in completed.day_results[3:]) == tuple(
        second_run_ids[day.simulated_date] for day in fixture.days[3:]
    )

    fresh = _file_fixture(tmp_path / "fresh")
    _add_manifested_near_recording(fresh, missing_hash)
    with pytest.MonkeyPatch.context() as monkeypatch:
        network_attempts = _install_network_tripwire(monkeypatch)
        fresh_result = _invoke(
            fresh,
            run_ids=_run_ids("fresh"),
            execution_orders=_execution_orders(reverse_keys=False, alternate=True),
        )

    assert network_attempts == []
    assert tuple(day.semantic_digest for day in completed.day_results) == tuple(
        day.semantic_digest for day in fresh_result.day_results
    )
    assert tuple(day.semantic_bytes for day in completed.day_results) == tuple(
        day.semantic_bytes for day in fresh_result.day_results
    )


@pytest.mark.parametrize(
    "case",
    (
        "corpus_traversal",
        "corpus_root_symlink",
        "descriptor_symlink",
        "recording_symlink",
        "checkpoint_root_symlink",
        "extra_corpus_file",
        "extra_recording_file",
        "extra_checkpoint_file",
        "non_regular_descriptor",
        "too_many_days",
        "too_many_recordings",
        "oversized_file",
        "nonconsecutive_days",
        "duplicate_day",
        "declared_count_mismatch",
    ),
)
def test_file_timeline_fails_closed_at_every_file_and_descriptor_boundary(
    tmp_path: Path,
    case: str,
) -> None:
    fixture = _file_fixture(tmp_path / "boundary")
    corpus_path = _CORPUS_NAME
    max_days = _MAX_DAYS
    max_recordings = _MAX_RECORDINGS
    max_file_bytes = _MAX_FILE_BYTES

    if case == "corpus_traversal":
        outside = fixture.corpus_root.parent / "outside.json"
        outside.write_bytes(fixture.corpus_path.read_bytes())
        corpus_path = "../outside.json"
    elif case == "corpus_root_symlink":
        outside = fixture.corpus_root.parent / "outside-corpus"
        fixture.corpus_root.rename(outside)
        fixture.corpus_root.symlink_to(outside, target_is_directory=True)
    elif case == "descriptor_symlink":
        outside = fixture.corpus_root.parent / "outside-descriptor.json"
        fixture.corpus_path.replace(outside)
        fixture.corpus_path.symlink_to(outside)
    elif case == "recording_symlink":
        request_hash = fixture.days[0].request_hashes[0]
        response_path = fixture.response_path(request_hash)
        outside = fixture.recordings_root.parent / "outside-response"
        response_path.replace(outside)
        response_path.symlink_to(outside)
    elif case == "checkpoint_root_symlink":
        outside = fixture.checkpoints_root.parent / "outside-checkpoints"
        fixture.checkpoints_root.rename(outside)
        fixture.checkpoints_root.symlink_to(outside, target_is_directory=True)
    elif case == "extra_corpus_file":
        (fixture.corpus_root / "unlisted.json").write_text("{}", encoding="utf-8")
    elif case == "extra_recording_file":
        (fixture.recordings_root / ("f" * 64)).write_bytes(b"{}")
    elif case == "extra_checkpoint_file":
        (fixture.checkpoints_root / "unrecognized.checkpoint").write_bytes(b"{}")
    elif case == "non_regular_descriptor":
        fixture.corpus_path.unlink()
        fixture.corpus_path.mkdir()
    elif case == "too_many_days":
        max_days = _DAY_COUNT - 1
    elif case == "too_many_recordings":
        max_recordings = sum(len(day.request_hashes) for day in fixture.days) - 1
    elif case == "oversized_file":
        max_file_bytes = 32
    elif case in {"nonconsecutive_days", "duplicate_day", "declared_count_mismatch"}:
        descriptor = deepcopy(fixture.descriptor)
        days = [_as_mutable_mapping(item) for item in _as_list(descriptor["days"])]
        if case == "nonconsecutive_days":
            days[3]["simulated_date"] = "2026-06-09"
        elif case == "duplicate_day":
            days[3]["simulated_date"] = days[2]["simulated_date"]
        else:
            descriptor["day_count"] = _DAY_COUNT - 1
        _write_json(fixture.corpus_path, descriptor)
    else:
        pytest.fail(f"unknown boundary case: {case}")

    with pytest.MonkeyPatch.context() as monkeypatch:
        network_attempts = _install_network_tripwire(monkeypatch)
        with pytest.raises((OSError, RuntimeError, ValueError)):
            _invoke(
                fixture,
                run_ids=_run_ids("rejected"),
                execution_orders=_execution_orders(reverse_keys=False, alternate=False),
                corpus_path=corpus_path,
                max_days=max_days,
                max_recordings=max_recordings,
                max_file_bytes=max_file_bytes,
            )

    assert network_attempts == []
