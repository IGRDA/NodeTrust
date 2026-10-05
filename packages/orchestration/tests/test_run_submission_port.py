"""T299 RED contract for the filesystem-backed PROFILE submission boundary."""

from __future__ import annotations

import hashlib
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol, cast
from uuid import UUID

import nodetrust_orchestration as orchestration
import pytest
import rfc8785
from hypothesis import given, settings
from hypothesis import strategies as st
from nodetrust_contracts import QueryProfile, ResearchTask, RunConfig, RunEnvelope
from nodetrust_orchestration import ArtifactMailbox, ArtifactReference

REPO_ROOT = Path(__file__).resolve().parents[3]
RUN_CONFIG_PATH = REPO_ROOT / "experiments/configs/m1-synthetic.json"

RUN_ID = UUID("70000000-0000-4000-8000-000000000001")
TASK_ID = UUID("70000000-0000-4000-8000-000000000002")
LATER_RUN_ID = UUID("70000000-0000-4000-8000-000000000003")
LATER_TASK_ID = UUID("70000000-0000-4000-8000-000000000004")
ENTITY_ID = UUID("70000000-0000-4000-8000-000000000005")
ARTIFACT_ID = UUID("70000000-0000-4000-8000-000000000006")
RECORDED_AT = datetime(2026, 6, 2, 0, 0, 1, tzinfo=UTC)
LATER_RECORDED_AT = datetime(2026, 6, 2, 0, 0, 2, tzinfo=UTC)

type _JsonValue = None | bool | int | float | str | list["_JsonValue"] | dict[str, "_JsonValue"]


class _RunSubmissionPort(Protocol):
    def start_run(self, request: QueryProfile) -> RunEnvelope: ...

    def get_run(self, run_id: UUID) -> RunEnvelope | None: ...


class _RunSubmissionFactory(Protocol):
    def __call__(
        self,
        mailbox: ArtifactMailbox,
        *,
        run_config: RunConfig,
        recorded_at: Callable[[], datetime],
        new_run_id: Callable[[str], UUID],
        new_task_id: Callable[[str], UUID],
    ) -> _RunSubmissionPort: ...


@dataclass(frozen=True, slots=True)
class _Publication:
    reference: ArtifactReference
    payload: bytes


class _RecordingMailbox(ArtifactMailbox):
    def __init__(self, root: Path, *, max_artifact_bytes: int) -> None:
        super().__init__(root, max_artifact_bytes=max_artifact_bytes)
        self.publications: list[_Publication] = []

    def publish(
        self,
        *,
        message_type: str,
        payload: bytes,
        producer_id: str,
        target_actor: str,
        entity_id: str,
        ordering_key: str,
    ) -> ArtifactReference:
        reference = super().publish(
            message_type=message_type,
            payload=payload,
            producer_id=producer_id,
            target_actor=target_actor,
            entity_id=entity_id,
            ordering_key=ordering_key,
        )
        self.publications.append(_Publication(reference=reference, payload=payload))
        return reference


@dataclass(slots=True)
class _FixedClock:
    value: datetime

    def __call__(self) -> datetime:
        return self.value


@dataclass(slots=True)
class _KeyedId:
    value: UUID
    keys: list[str] = field(default_factory=list)

    def __call__(self, submission_key: str) -> UUID:
        self.keys.append(submission_key)
        return self.value


def _factory() -> _RunSubmissionFactory:
    operation = getattr(orchestration, "create_run_submission_port", None)
    assert callable(operation), (
        "T299 requires the public operation nodetrust_orchestration.create_run_submission_port"
    )
    return cast(_RunSubmissionFactory, operation)


def _accepted_config() -> RunConfig:
    return RunConfig.model_validate_json(RUN_CONFIG_PATH.read_text(encoding="utf-8"))


def _profile_request(*, as_of: str = "2026-06-01T23:59:59Z") -> QueryProfile:
    return QueryProfile.model_validate(
        {
            "document_type": "PROFILE_REQUEST",
            "schema_version": "1.0.0",
            "entity_ref": str(ENTITY_ID),
            "as_of": as_of,
        }
    )


