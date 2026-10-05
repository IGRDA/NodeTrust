"""M1 deterministic capture/replay contract for BEH-034 and INV-080/104."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from importlib import import_module
from typing import Literal, Protocol, cast
from uuid import UUID

import pytest
import rfc8785
from hypothesis import given, settings
from hypothesis import strategies as st

_CAPTURE_RUN_ID = UUID("10000000-0000-4000-8000-000000000001")
_REPLAY_RUN_ID = UUID("10000000-0000-4000-8000-000000000002")
_CHANGED_RUN_ID = UUID("10000000-0000-4000-8000-000000000003")
_FORBIDDEN_LABEL_KEYS = {
    "expected_labels",
    "gold_facts",
    "gold_labels",
    "prelinked_answers",
}

type _JsonValue = None | bool | int | float | str | list[_JsonValue] | dict[str, _JsonValue]


class _RecordingStorePort(Protocol):
    def get_exact(self, request_hash: str) -> bytes | None: ...

    def put(self, request_hash: str, response: bytes) -> None: ...


class _ExternalCall(Protocol):
    def __call__(self, request: Mapping[str, object]) -> bytes: ...


class _RunEnvelope(Protocol):
    @property
    def run_id(self) -> UUID: ...

    @property
    def mode(self) -> Literal["capture", "replay"]: ...

    @property
    def replay_of(self) -> UUID | None: ...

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


class _ReplayRunner(Protocol):
    def run_one_day(
        self,
        run_input: Mapping[str, object],
        *,
        mode: Literal["capture", "replay"],
        run_id: UUID,
        replay_of: UUID | None,
        execution_order: Sequence[str],
    ) -> _ReplayResult: ...


class _ReplayRunnerFactory(Protocol):
    def __call__(
        self,
        *,
        recordings: _RecordingStorePort,
        source_call: _ExternalCall,
        model_call: _ExternalCall,
    ) -> _ReplayRunner: ...


def _runner_factory() -> _ReplayRunnerFactory:
    public = import_module("nodetrust_simulation")
    return cast(_ReplayRunnerFactory, getattr(public, "ReplayRunner"))


def _canonical_bytes(value: object) -> bytes:
    return rfc8785.dumps(cast(_JsonValue, value))


def _canonical_digest(value: object) -> str:
    return f"sha256:{sha256(_canonical_bytes(value)).hexdigest()}"


def _bytes_digest(value: bytes) -> str:
    return f"sha256:{sha256(value).hexdigest()}"


@dataclass(frozen=True, slots=True)
class _Fixture:
    run_input: Mapping[str, object]
    requests: tuple[Mapping[str, object], ...]
    responses: Mapping[str, bytes]
    expected_artifact: Mapping[str, object]
    config_hash: str


def _fixture(*, acceptance_threshold_bps: int = 8_000) -> _Fixture:
    seed = 104_729
    day_start = "2026-06-01T00:00:00Z"
    day_end = "2026-06-02T00:00:00Z"
    source_snapshot_digest = _bytes_digest(b"synthetic-source-snapshot-v1")
    document_digest = _bytes_digest(b"Acme Holdings owns 51 percent of Beta SA.")
    label_digest = _bytes_digest(b"opaque-human-label-artifact-v1")
    config: dict[str, object] = {
        "config_version": "m1-replay-v1",
        "day_start": day_start,
        "day_end": day_end,
        "acceptance_threshold_bps": acceptance_threshold_bps,
        "extractor_provider": "mistral",
        "judge_provider": "gemini",
    }
    config_hash = _canonical_digest(config)
    claim_id = "30000000-0000-4000-8000-000000000001"
    proposal_id = "35000000-0000-4000-8000-000000000001"
    evidence_id = "37500000-0000-4000-8000-000000000001"
    typed_input: dict[str, object] = {
        "target_ref": "company:synthetic:acme",
        "label_artifact_ref": f"artifact:{label_digest}",
        "label_artifact_digest": label_digest,
    }
    world_clock: dict[str, object] = {
        "mode": "synthetic",
        "as_of": "2026-06-01T23:59:59Z",
        "day_start": day_start,
        "day_end": day_end,
        "seed": seed,
    }
    source_request: dict[str, object] = {
        "request_id": "source.fetch",
        "kind": "source",
        "provider": "synthetic",
        "version": "1.0.0",
        "role": "researcher",
        "prompt_hash": None,
        "output_schema_hash": _bytes_digest(b"document-version-schema-v1"),
        "parameters": {"limit": 1},
        "seed": seed,
        "source_snapshot_digest": source_snapshot_digest,
        "config_hash": config_hash,
        "payload": {
            "target_ref": typed_input["target_ref"],
            "as_of": world_clock["as_of"],
        },
    }
    model_request: dict[str, object] = {
        "request_id": "model.extract",
        "kind": "model",
        "provider": "mistral",
        "version": "m1-extractor-v1",
        "role": "extractor",
        "prompt_hash": _bytes_digest(b"m1-extraction-prompt-v1"),
        "output_schema_hash": _bytes_digest(b"claim-set-schema-v1"),
        "parameters": {
            "temperature": 0,
            "acceptance_threshold_bps": acceptance_threshold_bps,
        },
        "seed": seed,
        "source_snapshot_digest": source_snapshot_digest,
        "config_hash": config_hash,
        "payload": {"document_digest": document_digest},
    }
    judge_request: dict[str, object] = {
        "request_id": "model.judge",
        "kind": "model",
        "provider": "gemini",
        "version": "m1-judge-v1",
        "role": "adjudicator",
        "prompt_hash": _bytes_digest(b"m1-adjudication-prompt-v1"),
        "output_schema_hash": _bytes_digest(b"decision-event-schema-v1"),
        "parameters": {
            "temperature": 0,
            "acceptance_threshold_bps": acceptance_threshold_bps,
        },
        "seed": seed,
        "source_snapshot_digest": source_snapshot_digest,
        "config_hash": config_hash,
        "payload": {"claim_id": claim_id, "evidence_proposal_id": proposal_id},
    }
    requests = (source_request, model_request, judge_request)

    accepted = acceptance_threshold_bps <= 9_000
    decision_outcome = "accept" if accepted else "review"
    document = {
        "document_version_id": "20000000-0000-4000-8000-000000000001",
        "source_id": "synthetic-registry",
        "content_digest": document_digest,
        "fetched_at": "2026-06-01T09:00:00Z",
        "published_at": "2026-06-01T08:00:00Z",
    }
    claim = {
        "claim_id": claim_id,
        "subject_ref": "company:synthetic:acme",
        "predicate": "beneficially_owns",
        "object_ref": "company:synthetic:beta",
        "value": 51,
    }
    evidence_proposal = {
        "evidence_proposal_id": proposal_id,
        "claim_id": claim_id,
        "document_version_id": document["document_version_id"],
        "quoted_text": "Acme Holdings owns 51 percent of Beta SA.",
        "start_offset": 0,
        "end_offset": 41,
        "extractor_provider": "mistral",
    }
    evidence_span = {
        "evidence_id": evidence_id,
        "evidence_proposal_id": proposal_id,
        "claim_id": claim_id,
        "entailment": "entailed",
        "judge_provider": "gemini",
    }
    decision = {
        "decision_id": "40000000-0000-4000-8000-000000000001",
        "claim_id": claim["claim_id"],
        "outcome": decision_outcome,
    }
    fact_changes: list[object] = []
    if accepted:
        fact_changes.append(
            {
                "fact_id": "50000000-0000-4000-8000-000000000001",
                "claim_id": claim["claim_id"],
                "evidence_ids": [evidence_id],
                "change": "accepted",
            }
        )

    source_fragment: dict[str, object] = {
        "request_id": "source.fetch",
        "typed_outputs": {"documents": [document]},
        "coverage": [{"scope": "source:synthetic-registry", "status": "complete"}],
        "source_digests": [document_digest],
        "explicit_unknowns": [],
        "open_questions": [],
        "failure_categories": [],
    }
    extraction_fragment: dict[str, object] = {
        "request_id": "model.extract",
        "typed_outputs": {
            "claims": [claim],
            "evidence_proposals": [evidence_proposal],
        },
        "coverage": [],
        "source_digests": [],
        "explicit_unknowns": [{"path": "claim.valid_to", "reason": "source states no end date"}],
        "open_questions": [],
        "failure_categories": [],
    }
    judge_fragment: dict[str, object] = {
        "request_id": "model.judge",
        "typed_outputs": {
            "evidence_spans": [evidence_span],
            "decisions": [decision],
            "accepted_fact_changes": fact_changes,
        },
        "coverage": [{"scope": "predicate:beneficially_owns", "status": "complete"}],
        "source_digests": [],
        "explicit_unknowns": [],
        "open_questions": [],
        "failure_categories": [],
    }
    responses = {
        "source.fetch": _canonical_bytes(source_fragment),
        "model.extract": _canonical_bytes(extraction_fragment),
        "model.judge": _canonical_bytes(judge_fragment),
    }
    request_hashes = tuple(sorted(_canonical_digest(request) for request in requests))
    recording_pairs = [
        {
            "request_hash": _canonical_digest(request),
            "response_digest": _bytes_digest(responses[cast(str, request["request_id"])]),
        }
        for request in requests
    ]
    recording_pairs.sort(key=lambda pair: pair["request_hash"])
    recording_set_digest = _canonical_digest(recording_pairs)
    expected_artifact: dict[str, object] = {
        "schema": "nodetrust.semantic-artifact",
        "schema_version": "1.0.0",
        "contract_versions": {
            "claim": "1.0.0",
            "decision": "1.0.0",
            "document_version": "1.0.0",
            "evidence": "1.0.0",
            "evidence_proposal": "1.0.0",
            "run_envelope": "1.0.0",
        },
        "config_hash": config_hash,
        "world_clock": world_clock,
        "source_snapshot_digest": source_snapshot_digest,
        "recording_set_digest": recording_set_digest,
        "request_hashes": list(request_hashes),
        "seed": seed,
        "typed_input": typed_input,
        "typed_outputs": {
            "documents": [document],
            "claims": [claim],
            "evidence_proposals": [evidence_proposal],
            "evidence_spans": [evidence_span],
            "decisions": [decision],
            "accepted_fact_changes": fact_changes,
        },
        "coverage": [
            {"scope": "predicate:beneficially_owns", "status": "complete"},
            {"scope": "source:synthetic-registry", "status": "complete"},
        ],
        "explicit_unknowns": [{"path": "claim.valid_to", "reason": "source states no end date"}],
        "open_questions": [],
        "failure_categories": [],
        "source_digests": [document_digest],
        "status": "completed",
    }
    run_input: dict[str, object] = {
        "schema_version": "1.0.0",
        "contract_versions": expected_artifact["contract_versions"],
        "config": config,
        "config_hash": config_hash,
        "world_clock": world_clock,
        "source_snapshot_digest": source_snapshot_digest,
        "seed": seed,
        "typed_input": typed_input,
        "requests": list(requests),
    }
    return _Fixture(
        run_input=run_input,
        requests=requests,
        responses=responses,
        expected_artifact=expected_artifact,
        config_hash=config_hash,
    )


@dataclass(slots=True)
class _MemoryRecordings:
    records: dict[str, bytes] = field(default_factory=dict)
    lookup_calls: list[str] = field(default_factory=list)
    put_calls: list[str] = field(default_factory=list)

    def get_exact(self, request_hash: str) -> bytes | None:
        self.lookup_calls.append(request_hash)
        return self.records.get(request_hash)

    def put(self, request_hash: str, response: bytes) -> None:
        existing = self.records.get(request_hash)
        if existing is not None and existing != response:
            raise ValueError("an immutable recording identity cannot change bytes")
        self.records[request_hash] = response
        self.put_calls.append(request_hash)

    def remove(self, request_hash: str) -> None:
        del self.records[request_hash]


@dataclass(slots=True)
class _LiveClient:
    responses: Mapping[str, bytes]
    calls: list[Mapping[str, object]] = field(default_factory=list)

    def __call__(self, request: Mapping[str, object]) -> bytes:
        retained_request = dict(request)
        self.calls.append(retained_request)
        request_id = retained_request.get("request_id")
        assert isinstance(request_id, str)
        return self.responses[request_id]


@dataclass(slots=True)
class _ForbiddenClient:
    calls: int = 0

    def __call__(self, request: Mapping[str, object]) -> bytes:
        del request
        self.calls += 1
        raise AssertionError("replay attempted a forbidden live source/model call")


def _request_hashes(fixture: _Fixture) -> tuple[str, ...]:
    return tuple(sorted(_canonical_digest(request) for request in fixture.requests))


def _reverse_mapping_order(value: object) -> object:
    if isinstance(value, dict):
        return {key: _reverse_mapping_order(value[key]) for key in reversed(tuple(value.keys()))}
    if isinstance(value, list):
        return [_reverse_mapping_order(item) for item in value]
    return value


def _as_mapping(value: object) -> Mapping[str, object]:
    assert isinstance(value, Mapping)
    return cast(Mapping[str, object], value)


def _as_list(value: object) -> list[object]:
    assert isinstance(value, list)
    return cast(list[object], value)


def _capture(
    fixture: _Fixture,
    *,
    run_id: UUID = _CAPTURE_RUN_ID,
) -> tuple[_ReplayResult, _MemoryRecordings, _LiveClient, _LiveClient]:
    recordings = _MemoryRecordings()
    source = _LiveClient(fixture.responses)
    model = _LiveClient(fixture.responses)
    runner = _runner_factory()(recordings=recordings, source_call=source, model_call=model)
    result = runner.run_one_day(
        fixture.run_input,
        mode="capture",
        run_id=run_id,
        replay_of=None,
        execution_order=("source.fetch", "model.extract", "model.judge"),
    )
    return result, recordings, source, model


@settings(max_examples=12, deadline=None)
@given(
    replay_order=st.permutations(("source.fetch", "model.extract", "model.judge")),
    reverse_map_order=st.booleans(),
)
def test_one_day_capture_and_network_denied_replay_are_byte_identical(
    replay_order: list[str],
    reverse_map_order: bool,
) -> None:
    fixture = _fixture()
    capture, recordings, source, model = _capture(fixture)
    denied_source = _ForbiddenClient()
    denied_model = _ForbiddenClient()
    replay_runner = _runner_factory()(
        recordings=recordings,
        source_call=denied_source,
        model_call=denied_model,
    )
    replay_input = (
        _as_mapping(_reverse_mapping_order(fixture.run_input))
        if reverse_map_order
        else fixture.run_input
    )

    replay = replay_runner.run_one_day(
        replay_input,
        mode="replay",
        run_id=_REPLAY_RUN_ID,
        replay_of=_CAPTURE_RUN_ID,
        execution_order=replay_order,
    )

    expected_bytes = _canonical_bytes(fixture.expected_artifact)
    expected_digest = _bytes_digest(expected_bytes)
    assert capture.semantic_artifact == fixture.expected_artifact
    assert capture.semantic_bytes == expected_bytes
    assert capture.semantic_digest == expected_digest
    assert replay.semantic_artifact == fixture.expected_artifact
    assert replay.semantic_bytes == capture.semantic_bytes
    assert replay.semantic_digest == capture.semantic_digest
    assert capture.request_hashes == _request_hashes(fixture)
    assert replay.request_hashes == capture.request_hashes
    assert set(recordings.records) == set(capture.request_hashes)
    assert len(source.calls) == 1
    assert len(model.calls) == 2
    assert denied_source.calls == 0
    assert denied_model.calls == 0

    assert capture.envelope.run_id == _CAPTURE_RUN_ID
    assert replay.envelope.run_id == _REPLAY_RUN_ID
    assert capture.envelope != replay.envelope
    assert replay.envelope.replay_of == _CAPTURE_RUN_ID
    assert capture.envelope.semantic_digest == expected_digest
    assert replay.envelope.semantic_digest == expected_digest
    assert str(_CAPTURE_RUN_ID).encode() not in replay.semantic_bytes
    assert str(_REPLAY_RUN_ID).encode() not in replay.semantic_bytes
    with pytest.raises((AttributeError, TypeError)):
        setattr(capture.envelope, "run_id", _CHANGED_RUN_ID)
    with pytest.raises((AttributeError, TypeError)):
        setattr(replay.envelope, "run_id", _CHANGED_RUN_ID)


def test_exact_recording_miss_is_incomplete_actionable_and_offline() -> None:
    fixture = _fixture()
    capture, recordings, _, _ = _capture(fixture)
    missing_hash = _canonical_digest(fixture.requests[2])
    recordings.remove(missing_hash)
    denied_source = _ForbiddenClient()
    denied_model = _ForbiddenClient()
    replay_runner = _runner_factory()(
        recordings=recordings,
        source_call=denied_source,
        model_call=denied_model,
    )

    replay = replay_runner.run_one_day(
        fixture.run_input,
        mode="replay",
        run_id=_REPLAY_RUN_ID,
        replay_of=_CAPTURE_RUN_ID,
        execution_order=("model.judge", "model.extract", "source.fetch"),
    )

    assert replay.envelope.status == "incomplete"
    assert replay.envelope.replay_of == capture.envelope.run_id
    assert replay.semantic_digest == _bytes_digest(replay.semantic_bytes)
    assert replay.semantic_bytes == _canonical_bytes(replay.semantic_artifact)
    failures = _as_list(replay.semantic_artifact["failure_categories"])
    assert len(failures) == 1
    failure = _as_mapping(failures[0])
    assert failure == {
        "code": "recording_miss",
        "missing_request_hash": missing_hash,
        "coverage_impact": {"available_requests": 2, "total_requests": 3},
        "actionable_options": [
            {
                "action": "authorized_capture",
                "request_hash": missing_hash,
                "requires_authorization": True,
            }
        ],
    }
    coverage = [_as_mapping(item) for item in _as_list(replay.semantic_artifact["coverage"])]
    assert {
        "scope": "recordings",
        "status": "incomplete",
        "available_requests": 2,
        "total_requests": 3,
    } in coverage
    assert denied_source.calls == 0
    assert denied_model.calls == 0


def test_changed_outcome_bearing_config_changes_request_and_semantic_identity() -> None:
    accepted_fixture = _fixture(acceptance_threshold_bps=8_000)
    review_fixture = _fixture(acceptance_threshold_bps=9_500)
    accepted, _, _, _ = _capture(accepted_fixture)
    reviewed, _, _, _ = _capture(review_fixture, run_id=_CHANGED_RUN_ID)

    assert accepted_fixture.config_hash != review_fixture.config_hash
    assert set(accepted.request_hashes).isdisjoint(reviewed.request_hashes)
    assert accepted.semantic_bytes != reviewed.semantic_bytes
    assert accepted.semantic_digest != reviewed.semantic_digest

    accepted_decision = _as_mapping(
        _as_list(_as_mapping(accepted.semantic_artifact["typed_outputs"])["decisions"])[0]
    )
    reviewed_decision = _as_mapping(
        _as_list(_as_mapping(reviewed.semantic_artifact["typed_outputs"])["decisions"])[0]
    )
    assert accepted_decision["outcome"] == "accept"
    assert reviewed_decision["outcome"] == "review"


def _all_mapping_keys(value: object) -> set[str]:
    if isinstance(value, Mapping):
        keys = {key for key in value if isinstance(key, str)}
        for nested in value.values():
            keys.update(_all_mapping_keys(nested))
        return keys
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        sequence_keys: set[str] = set()
        for nested in value:
            sequence_keys.update(_all_mapping_keys(nested))
        return sequence_keys
    return set()


def test_human_expected_labels_are_not_visible_to_producer_calls() -> None:
    human_only_expected_labels = {
        "secret_marker": "GOLD_ONLY_DO_NOT_EXPOSE_7c539e",
        "expected_outcome": "accept",
    }
    forbidden_marker = human_only_expected_labels["secret_marker"].encode()
    fixture = _fixture()
    capture, _, source, model = _capture(fixture)

    producer_visible: list[object] = [fixture.run_input, *source.calls, *model.calls]
    for value in producer_visible:
        assert _FORBIDDEN_LABEL_KEYS.isdisjoint(_all_mapping_keys(value))
        assert forbidden_marker not in _canonical_bytes(value)

    typed_input = _as_mapping(fixture.run_input["typed_input"])
    assert typed_input["label_artifact_ref"] == (f"artifact:{typed_input['label_artifact_digest']}")
    assert forbidden_marker not in capture.semantic_bytes
    assert human_only_expected_labels not in producer_visible
