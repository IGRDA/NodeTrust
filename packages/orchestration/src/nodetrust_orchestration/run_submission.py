"""Filesystem-backed PROFILE run submission boundary."""

from __future__ import annotations

import hashlib
import hmac
import os
from collections.abc import Callable
from datetime import datetime
from importlib import import_module
from typing import Protocol, cast
from uuid import UUID

import rfc8785

from .artifact_mailbox import ArtifactMailbox, ArtifactReference, MailboxError

type _JsonValue = None | bool | int | float | str | list["_JsonValue"] | dict[str, "_JsonValue"]

_STATUS_ACTOR = "api"
_STATUS_PRODUCER = "orchestrator"
_TASK_ACTOR = "researcher"
_TASK_PRODUCER = "planner"
_PROFILE_REQUEST = "PROFILE_REQUEST"


class _GeneratedModel(Protocol):
    def model_dump(self, *, mode: str, by_alias: bool) -> dict[str, object]: ...


def _generated_type(name: str) -> type[object]:
    candidate = getattr(import_module("nodetrust_contracts"), name, None)
    if not isinstance(candidate, type):
        raise RuntimeError(f"generated contract unavailable: {name}")
    return candidate


_QUERY_PROFILE_TYPE = _generated_type("QueryProfile")
_RESEARCH_TASK_TYPE = _generated_type("ResearchTask")
_RUN_CONFIG_TYPE = _generated_type("RunConfig")
_RUN_ENVELOPE_TYPE = _generated_type("RunEnvelope")


class _FilesystemRunSubmissionPort:
    """Submit one bounded PROFILE task and read its immutable status stream."""

    __slots__ = (
        "_mailbox",
        "_new_run_id",
        "_new_task_id",
        "_recorded_at",
        "_run_config",
    )

    def __init__(
        self,
        mailbox: ArtifactMailbox,
        *,
        run_config: dict[str, _JsonValue],
        recorded_at: Callable[[], datetime],
        new_run_id: Callable[[str], UUID],
        new_task_id: Callable[[str], UUID],
    ) -> None:
        self._mailbox = mailbox
        self._run_config = run_config
        self._recorded_at = recorded_at
        self._new_run_id = new_run_id
        self._new_task_id = new_task_id

    def start_run(self, request: object) -> object:
        """Publish a deterministic, bounded Planner-to-Researcher task once."""
        accepted_request = _validated_profile_request(request)
        submission_key = _submission_key(
            request=accepted_request,
            config_hash=_string_field(self._run_config, "config_hash"),
        )

        existing = self._find_submission(submission_key)
        if existing is not None:
            return existing

        recorded_from = self._recorded_at()
        if not isinstance(recorded_from, datetime) or recorded_from.tzinfo is None:
            raise ValueError("recorded_at must return a timezone-aware datetime")

        run_id = self._new_run_id(submission_key)
        task_id = self._new_task_id(submission_key)
        if not isinstance(run_id, UUID) or not isinstance(task_id, UUID):
            raise TypeError("identifier factories must return UUID values")

        question = _research_question(accepted_request)
        task = _research_task(
            request=accepted_request,
            run_config=self._run_config,
            run_id=run_id,
            task_id=task_id,
            question=question,
        )
        envelope = _planned_envelope(
            run_config=self._run_config,
            run_id=run_id,
            recorded_from=recorded_from,
            question=question,
            submission_key=submission_key,
        )

        self._mailbox.publish(
            message_type="ResearchTask",
            payload=_canonical_model_bytes(task),
            producer_id=_TASK_PRODUCER,
            target_actor=_TASK_ACTOR,
            entity_id=_string_field(accepted_request, "entity_ref"),
            ordering_key=submission_key,
        )
        self._mailbox.publish(
            message_type="RunEnvelope",
            payload=_canonical_model_bytes(envelope),
            producer_id=_STATUS_PRODUCER,
            target_actor=_STATUS_ACTOR,
            entity_id=_string_field(accepted_request, "entity_ref"),
            ordering_key=submission_key,
        )
        return envelope

    def get_run(self, run_id: UUID) -> object | None:
        """Return the latest immutable operational envelope for ``run_id``."""
        if not isinstance(run_id, UUID):
            raise TypeError("run_id must be a UUID")
        latest: object | None = None
        for reference in self._status_references():
            candidate = _read_envelope(self._mailbox, reference)
            if _uuid_field(candidate, "run_id") == run_id:
                latest = candidate
        return latest

    def _find_submission(self, submission_key: str) -> object | None:
        for reference in self._status_references():
            if reference.ordering_key != submission_key:
                continue
            candidate = _read_envelope(self._mailbox, reference)
            if _string_field(_model_payload(candidate), "config_hash") != _string_field(
                self._run_config, "config_hash"
            ):
                raise ValueError("persisted submission configuration mismatch")
            return candidate
        return None

    def _status_references(self) -> tuple[ArtifactReference, ...]:
        return tuple(
            reference
            for reference in self._mailbox.list_ready(target_actor=_STATUS_ACTOR)
            if reference.message_type == "RunEnvelope"
        )