def _new_port(
    mailbox: ArtifactMailbox,
    *,
    run_config: RunConfig,
    run_id: UUID,
    task_id: UUID,
    recorded_at: datetime,
) -> tuple[_RunSubmissionPort, _KeyedId, _KeyedId]:
    run_ids = _KeyedId(run_id)
    task_ids = _KeyedId(task_id)
    port = _factory()(
        mailbox,
        run_config=run_config,
        recorded_at=_FixedClock(recorded_at),
        new_run_id=run_ids,
        new_task_id=task_ids,
    )
    return port, run_ids, task_ids


def _canonical_bytes(value: object) -> bytes:
    return rfc8785.dumps(cast(_JsonValue, value))


def _published_envelopes(mailbox: _RecordingMailbox) -> list[_Publication]:
    return [
        publication
        for publication in mailbox.publications
        if publication.reference.message_type == "RunEnvelope"
    ]


def _assert_submission_only_capability(port: _RunSubmissionPort) -> None:
    public_operations = {
        name for name in dir(port) if not name.startswith("_") and callable(getattr(port, name))
    }
    assert public_operations == {"get_run", "start_run"}


def _running_successor(planned: RunEnvelope) -> RunEnvelope:
    payload = planned.model_dump(mode="json")
    payload["state"] = {"state": "running"}
    payload["coverage"] = {
        **payload["coverage"],
        "status": "in_progress",
    }
    payload["started_at"] = "2026-06-02T00:00:03Z"
    return RunEnvelope.model_validate(payload)


def _partial_successor(planned: RunEnvelope) -> RunEnvelope:
    payload = planned.model_dump(mode="json")
    payload["state"] = {
        "state": "partial",
        "failures": [
            {
                "category": "budget_exhausted",
                "code": "RESEARCH_BUDGET_EXHAUSTED",
                "coverage_impact": {"failed": 1, "unresolved": 1},
                "detail": "One approved source remains unchecked after the bounded task.",
                "next_options": [
                    {
                        "action": "resume_next_run",
                        "description": "Carry the named open question into the next bounded run.",
                        "requires_authorization": False,
                    }
                ],
                "retryable": True,
                "stage": "research",
            }
        ],
    }
    payload["coverage"] = {
        **payload["coverage"],
        "status": "partial",
        "checked": 1,
        "failed": 1,
        "unresolved": 1,
        "open_questions": ["Check the remaining approved primary source."],
    }
    limits = payload["budget"]["limits"]
    payload["budget"] = {
        **payload["budget"],
        "status": "exhausted",
        "exhausted_dimensions": ["tool_calls"],
        "usage": {
            **payload["budget"]["usage"],
            "tool_calls": limits["max_tool_calls"],
        },
    }
    payload["semantic_projection"] = {
        "projection_version": "1.0.0",
        "canonicalization": "RFC8785",
        "digest_algorithm": "sha256",
        "semantic_digest": "a" * 64,
        "artifact_id": str(ARTIFACT_ID),
    }
    payload["artifacts"] = [
        {
            "artifact_type": "semantic_artifact",
            "artifact_id": str(ARTIFACT_ID),
            "digest_algorithm": "sha256",
            "digest": "a" * 64,
            "size_bytes": 128,
        }
    ]
    payload["started_at"] = "2026-06-02T00:00:03Z"
    payload["finished_at"] = "2026-06-02T00:00:04Z"
    payload["recorded_to"] = "2026-06-02T00:00:04Z"
    return RunEnvelope.model_validate(payload)


