"""Narrow file-backed composition for a network-incapable replay attempt."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone
from importlib import import_module
from pathlib import Path
from typing import cast
from uuid import UUID

from .recordings import load_exact_recordings, read_bounded_regular_file
from .replay import ReplayOnlyRunner, ReplayResult, RunEnvelope

_CONFIG_PROJECTION = (
    "schema_version",
    "canonicalization_version",
    "software",
    "world_clock",
    "source_policy",
    "model_assignments",
    "extraction_policy",
    "resolution_policy",
    "adjudication_policy",
    "budgets",
    "semaphores",
    "orchestration",
    "storage",
    "recording",
    "scope",
)


def invoke_file_replay(
    run_input: Mapping[str, object],
    *,
    config_root: Path,
    config_path: str,
    scenario_root: Path,
    scenario_path: str,
    recordings_root: Path,
    run_id: UUID,
    replay_of: UUID,
    execution_order: Sequence[str],
    max_file_bytes: int,
) -> ReplayResult:
    """Verify pinned local artifacts, then replay through exact byte lookup only."""

    config = _read_json(
        root=config_root,
        relative_path=config_path,
        max_file_bytes=max_file_bytes,
        field="RunConfig",
    )
    scenario = _read_json(
        root=scenario_root,
        relative_path=scenario_path,
        max_file_bytes=max_file_bytes,
        field="SimScenario",
    )
    _validate_config(config, run_input=run_input)
    scenario_clock, simulated_date = _validate_scenario(
        scenario,
        config=config,
        run_input=run_input,
    )

    request_hashes = _request_hashes(run_input)
    recording = _mapping(config["recording"], "RunConfig.recording")
    recording_set_digest = _hex_digest_field(
        recording.get("recording_set_digest"),
        "RunConfig.recording.recording_set_digest",
    )
    recordings = load_exact_recordings(
        root=recordings_root,
        expected_set_digest=recording_set_digest,
        expected_request_hashes=request_hashes,
        max_file_bytes=max_file_bytes,
    )

    normalized_input = deepcopy(dict(run_input))
    normalized_input["config"] = deepcopy(dict(config))
    normalized_input["config_hash"] = _digest(_canonical(config))
    normalized_input["world_clock"] = _runner_clock(scenario_clock, simulated_date)
    result = ReplayOnlyRunner(recordings=recordings).run_one_day(
        normalized_input,
        run_id=run_id,
        replay_of=replay_of,
        execution_order=execution_order,
    )
    return _restore_contract_identity(
        result,
        config_hash=cast(str, config["config_hash"]),
        world_clock=scenario_clock,
    )


def _read_json(
    *,
    root: Path,
    relative_path: str,
    max_file_bytes: int,
    field: str,
) -> Mapping[str, object]:
    raw = read_bounded_regular_file(
        root=root,
        relative_path=relative_path,
        max_file_bytes=max_file_bytes,
    )
    try:
        decoded = json.loads(raw, object_pairs_hook=_closed_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"{field} must be duplicate-free UTF-8 JSON") from error
    return _mapping(decoded, field)


def _validate_config(
    config: Mapping[str, object],
    *,
    run_input: Mapping[str, object],
) -> None:
    try:
        projection = {key: deepcopy(config[key]) for key in _CONFIG_PROJECTION}
        declared_hash = config["config_hash"]
    except KeyError as error:
        raise ValueError("RunConfig is missing a hash-projected field") from error
    if set(config) != {"config_hash", *_CONFIG_PROJECTION}:
        raise ValueError("RunConfig must be a closed object")
    if not isinstance(declared_hash, str) or declared_hash != _hex_digest(_canonical(projection)):
        raise ValueError("RunConfig.config_hash does not match its RFC 8785 projection")

    input_config = _mapping(run_input.get("config"), "run_input.config")
    if _canonical(input_config) != _canonical(config):
        raise ValueError("run_input.config does not match the pinned RunConfig")
    if run_input.get("config_hash") != declared_hash:
        raise ValueError("run_input.config_hash does not match the pinned RunConfig")

    recording = _mapping(config["recording"], "RunConfig.recording")
    required_policy = {
        "mode": "replay",
        "capture_responses": False,
        "network_policy": "deny",
        "on_miss": "incomplete",
    }
    if any(recording.get(key) != value for key, value in required_policy.items()):
        raise ValueError("file replay requires a closed offline-incomplete recording policy")


def _validate_scenario(
    scenario: Mapping[str, object],
    *,
    config: Mapping[str, object],
    run_input: Mapping[str, object],
) -> tuple[Mapping[str, object], date]:
    declared_digest = _hex_digest_field(
        scenario.get("scenario_digest"),
        "SimScenario.scenario_digest",
    )
    projection = {
        key: deepcopy(value) for key, value in scenario.items() if key != "scenario_digest"
    }
    if declared_digest != _hex_digest(_canonical(projection)):
        raise ValueError("SimScenario.scenario_digest does not match its RFC 8785 projection")

    scenario_clock = _mapping(scenario.get("world_clock"), "SimScenario.world_clock")
    config_clock = _mapping(config.get("world_clock"), "RunConfig.world_clock")
    input_clock = _mapping(run_input.get("world_clock"), "run_input.world_clock")
    if not (_canonical(scenario_clock) == _canonical(config_clock) == _canonical(input_clock)):
        raise ValueError("RunConfig, SimScenario, and run input WorldClock identities differ")
    if scenario_clock.get("mode") != "synthetic":
        raise ValueError("file replay requires a synthetic SimScenario WorldClock")

    scenario_id = _string(scenario.get("scenario_id"), "SimScenario.scenario_id")
    typed_input = _mapping(run_input.get("typed_input"), "run_input.typed_input")
    if typed_input.get("scenario_id") != scenario_id:
        raise ValueError("run_input.typed_input does not name the pinned SimScenario")
    if run_input.get("seed") != scenario_clock.get("seed"):
        raise ValueError("run_input.seed does not match the pinned SimScenario")

    provenance = _mapping(scenario_clock.get("provenance"), "SimScenario.world_clock.provenance")
    if provenance.get("kind") != "scenario" or provenance.get("reference") != scenario_id:
        raise ValueError("the SimScenario WorldClock provenance does not name the scenario")
    if provenance.get("version") != scenario.get("scenario_version"):
        raise ValueError("the SimScenario WorldClock provenance version differs")

    source_snapshot = _mapping(scenario.get("source_snapshot"), "SimScenario.source_snapshot")
    snapshot_digest = _hex_digest_field(
        source_snapshot.get("sha256"),
        "SimScenario.source_snapshot.sha256",
    )
    source_policy = _mapping(config.get("source_policy"), "RunConfig.source_policy")
    if source_policy.get("snapshot_digest") != snapshot_digest:
        raise ValueError("RunConfig and SimScenario source snapshots differ")
    if run_input.get("source_snapshot_digest") != f"sha256:{snapshot_digest}":
        raise ValueError("run_input source snapshot does not match the SimScenario")

    raw_date = _string(scenario.get("simulated_date"), "SimScenario.simulated_date")
    try:
        simulated_date = date.fromisoformat(raw_date)
    except ValueError as error:
        raise ValueError("SimScenario.simulated_date is not an ISO date") from error
    as_of = _timestamp(scenario_clock.get("as_of"), "SimScenario.world_clock.as_of")
    if as_of.date() != simulated_date:
        raise ValueError("SimScenario WorldClock lies outside its simulated date")
    return scenario_clock, simulated_date


def _request_hashes(run_input: Mapping[str, object]) -> tuple[str, ...]:
    raw_requests = run_input.get("requests")
    if not isinstance(raw_requests, Sequence) or isinstance(raw_requests, (str, bytes, bytearray)):
        raise ValueError("run_input.requests must be a bounded sequence")
    requests = cast(Sequence[object], raw_requests)
    if not 1 <= len(requests) <= 10_000:
        raise ValueError("run_input.requests must contain between 1 and 10000 entries")
    hashes = tuple(
        _digest(_canonical(_mapping(request, "run_input request"))) for request in requests
    )
    if len(hashes) != len(set(hashes)):
        raise ValueError("run_input requests must have distinct canonical identities")
    return hashes


def _runner_clock(world_clock: Mapping[str, object], simulated_date: date) -> dict[str, object]:
    start = datetime.combine(simulated_date, time.min, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    value = deepcopy(dict(world_clock))
    value["day_start"] = start.isoformat().replace("+00:00", "Z")
    value["day_end"] = end.isoformat().replace("+00:00", "Z")
    return value


def _restore_contract_identity(
    result: ReplayResult,
    *,
    config_hash: str,
    world_clock: Mapping[str, object],
) -> ReplayResult:
    artifact = deepcopy(dict(result.semantic_artifact))
    artifact["config_hash"] = config_hash
    artifact["world_clock"] = deepcopy(dict(world_clock))
    semantic_bytes = _canonical(artifact)
    semantic_digest = _digest(semantic_bytes)
    envelope = RunEnvelope(
        run_id=result.envelope.run_id,
        mode="replay",
        replay_of=result.envelope.replay_of,
        status=result.envelope.status,
        semantic_digest=semantic_digest,
    )
    return ReplayResult(
        envelope=envelope,
        semantic_artifact=deepcopy(artifact),
        semantic_bytes=semantic_bytes,
        semantic_digest=semantic_digest,
        request_hashes=result.request_hashes,
    )


def _canonical(value: object) -> bytes:
    public = import_module("nodetrust_orchestration")
    canonicalize = cast(Callable[[object], object], getattr(public, "canonicalize_rfc8785"))
    result = canonicalize(value)
    if not isinstance(result, bytes):
        raise ValueError("the RFC 8785 canonicalizer did not return bytes")
    return result


def _digest(value: bytes) -> str:
    return f"sha256:{hashlib.sha256(value).hexdigest()}"


def _hex_digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _hex_digest_field(value: object, field: str) -> str:
    if not isinstance(value, str) or len(value) != 64:
        raise ValueError(f"{field} must be a lowercase SHA-256 digest")
    if any(character not in "0123456789abcdef" for character in value):
        raise ValueError(f"{field} must be a lowercase SHA-256 digest")
    return value


def _timestamp(value: object, field: str) -> datetime:
    text = _string(value, field)
    if not text.endswith("Z"):
        raise ValueError(f"{field} must be an explicit UTC timestamp")
    try:
        return datetime.fromisoformat(f"{text[:-1]}+00:00")
    except ValueError as error:
        raise ValueError(f"{field} is not a valid timestamp") from error


def _string(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty string")
    return value


def _mapping(value: object, field: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{field} must be an object")
    return cast(Mapping[str, object], value)


def _closed_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


__all__ = ["invoke_file_replay"]