def create_run_submission_port(
    mailbox: ArtifactMailbox,
    *,
    run_config: object,
    recorded_at: Callable[[], datetime],
    new_run_id: Callable[[str], UUID],
    new_task_id: Callable[[str], UUID],
) -> _FilesystemRunSubmissionPort:
    """Create a capability-minimal run submission port bound to one closed config."""
    if not isinstance(mailbox, ArtifactMailbox):
        raise TypeError("mailbox must be an ArtifactMailbox")
    accepted_config = _validated_run_config(run_config)
    if not callable(recorded_at):
        raise TypeError("recorded_at must be callable")
    if not callable(new_run_id) or not callable(new_task_id):
        raise TypeError("identifier factories must be callable")
    return _FilesystemRunSubmissionPort(
        mailbox,
        run_config=accepted_config,
        recorded_at=recorded_at,
        new_run_id=new_run_id,
        new_task_id=new_task_id,
    )


def _validated_profile_request(value: object) -> dict[str, _JsonValue]:
    if not isinstance(value, _QUERY_PROFILE_TYPE):
        raise TypeError("request must be a generated QueryProfile")
    request = _validate_model(
        _QUERY_PROFILE_TYPE,
        _model_payload(cast(_GeneratedModel, value)),
    )
    payload = _model_payload(request)
    if _string_field(payload, "document_type") != _PROFILE_REQUEST:
        raise ValueError("request document_type must be PROFILE_REQUEST")
    return payload


def _validated_run_config(value: object) -> dict[str, _JsonValue]:
    if not isinstance(value, _RUN_CONFIG_TYPE):
        raise TypeError("run_config must be a generated RunConfig")
    config = _validate_model(
        _RUN_CONFIG_TYPE,
        _model_payload(cast(_GeneratedModel, value)),
    )
    canonical = _model_payload(config)
    declared_hash = canonical.pop("config_hash", None)
    if not isinstance(declared_hash, str):
        raise ValueError("run_config config_hash is invalid")
    actual_hash = hashlib.sha256(_canonical_bytes(canonical)).hexdigest()
    if not hmac.compare_digest(declared_hash, actual_hash):
        raise ValueError("run_config config_hash does not match its canonical content")
    canonical["config_hash"] = declared_hash
    return canonical


def _submission_key(*, request: dict[str, _JsonValue], config_hash: str) -> str:
    identity = {
        "config_hash": config_hash,
        "request": request,
    }
    return hashlib.sha256(_canonical_bytes(identity)).hexdigest()


def _research_question(request: dict[str, _JsonValue]) -> str:
    as_of = _request_as_of(request)
    return (
        "Research the configured PROFILE scope for entity "
        f"{_string_field(request, 'entity_ref')} as of {as_of.date().isoformat()}."
    )


def _token_limits(run_config: dict[str, _JsonValue]) -> tuple[int, int]:
    total = _int_field(_object_field(run_config, "budgets"), "max_tokens")
    if total < 2:
        raise ValueError("run_config token budget cannot bound both input and output")
    tokens_in = total // 2
    return tokens_in, total - tokens_in