@settings(max_examples=6, deadline=None)
@given(equivalent_as_of=st.sampled_from(("2026-06-01T23:59:59Z", "2026-06-01T23:59:59+00:00")))
def test_canonical_profile_submission_is_durable_and_idempotent(
    equivalent_as_of: str,
) -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory)
        mailbox = _RecordingMailbox(root, max_artifact_bytes=1_000_000)
        config = _accepted_config()
        request = _profile_request()
        port, run_ids, task_ids = _new_port(
            mailbox,
            run_config=config,
            run_id=RUN_ID,
            task_id=TASK_ID,
            recorded_at=RECORDED_AT,
        )
        _assert_submission_only_capability(port)
        first = port.start_run(request)

        assert isinstance(first, RunEnvelope)
        assert first.run_id == RUN_ID
        assert first.attempt_number == 1
        assert first.predecessor_run_id is None
        assert first.config_hash == config.config_hash
        assert first.code_commit == config.software.code_commit
        assert first.state.state == "planned"
        assert first.coverage.status == "not_started"
        assert first.semantic_projection is None
        assert first.artifacts == []
        assert first.started_at is None
        assert first.finished_at is None
        assert first.recorded_from == RECORDED_AT
        assert first.recorded_to is None

        equivalent_request = _profile_request(as_of=equivalent_as_of)
        equivalent_config = RunConfig.model_validate(config.model_dump(mode="json"))
        assert run_ids.keys == task_ids.keys
        assert len(run_ids.keys) == 1
        submission_key = run_ids.keys[0]
        assert re.fullmatch(r"[0-9a-f]{64}", submission_key)

        # An independent mailbox proves equivalent generated values produce one RFC 8785
        # identity even when their object identity and accepted UTC spelling differ.
        probe_mailbox = _RecordingMailbox(root / "key-probe", max_artifact_bytes=1_000_000)
        probe_port, probe_run_ids, probe_task_ids = _new_port(
            probe_mailbox,
            run_config=equivalent_config,
            run_id=RUN_ID,
            task_id=TASK_ID,
            recorded_at=RECORDED_AT,
        )
        probe_port.start_run(equivalent_request)
        assert probe_run_ids.keys == [submission_key]
        assert probe_task_ids.keys == [submission_key]

        # A fresh adapter over the original mailbox represents an API process restart.
        # The persisted canonical key must retain the first envelope and task identities.
        restarted_mailbox = _RecordingMailbox(root, max_artifact_bytes=1_000_000)
        restarted_port, restarted_run_ids, restarted_task_ids = _new_port(
            restarted_mailbox,
            run_config=equivalent_config,
            run_id=LATER_RUN_ID,
            task_id=LATER_TASK_ID,
            recorded_at=LATER_RECORDED_AT,
        )
        replayed = restarted_port.start_run(equivalent_request)

        assert replayed == first
        assert restarted_run_ids.keys == []
        assert restarted_task_ids.keys == []
        ready = restarted_mailbox.list_ready(target_actor="researcher")
        assert len(ready) == 1
        reference = ready[0]
        assert reference.message_type == "ResearchTask"
        assert reference.producer_id == "planner"
        assert reference.target_actor == "researcher"
        assert reference.entity_id == str(ENTITY_ID)
        assert not [
            item
            for item in restarted_mailbox.list_ready(target_actor="planner")
            if item.message_type == "ResearchTask"
        ], "ARC-010 forbids addressing the Planner's ResearchTask to the Planner"

        lease = restarted_mailbox.claim_next(
            target_actor="researcher",
            owner_id="researcher-test-reader",
        )
        assert lease is not None
        task_bytes = restarted_mailbox.read_payload(
            lease,
            owner_id="researcher-test-reader",
        )
        task = ResearchTask.model_validate_json(task_bytes)
        assert task.run_id == first.run_id
        assert task.task_id == TASK_ID
        assert task.entity_id == request.entity_ref
        assert task.as_of == request.as_of.date()
        assert task.seed == config.world_clock.seed
        assert task.allowed_sources == [
            adapter.adapter for adapter in config.source_policy.adapters if adapter.enabled
        ]
        assert not set(task.allowed_sources).intersection(config.source_policy.denied_adapters)
        assert task.question in first.coverage.open_questions
        assert task.budget.max_tokens_in + task.budget.max_tokens_out <= config.budgets.max_tokens
        assert task.budget.max_cost_usd * 1_000_000 <= config.budgets.max_cost_microusd
        assert task.budget.max_tool_calls <= config.budgets.max_source_requests
        assert task.budget.max_wall_seconds <= config.budgets.max_task_seconds
        assert reference.content_digest == f"sha256:{hashlib.sha256(task_bytes).hexdigest()}"

        planned_publications = _published_envelopes(mailbox)
        assert len(planned_publications) == 1
        assert RunEnvelope.model_validate_json(planned_publications[0].payload) == first


