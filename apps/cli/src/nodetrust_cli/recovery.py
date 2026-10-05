"""Closed parsing and typed output for operator recovery commands."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Protocol, TypeAlias, cast
from uuid import UUID

RecoveryOperation: TypeAlias = Literal["checkpoint", "resume", "restore", "drill"]

RECOVERY_FAULTS: tuple[str, ...] = (
    "after_claimset_publication",
    "after_database_outbox_commit",
    "during_archive_creation",
    "during_second_medium_copy",
    "after_manifest_publication",
    "before_graph_projection_completion",
)

_OPERATIONS: tuple[RecoveryOperation, ...] = (
    "checkpoint",
    "resume",
    "restore",
    "drill",
)
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_ERROR_CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9_]{2,63}")
_MEASUREMENT_FIELDS = frozenset(
    {
        "archive_digest",
        "artifact_root_digest",
        "deletion_catalog_digest",
        "elapsed_ms",
        "fact_evidence_digests_verified",
        "finished_at",
        "graph_semantic_equality_verified",
        "graph_start_event_id",
        "graph_through_event_id",
        "manifest_digest",
        "outbox_high_water_mark",
        "quadrant",
        "started_at",
        "tier",
        "unavailable_reason",
    }
)
_DRILL_OUTCOMES: Mapping[str, tuple[str, bool, bool]] = {
    "after_claimset_publication": ("resume_replay", False, False),
    "after_database_outbox_commit": ("retry_checkpoint", False, False),
    "during_archive_creation": ("retry_checkpoint", False, False),
    "during_second_medium_copy": ("retry_checkpoint", False, False),
    "after_manifest_publication": ("reverify_checkpoint", True, False),
    "before_graph_projection_completion": (
        "rebuild_graph_from_event_zero",
        True,
        True,
    ),
}


class RecoveryRuntimeError(RuntimeError):
    """A credential-safe operational recovery failure."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        next_action: str,
        actionable_options: Sequence[str] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_action = next_action
        self.actionable_options = tuple(actionable_options)


class RecoveryUsageError(ValueError):
    """A recovery command rejected before capability construction."""

    def __init__(self, operation: RecoveryOperation | None) -> None:
        super().__init__("invalid recovery command")
        self.operation = operation


@dataclass(frozen=True)
class RecoveryCommand:
    """One fully validated member of the recovery command grammar."""

    operation: RecoveryOperation
    run_id: str | None = None
    config_hash: str | None = None
    fault: str | None = None


class RecoveryRuntime(Protocol):
    """The capability used after recovery grammar validation."""

    def checkpoint(self, *, run_id: str, config_hash: str) -> Mapping[str, object]: ...

    def resume(self, *, run_id: str) -> Mapping[str, object]: ...

    def restore(self, *, graph_start_event_id: int) -> Mapping[str, object]: ...

    def drill(
        self,
        *,
        run_id: str,
        config_hash: str,
        fault: str,
        graph_start_event_id: int | None = None,
    ) -> Mapping[str, object]: ...


def parse_recovery_command(tokens: Sequence[str]) -> RecoveryCommand:
    """Validate one exact recovery command without resolving any capability."""

    if not tokens or tokens[0] not in _OPERATIONS:
        raise RecoveryUsageError(None)
    operation = cast(RecoveryOperation, tokens[0])
    arguments = tokens[1:]

    if operation == "restore":
        if arguments:
            raise RecoveryUsageError(operation)
        return RecoveryCommand(operation=operation)

    required = {
        "checkpoint": ("--run-id", "--config-hash"),
        "resume": ("--run-id",),
        "drill": ("--run-id", "--config-hash", "--fault"),
    }[operation]
    options = _parse_exact_options(arguments, required=required, operation=operation)
    run_id = options["--run-id"]
    if not _is_canonical_uuid(run_id):
        raise RecoveryUsageError(operation)

    config_hash = options.get("--config-hash")
    if config_hash is not None and _SHA256_PATTERN.fullmatch(config_hash) is None:
        raise RecoveryUsageError(operation)

    fault = options.get("--fault")
    if fault is not None and fault not in RECOVERY_FAULTS:
        raise RecoveryUsageError(operation)

    return RecoveryCommand(
        operation=operation,
        run_id=run_id,
        config_hash=config_hash,
        fault=fault,
    )