def _research_task(
    *,
    request: dict[str, _JsonValue],
    run_config: dict[str, _JsonValue],
    run_id: UUID,
    task_id: UUID,
    question: str,
) -> _GeneratedModel:
    tokens_in, tokens_out = _token_limits(run_config)
    budgets = _object_field(run_config, "budgets")
    source_policy = _object_field(run_config, "source_policy")
    world_clock = _object_field(run_config, "world_clock")
    denied = {
        _json_string(value, field="denied_adapters")
        for value in _list_field(source_policy, "denied_adapters")
    }
    allowed_sources: list[str] = []
    for value in _list_field(source_policy, "adapters"):
        adapter = _json_object(value, field="adapters")
        adapter_name = _string_field(adapter, "adapter")
        if _bool_field(adapter, "enabled") and adapter_name not in denied:
            allowed_sources.append(adapter_name)
    return _validate_model(
        _RESEARCH_TASK_TYPE,
        {
            "allowed_sources": allowed_sources,
            "as_of": _request_as_of(request).date().isoformat(),
            "budget": {
                "max_cost_usd": _int_field(budgets, "max_cost_microusd") / 1_000_000,
                "max_tokens_in": tokens_in,
                "max_tokens_out": tokens_out,
                "max_tool_calls": _int_field(budgets, "max_source_requests"),
                "max_wall_seconds": _int_field(budgets, "max_task_seconds"),
            },
            "entity_id": _string_field(request, "entity_ref"),
            "question": question,
            "run_id": str(run_id),
            "seed": _int_field(world_clock, "seed"),
            "task_id": str(task_id),
        },
    )


def _planned_envelope(
    *,
    run_config: dict[str, _JsonValue],
    run_id: UUID,
    recorded_from: datetime,
    question: str,
    submission_key: str,
) -> _GeneratedModel:
    tokens_in, tokens_out = _token_limits(run_config)
    budgets = _object_field(run_config, "budgets")
    recording = _object_field(run_config, "recording")
    software = _object_field(run_config, "software")
    source_policy = _object_field(run_config, "source_policy")
    world_clock = _object_field(run_config, "world_clock")
    max_cost_usd = _int_field(budgets, "max_cost_microusd") / 1_000_000
    recording_digest = _string_field(recording, "recording_set_digest")
    snapshot_digest = _string_field(source_policy, "snapshot_digest")
    empty_usage = {
        "cost_usd": 0,
        "peak_fetches_per_source": 0,
        "tokens_in": 0,
        "tokens_out": 0,
        "tool_calls": 0,
        "wall_seconds": 0,
    }
    recording_set = {
        "digest": recording_digest,
        "digest_algorithm": "sha256",
        "recording_count": 0,
        "recording_set_id": recording_digest,
    }
    return _validate_model(
        _RUN_ENVELOPE_TYPE,
        {
            "artifacts": [],
            "attempt_number": 1,
            "budget": {
                "exhausted_dimensions": [],
                "limits": {
                    "max_cost_usd": max_cost_usd,
                    "max_fetches_per_source": _int_field(budgets, "max_source_requests"),
                    "max_tokens_in": tokens_in,
                    "max_tokens_out": tokens_out,
                    "max_tool_calls": _int_field(budgets, "max_source_requests"),
                    "max_wall_seconds": _int_field(budgets, "max_run_seconds"),
                },
                "status": "within_budget",
                "usage": empty_usage,
            },
            "code_commit": _string_field(software, "code_commit"),
            "config_hash": _string_field(run_config, "config_hash"),
            "coverage": {
                "checked": 0,
                "failed": 0,
                "open_questions": [question],
                "scope_total": 1,
                "status": "not_started",
                "unresolved": 1,
            },
            "execution": {"mode": _string_field(world_clock, "mode")},
            "finished_at": None,
            "predecessor_run_id": None,
            "recorded_from": recorded_from,
            "recorded_to": None,
            "recording_sets": {
                "model": dict(recording_set),
                "source": dict(recording_set),
            },
            "run_id": str(run_id),
            "schema_version": "1.0.0",
            "semantic_projection": None,
            "source_snapshot": {
                "digest": snapshot_digest,
                "digest_algorithm": "sha256",
                "snapshot_id": snapshot_digest,
            },
            "started_at": None,
            "state": {"state": "planned"},
            "telemetry": {
                "measured_cost_usd": 0,
                "measured_latency_ms": 0,
                "provider_request_ids": [],
                "trace_id": submission_key[:32],
            },
        },
    )


