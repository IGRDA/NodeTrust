"""T020: live source/model capture is exactly replayable without live capabilities."""

from __future__ import annotations

import inspect
import re
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from importlib import import_module
from typing import Protocol, cast

from nodetrust_orchestration import canonicalize_rfc8785

CAPTURE_RUN_ID = "11111111-1111-4111-8111-111111111111"
REPLAY_RUN_ID = "22222222-2222-4222-8222-222222222222"
MISSING_RUN_ID = "33333333-3333-4333-8333-333333333333"
REQUEST: Mapping[str, object] = {
    "entity_id": "company:acme",
    "as_of": "2026-09-10",
    "question": "Who owns Acme?",
}
_REQUEST_HASH = re.compile(r"sha256:[0-9a-f]{64}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
type JsonScalar = None | bool | int | float | str
type JsonValue = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]


class _SourcePort(Protocol):
    def fetch(self, request: Mapping[str, object]) -> Mapping[str, object]: ...


class _ModelPort(Protocol):
    def complete(self, *, role: str, prompt: str, schema: type[object]) -> object: ...


class _CommitPort(Protocol):
    def commit(self, *, run_id: str, semantic_result: Mapping[str, object]) -> None: ...


class _Capture(Protocol):
    def __call__(
        self,
        *,
        request: Mapping[str, object],
        run_id: str,
        source: _SourcePort,
        model: _ModelPort,
        recordings: MutableMapping[str, bytes],
        committer: _CommitPort,
    ) -> Mapping[str, object]: ...


class _Replay(Protocol):
    def __call__(
        self,
        *,
        request: Mapping[str, object],
        run_id: str,
        replay_of: str,
        recordings: Mapping[str, bytes],
        committer: _CommitPort,
    ) -> Mapping[str, object]: ...


@dataclass(slots=True)
class _Network:
    calls: int = 0

    def fetch(self, request: Mapping[str, object]) -> Mapping[str, object]:
        self.calls += 1
        assert request == REQUEST
        return {
            "document_version_id": "document:acme-2026-09-10",
            "source_id": "source:primary-register",
            "content": "Acme is owned by Beta.",
            "evidence": {
                "evidence_id": "evidence:ownership",
                "quoted_text": "owned by Beta",
            },
        }


@dataclass(slots=True)
class _Source:
    network: _Network
    calls: int = 0

    def fetch(self, request: Mapping[str, object]) -> Mapping[str, object]:
        self.calls += 1
        return self.network.fetch(request)


@dataclass(frozen=True, slots=True)
class _ModelOutcome:
    request_id: str
    run_id: str
    role: str
    binding_id: str
    output: Mapping[str, object]
    provider_request_id: str
    usage: Mapping[str, object]


@dataclass(slots=True)
class _Model:
    calls: int = 0

    def complete(self, *, role: str, prompt: str, schema: type[object]) -> object:
        self.calls += 1
        assert role == "extractor"
        assert "Acme is owned by Beta" in prompt
        assert isinstance(schema, type)
        return _ModelOutcome(
            request_id="44444444-4444-4444-8444-444444444444",
            run_id=CAPTURE_RUN_ID,
            role=role,
            binding_id="a" * 64,
            output={
                "claims": [
                    {
                        "subject": "company:acme",
                        "predicate": "owns",
                        "object": "company:beta",
                        "evidence_ids": ["evidence:ownership"],
                    }
                ]
            },
            provider_request_id="mistral-request-1",
            usage={"input_tokens": 24, "output_tokens": 18},
        )


@dataclass(slots=True)
class _Committer:
    commits: list[tuple[str, bytes]] = field(default_factory=list)

    def commit(self, *, run_id: str, semantic_result: Mapping[str, object]) -> None:
        projection = cast(JsonValue, dict(semantic_result))
        self.commits.append((run_id, canonicalize_rfc8785(projection)))