def execute_recovery(
    command: RecoveryCommand,
    runtime: RecoveryRuntime,
) -> dict[str, object]:
    """Invoke exactly one selected recovery capability and close its result."""

    if command.operation == "checkpoint":
        result = runtime.checkpoint(
            run_id=_present(command.run_id),
            config_hash=_present(command.config_hash),
        )
    elif command.operation == "resume":
        result = runtime.resume(run_id=_present(command.run_id))
    elif command.operation == "restore":
        result = runtime.restore(graph_start_event_id=0)
    else:
        graph_start = 0 if command.fault == "before_graph_projection_completion" else None
        result = runtime.drill(
            run_id=_present(command.run_id),
            config_hash=_present(command.config_hash),
            fault=_present(command.fault),
            graph_start_event_id=graph_start,
        )
    return _validated_result(command.operation, result)


def recovery_success_payload(
    operation: RecoveryOperation,
    result: Mapping[str, object],
) -> dict[str, object]:
    """Return the closed successful recovery envelope."""

    return {
        "operation": operation,
        "result": dict(result),
        "schema_version": "1.0.0",
        "status": "succeeded",
        "type": "recovery_result",
    }


def recovery_usage_payload(operation: RecoveryOperation | None) -> dict[str, object]:
    """Return the one credential-free usage failure shape."""

    return _error_payload(
        operation,
        code="RECOVERY_USAGE_INVALID",
        message="invalid recovery command",
        next_action="use one documented recovery form",
        actionable_options=(),
    )


def recovery_operational_payload(
    operation: RecoveryOperation,
    error: Exception,
) -> dict[str, object]:
    """Normalize a boundary failure without rendering its untrusted text."""

    if isinstance(error, RecoveryRuntimeError):
        return _error_payload(
            operation,
            code=error.code,
            message=error.message,
            next_action=error.next_action,
            actionable_options=error.actionable_options,
        )

    raw_code = getattr(error, "code", None)
    code = (
        raw_code
        if isinstance(raw_code, str) and _ERROR_CODE_PATTERN.fullmatch(raw_code)
        else "RECOVERY_OPERATION_FAILED"
    )
    return _error_payload(
        operation,
        code=code,
        message=f"recovery {operation} failed at a configured capability",
        next_action="review the recovery error code and capability health, then retry",
        actionable_options=("verify the selected operation's recovery configuration",),
    )


def _parse_exact_options(
    tokens: Sequence[str],
    *,
    required: tuple[str, ...],
    operation: RecoveryOperation,
) -> dict[str, str]:
    if len(tokens) != len(required) * 2:
        raise RecoveryUsageError(operation)
    values: dict[str, str] = {}
    for index in range(0, len(tokens), 2):
        option = tokens[index]
        value = tokens[index + 1]
        if option not in required or option in values or not value.strip():
            raise RecoveryUsageError(operation)
        values[option] = value
    if set(values) != set(required):
        raise RecoveryUsageError(operation)
    return values


def _validated_result(
    operation: RecoveryOperation,
    result: Mapping[str, object],
) -> dict[str, object]:
    expected_fields = {
        "checkpoint": {"run_id", "checkpoint_id", "run_state", "measurement"},
        "resume": {
            "interrupted_run_id",
            "replay_run_id",
            "attempt_number",
            "state",
            "execution_mode",
        },
        "restore": {"run_id", "checkpoint_id", "run_state", "measurement"},
        "drill": {
            "run_id",
            "fault",
            "outcome",
            "recovery_action",
            "checkpoint_selectable_after_fault",
            "run_completed_after_fault",
            "retry_succeeded",
            "measurement",
        },
    }[operation]
    if set(result) != expected_fields:
        raise _invalid_result()
    closed = dict(result)

    if operation in {"checkpoint", "restore"}:
        _require_uuid(closed["run_id"])
        _require_uuid(closed["checkpoint_id"])
        if closed["run_state"] != "completed":
            raise _invalid_result()
        closed["measurement"] = _validated_measurement(
            closed["measurement"],
            normal=True,
            fault=None,
        )
    elif operation == "resume":
        _require_uuid(closed["interrupted_run_id"])
        _require_uuid(closed["replay_run_id"])
        if (
            not _is_nonnegative_int(closed["attempt_number"])
            or cast(int, closed["attempt_number"]) < 1
            or closed["state"] != "planned"
            or closed["execution_mode"] != "replay"
        ):
            raise _invalid_result()
    else:
        _require_uuid(closed["run_id"])
        fault = closed["fault"]
        if not isinstance(fault, str) or fault not in _DRILL_OUTCOMES:
            raise _invalid_result()
        action, selectable, completed = _DRILL_OUTCOMES[fault]
        if (
            closed["outcome"] != "passed"
            or closed["recovery_action"] != action
            or closed["checkpoint_selectable_after_fault"] is not selectable
            or closed["run_completed_after_fault"] is not completed
            or closed["retry_succeeded"] is not True
        ):
            raise _invalid_result()
        closed["measurement"] = _validated_measurement(
            closed["measurement"],
            normal=False,
            fault=fault,
        )
    return closed