def _canonical_model_bytes(value: _GeneratedModel) -> bytes:
    return _canonical_bytes(_model_payload(value))


def _canonical_bytes(value: object) -> bytes:
    return rfc8785.dumps(cast(_JsonValue, value))


def _read_envelope(mailbox: ArtifactMailbox, reference: ArtifactReference) -> _GeneratedModel:
    payload = _read_immutable_payload(mailbox, reference.content_digest)
    validator = getattr(_RUN_ENVELOPE_TYPE, "model_validate_json", None)
    if not callable(validator):
        raise RuntimeError("generated RunEnvelope validator unavailable")
    return cast(_GeneratedModel, cast(Callable[[bytes], object], validator)(payload))


def _read_immutable_payload(mailbox: ArtifactMailbox, content_digest: str) -> bytes:
    descriptor, opened_identity = mailbox._open_content(content_digest)
    try:
        with os.fdopen(descriptor, "rb") as content:
            descriptor = -1
            payload = content.read(opened_identity.size + 1)
            final_identity = type(opened_identity).from_stat(os.fstat(content.fileno()))
    except OSError as error:
        raise MailboxError("artifact-content-storage") from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)

    if final_identity != opened_identity or len(payload) != opened_identity.size:
        raise MailboxError("artifact-content-changed")
    expected_digest = content_digest.removeprefix("sha256:")
    if hashlib.sha256(payload).hexdigest() != expected_digest:
        raise MailboxError("artifact-content-digest-mismatch")
    return payload


def _validate_model(model_type: type[object], value: object) -> _GeneratedModel:
    validator = getattr(model_type, "model_validate", None)
    if not callable(validator):
        raise RuntimeError(f"generated {model_type.__name__} validator unavailable")
    return cast(_GeneratedModel, cast(Callable[[object], object], validator)(value))


def _model_payload(value: _GeneratedModel) -> dict[str, _JsonValue]:
    return cast(
        dict[str, _JsonValue],
        value.model_dump(mode="json", by_alias=True),
    )


def _object_field(value: dict[str, _JsonValue], field: str) -> dict[str, _JsonValue]:
    return _json_object(value.get(field), field=field)


def _json_object(value: _JsonValue, *, field: str) -> dict[str, _JsonValue]:
    if not isinstance(value, dict):
        raise ValueError(f"generated contract field is not an object: {field}")
    return value


def _list_field(value: dict[str, _JsonValue], field: str) -> list[_JsonValue]:
    candidate = value.get(field)
    if not isinstance(candidate, list):
        raise ValueError(f"generated contract field is not an array: {field}")
    return candidate


def _string_field(value: dict[str, _JsonValue], field: str) -> str:
    return _json_string(value.get(field), field=field)


def _json_string(value: _JsonValue, *, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"generated contract field is not a string: {field}")
    return value


def _int_field(value: dict[str, _JsonValue], field: str) -> int:
    candidate = value.get(field)
    if isinstance(candidate, bool) or not isinstance(candidate, int):
        raise ValueError(f"generated contract field is not an integer: {field}")
    return candidate


def _bool_field(value: dict[str, _JsonValue], field: str) -> bool:
    candidate = value.get(field)
    if not isinstance(candidate, bool):
        raise ValueError(f"generated contract field is not a boolean: {field}")
    return candidate


def _uuid_field(value: _GeneratedModel, field: str) -> UUID:
    return UUID(_string_field(_model_payload(value), field))


def _request_as_of(value: dict[str, _JsonValue]) -> datetime:
    encoded = _string_field(value, "as_of")
    try:
        parsed = datetime.fromisoformat(encoded.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("generated QueryProfile as_of is invalid") from error
    if parsed.tzinfo is None:
        raise ValueError("generated QueryProfile as_of must be timezone-aware")
    return parsed