def _public_api() -> tuple[_Capture, _Replay]:
    module = import_module("nodetrust_worker.production_ports")
    capture_candidate: object = getattr(module, "execute_live_capture", None)
    replay_candidate: object = getattr(module, "execute_offline_replay", None)
    assert callable(capture_candidate), "T020 requires public execute_live_capture"
    assert callable(replay_candidate), "T020 requires public execute_offline_replay"
    return cast(_Capture, capture_candidate), cast(_Replay, replay_candidate)


def _request_hashes(result: Mapping[str, object]) -> Mapping[str, str]:
    value = result.get("request_hashes")
    assert isinstance(value, Mapping)
    assert set(value) == {"source", "model"}
    assert all(isinstance(key, str) and isinstance(item, str) for key, item in value.items())
    return cast(Mapping[str, str], value)


def _strings(result: Mapping[str, object], field_name: str) -> tuple[str, ...]:
    value = result.get(field_name)
    assert isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))
    assert all(isinstance(item, str) for item in value)
    return tuple(cast(Sequence[str], value))


def test_live_capture_replays_exact_semantics_and_a_recording_miss_never_falls_back() -> None:
    capture_run, replay_run = _public_api()
    assert {
        "source",
        "model",
        "network",
        "live_call",
        "fallback",
    }.isdisjoint(inspect.signature(replay_run).parameters)

    network = _Network()
    source = _Source(network)
    model = _Model()
    committer = _Committer()
    recordings: dict[str, bytes] = {}

    captured = capture_run(
        request=REQUEST,
        run_id=CAPTURE_RUN_ID,
        source=source,
        model=model,
        recordings=recordings,
        committer=committer,
    )
    hashes = _request_hashes(captured)
    assert captured["outcome"] == "completed"
    assert captured["run_id"] == CAPTURE_RUN_ID
    assert captured["replay_of"] is None
    assert isinstance(captured["semantic_digest"], str)
    assert _DIGEST.fullmatch(captured["semantic_digest"])
    assert all(_REQUEST_HASH.fullmatch(value) for value in hashes.values())
    assert set(recordings) == set(hashes.values())
    assert source.calls == network.calls == model.calls == 1
    assert len(committer.commits) == 1

    frozen_recordings = dict(recordings)
    replayed = replay_run(
        request=REQUEST,
        run_id=REPLAY_RUN_ID,
        replay_of=CAPTURE_RUN_ID,
        recordings=frozen_recordings,
        committer=committer,
    )

    assert replayed["outcome"] == "completed"
    assert replayed["run_id"] == REPLAY_RUN_ID
    assert replayed["replay_of"] == CAPTURE_RUN_ID
    assert replayed["semantic_digest"] == captured["semantic_digest"]
    assert _request_hashes(replayed) == hashes
    assert recordings == frozen_recordings
    assert source.calls == network.calls == model.calls == 1
    assert [run_id for run_id, _ in committer.commits] == [CAPTURE_RUN_ID, REPLAY_RUN_ID]
    assert committer.commits[0][1] == committer.commits[1][1]

    missing_hash = hashes["model"]
    incomplete_recordings = dict(frozen_recordings)
    del incomplete_recordings[missing_hash]
    commit_count = len(committer.commits)
    incomplete = replay_run(
        request=REQUEST,
        run_id=MISSING_RUN_ID,
        replay_of=CAPTURE_RUN_ID,
        recordings=incomplete_recordings,
        committer=committer,
    )

    assert incomplete["outcome"] == "incomplete"
    assert incomplete["run_id"] == MISSING_RUN_ID
    assert incomplete["replay_of"] == CAPTURE_RUN_ID
    assert incomplete["semantic_digest"] is None
    assert _strings(incomplete, "failure_categories") == ("recording_miss",)
    assert incomplete["missing_request_hash"] == missing_hash
    assert "authorized_capture" in _strings(incomplete, "next_options")
    assert len(committer.commits) == commit_count
    assert source.calls == network.calls == model.calls == 1