def _validated_measurement(
    value: object,
    *,
    normal: bool,
    fault: str | None,
) -> dict[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise _invalid_result()
    measurement = cast(Mapping[str, object], value)
    if set(measurement) != _MEASUREMENT_FIELDS:
        raise _invalid_result()
    closed = dict(measurement)
    if (
        closed["tier"] != "T0"
        or closed["quadrant"] != "②"
        or not _is_nonnegative_int(closed["elapsed_ms"])
    ):
        raise _invalid_result()
    started_at = _utc_timestamp(closed["started_at"])
    finished_at = _utc_timestamp(closed["finished_at"])
    if finished_at < started_at:
        raise _invalid_result()

    digests = (
        "archive_digest",
        "artifact_root_digest",
        "deletion_catalog_digest",
        "manifest_digest",
    )
    if normal:
        if any(not _is_digest(closed[field]) for field in digests):
            raise _invalid_result()
        if (
            closed["fact_evidence_digests_verified"] is not True
            or closed["graph_semantic_equality_verified"] is not True
            or closed["graph_start_event_id"] != 0
            or not _is_nonnegative_int(closed["graph_through_event_id"])
            or not _is_nonnegative_int(closed["outbox_high_water_mark"])
            or closed["graph_through_event_id"] != closed["outbox_high_water_mark"]
            or closed["unavailable_reason"] is not None
        ):
            raise _invalid_result()
        return closed

    nullable_fields = (
        *digests,
        "fact_evidence_digests_verified",
        "graph_semantic_equality_verified",
        "graph_start_event_id",
        "graph_through_event_id",
        "outbox_high_water_mark",
    )
    unavailable = any(closed[field] is None for field in nullable_fields)
    if unavailable:
        if closed["unavailable_reason"] != fault:
            raise _invalid_result()
    elif closed["unavailable_reason"] is not None:
        raise _invalid_result()
    for field in digests:
        if closed[field] is not None and not _is_digest(closed[field]):
            raise _invalid_result()
    for field in ("graph_start_event_id", "graph_through_event_id", "outbox_high_water_mark"):
        if closed[field] is not None and not _is_nonnegative_int(closed[field]):
            raise _invalid_result()
    for field in ("fact_evidence_digests_verified", "graph_semantic_equality_verified"):
        if closed[field] is not True and closed[field] is not None:
            raise _invalid_result()
    if closed["graph_start_event_id"] != 0 and closed["graph_start_event_id"] is not None:
        raise _invalid_result()
    through = closed["graph_through_event_id"]
    high_water = closed["outbox_high_water_mark"]
    if through is not None and high_water is not None and through != high_water:
        raise _invalid_result()
    return closed


def _error_payload(
    operation: RecoveryOperation | None,
    *,
    code: str,
    message: str,
    next_action: str,
    actionable_options: Sequence[str],
) -> dict[str, object]:
    return {
        "error": {
            "actionable_options": list(actionable_options),
            "code": code,
            "message": message,
            "next_action": next_action,
        },
        "operation": operation,
        "schema_version": "1.0.0",
        "status": "failed",
        "type": "recovery_error",
    }


def _utc_timestamp(value: object) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise _invalid_result()
    try:
        parsed = datetime.fromisoformat(value.removesuffix("Z") + "+00:00")
    except ValueError as error:
        raise _invalid_result() from error
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise _invalid_result()
    return parsed


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and _SHA256_PATTERN.fullmatch(value) is not None


def _is_nonnegative_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_canonical_uuid(value: str) -> bool:
    try:
        return str(UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def _require_uuid(value: object) -> None:
    if not isinstance(value, str) or not _is_canonical_uuid(value):
        raise _invalid_result()


def _present(value: str | None) -> str:
    if value is None:
        raise _invalid_result()
    return value


def _invalid_result() -> RecoveryRuntimeError:
    return RecoveryRuntimeError(
        "RECOVERY_RESULT_INVALID",
        "recovery capability returned an invalid result",
        next_action="inspect the configured recovery capability and retry",
        actionable_options=("verify the recovery boundary version and configuration",),
    )


__all__ = [
    "RECOVERY_FAULTS",
    "RecoveryCommand",
    "RecoveryOperation",
    "RecoveryRuntime",
    "RecoveryRuntimeError",
    "RecoveryUsageError",
    "execute_recovery",
    "parse_recovery_command",
    "recovery_operational_payload",
    "recovery_success_payload",
    "recovery_usage_payload",
]
