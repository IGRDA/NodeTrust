"""One-shot, network-incapable process adapter for deterministic replay."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast
from uuid import UUID

from . import ReplayResult, invoke_file_replay

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]

_MAX_STDIN_BYTES = 1024 * 1024
_MAX_REPLAY_FILE_BYTES = 64 * 1024 * 1024
_MAX_EXECUTION_ORDER_ITEMS = 10_000
_MAX_PATH_BYTES = 4096
_FAILURE_MESSAGE = "replay invocation refused\n"
_INVOCATION_FIELDS = frozenset(
    {
        "run_input",
        "run_id",
        "replay_of",
        "execution_order",
    }
)
_ENVIRONMENT_FIELDS = frozenset(
    {
        "NODETRUST_REPLAY_CONFIG_ROOT",
        "NODETRUST_REPLAY_CONFIG_PATH",
        "NODETRUST_REPLAY_SCENARIO_ROOT",
        "NODETRUST_REPLAY_SCENARIO_PATH",
        "NODETRUST_REPLAY_RECORDINGS_ROOT",
        "NODETRUST_REPLAY_MAX_FILE_BYTES",
    }
)


class _BoundaryError(ValueError):
    """Internal marker whose details never cross the process boundary."""


def _duplicate_free_object(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    value: dict[str, JsonValue] = {}
    for key, item in pairs:
        if key in value:
            raise _BoundaryError
        value[key] = item
    return value


def _reject_non_json_number(_: str) -> JsonValue:
    raise _BoundaryError


def _read_invocation() -> Mapping[str, JsonValue]:
    raw = sys.stdin.buffer.read(_MAX_STDIN_BYTES + 1)
    if not raw or len(raw) > _MAX_STDIN_BYTES:
        raise _BoundaryError
    try:
        decoded = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_duplicate_free_object,
            parse_constant=_reject_non_json_number,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise _BoundaryError from error
    if not isinstance(decoded, dict) or set(decoded) != _INVOCATION_FIELDS:
        raise _BoundaryError
    return cast(Mapping[str, JsonValue], decoded)


def _parse_invocation(
    value: Mapping[str, JsonValue],
) -> tuple[Mapping[str, object], UUID, UUID, tuple[str, ...]]:
    raw_input = value["run_input"]
    if not isinstance(raw_input, dict):
        raise _BoundaryError

    raw_run_id = value["run_id"]
    raw_replay_of = value["replay_of"]
    if not isinstance(raw_run_id, str) or not isinstance(raw_replay_of, str):
        raise _BoundaryError
    try:
        run_id = UUID(raw_run_id)
        replay_of = UUID(raw_replay_of)
    except (ValueError, AttributeError) as error:
        raise _BoundaryError from error
    if run_id == replay_of:
        raise _BoundaryError

    raw_order = value["execution_order"]
    if not isinstance(raw_order, list):
        raise _BoundaryError
    if not 1 <= len(raw_order) <= _MAX_EXECUTION_ORDER_ITEMS:
        raise _BoundaryError
    if any(not isinstance(item, str) or not item.strip() for item in raw_order):
        raise _BoundaryError
    order = cast(Sequence[str], raw_order)
    if len(order) != len(set(order)):
        raise _BoundaryError
    return cast(Mapping[str, object], raw_input), run_id, replay_of, tuple(order)


def _environment() -> tuple[Path, str, Path, str, Path, int]:
    supplied = {key for key in os.environ if key.startswith("NODETRUST_REPLAY_")}
    if supplied != _ENVIRONMENT_FIELDS:
        raise _BoundaryError

    values = {key: os.environ[key] for key in _ENVIRONMENT_FIELDS}
    path_keys = _ENVIRONMENT_FIELDS - {"NODETRUST_REPLAY_MAX_FILE_BYTES"}
    for key in path_keys:
        value = values[key]
        if not value.strip() or "\x00" in value or len(value.encode("utf-8")) > _MAX_PATH_BYTES:
            raise _BoundaryError

    raw_limit = values["NODETRUST_REPLAY_MAX_FILE_BYTES"]
    if not raw_limit.isascii() or not raw_limit.isdecimal():
        raise _BoundaryError
    max_file_bytes = int(raw_limit)
    if not 1 <= max_file_bytes <= _MAX_REPLAY_FILE_BYTES:
        raise _BoundaryError

    return (
        Path(values["NODETRUST_REPLAY_CONFIG_ROOT"]),
        values["NODETRUST_REPLAY_CONFIG_PATH"],
        Path(values["NODETRUST_REPLAY_SCENARIO_ROOT"]),
        values["NODETRUST_REPLAY_SCENARIO_PATH"],
        Path(values["NODETRUST_REPLAY_RECORDINGS_ROOT"]),
        max_file_bytes,
    )


def _projection(result: ReplayResult) -> dict[str, object]:
    envelope = result.envelope
    return {
        "envelope": {
            "run_id": str(envelope.run_id),
            "mode": envelope.mode,
            "replay_of": str(envelope.replay_of),
            "status": envelope.status,
            "semantic_digest": envelope.semantic_digest,
        },
        "semantic_artifact": dict(result.semantic_artifact),
        "semantic_digest": result.semantic_digest,
        "request_hashes": list(result.request_hashes),
    }


def main() -> int:
    """Consume one closed invocation, emit one existing replay-result projection."""

    try:
        if len(sys.argv) != 1:
            raise _BoundaryError
        invocation = _read_invocation()
        run_input, run_id, replay_of, execution_order = _parse_invocation(invocation)
        (
            config_root,
            config_path,
            scenario_root,
            scenario_path,
            recordings_root,
            max_file_bytes,
        ) = _environment()
        result = invoke_file_replay(
            run_input,
            config_root=config_root,
            config_path=config_path,
            scenario_root=scenario_root,
            scenario_path=scenario_path,
            recordings_root=recordings_root,
            run_id=run_id,
            replay_of=replay_of,
            execution_order=execution_order,
            max_file_bytes=max_file_bytes,
        )
        output = json.dumps(
            _projection(result),
            ensure_ascii=False,
            separators=(",", ":"),
        )
    except Exception:
        sys.stderr.write(_FAILURE_MESSAGE)
        return 2

    sys.stdout.write(output)
    sys.stdout.write("\n")
    return 0