def test_submission_rejects_non_request_or_unvalidated_boundary_values(
    tmp_path: Path,
) -> None:
    mailbox = _RecordingMailbox(tmp_path, max_artifact_bytes=1_000_000)
    config = _accepted_config()
    port, run_ids, task_ids = _new_port(
        mailbox,
        run_config=config,
        run_id=RUN_ID,
        task_id=TASK_ID,
        recorded_at=RECORDED_AT,
    )
    request = _profile_request()
    profile_result = QueryProfile.model_validate(
        {
            "document_type": "PROFILE_RESULT",
            "schema_version": "1.0.0",
            "entity_ref": str(ENTITY_ID),
            "as_of": "2026-06-01T23:59:59Z",
        }
    )

    with pytest.raises((TypeError, ValueError)):
        port.start_run(profile_result)
    with pytest.raises((TypeError, ValueError)):
        port.start_run(cast(QueryProfile, request.model_dump(mode="json")))

    assert mailbox.list_ready(target_actor="researcher") == ()
    assert mailbox.list_ready(target_actor="planner") == ()
    assert run_ids.keys == []
    assert task_ids.keys == []


def test_factory_rejects_a_generated_config_with_a_stale_canonical_hash(
    tmp_path: Path,
) -> None:
    accepted = _accepted_config()
    stale_payload = accepted.model_dump(mode="json")
    stale_payload["budgets"]["max_task_seconds"] += 1
    stale = RunConfig.model_validate(stale_payload)
    assert stale.config_hash == accepted.config_hash

    with pytest.raises((TypeError, ValueError)):
        _new_port(
            _RecordingMailbox(tmp_path, max_artifact_bytes=1_000_000),
            run_config=stale,
            run_id=RUN_ID,
            task_id=TASK_ID,
            recorded_at=RECORDED_AT,
        )

    with pytest.raises((TypeError, ValueError)):
        _factory()(
            _RecordingMailbox(tmp_path / "raw-config", max_artifact_bytes=1_000_000),
            run_config=cast(RunConfig, accepted.model_dump(mode="json")),
            recorded_at=_FixedClock(RECORDED_AT),
            new_run_id=_KeyedId(RUN_ID),
            new_task_id=_KeyedId(TASK_ID),
        )


def test_later_running_and_partial_envelopes_are_read_from_immutable_mailbox_messages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def deny_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the run-submission port attempted network access")

    monkeypatch.setattr(socket, "create_connection", deny_network)
    monkeypatch.setattr(socket, "getaddrinfo", deny_network)

    mailbox = _RecordingMailbox(tmp_path, max_artifact_bytes=1_000_000)
    port, _, _ = _new_port(
        mailbox,
        run_config=_accepted_config(),
        run_id=RUN_ID,
        task_id=TASK_ID,
        recorded_at=RECORDED_AT,
    )
    _assert_submission_only_capability(port)
    assert port.get_run(LATER_RUN_ID) is None
    planned = port.start_run(_profile_request())
    status_publications = _published_envelopes(mailbox)
    assert len(status_publications) == 1
    status_channel = status_publications[0].reference
    assert status_channel.message_type == "RunEnvelope"
    assert status_channel.message_type not in {
        "ResearchTask",
        "EvidencePack",
        "ClaimSet",
        "SignedClaimSetReference",
    }, "an operational RunEnvelope is not an ARC-010 Producer handoff message"

    running = _running_successor(planned)
    mailbox.publish(
        message_type="RunEnvelope",
        payload=_canonical_bytes(running.model_dump(mode="json")),
        producer_id=status_channel.producer_id,
        target_actor=status_channel.target_actor,
        entity_id=status_channel.entity_id,
        ordering_key="z-running",
    )
    active = port.get_run(RUN_ID)
    assert isinstance(active, RunEnvelope)
    assert active == running
    assert active.state.state == "running"

    partial = _partial_successor(planned)
    mailbox.publish(
        message_type="RunEnvelope",
        payload=_canonical_bytes(partial.model_dump(mode="json")),
        producer_id=status_channel.producer_id,
        target_actor=status_channel.target_actor,
        entity_id=status_channel.entity_id,
        ordering_key="zz-partial",
    )
    later = port.get_run(RUN_ID)
    assert isinstance(later, RunEnvelope)
    assert later == partial
    assert later.state.state == "partial"
    assert later.coverage.status == "partial"
    assert later.coverage.open_questions
    assert later.model_dump(mode="json")["state"]["failures"][0]["next_options"]
