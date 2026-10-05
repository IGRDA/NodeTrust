"""Read-only role-scoped trace query surface."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from .assertions import evaluate_process
from .tracing import TraceRecord


class TraceQuery:
    """Expose only immutable records belonging to the authenticated caller role."""

    def __init__(self, *, records: Sequence[object], caller_role: str) -> None:
        if not isinstance(records, Sequence) or isinstance(records, (str, bytes, bytearray)):
            raise TypeError("records must be a sequence")
        if not isinstance(caller_role, str) or not caller_role.strip():
            raise ValueError("caller_role must be non-blank")
        validated: list[TraceRecord] = []
        for record in records:
            if not isinstance(record, TraceRecord):
                raise TypeError("records must contain TraceRecord values")
            validated.append(record)
        self._records = tuple(validated)
        self._caller_role = caller_role

    def for_role(
        self,
        role: str,
        entity_id: str | None = None,
        since: datetime | None = None,
        outcome: str | None = None,
    ) -> tuple[TraceRecord, ...]:
        if role != self._caller_role:
            raise PermissionError("cross-role trace access is not granted")
        selected = (
            record
            for record in self._records
            if record.linkage.role == role
            and (entity_id is None or record.linkage.entity_id == entity_id)
            and (since is None or record.started_at >= since)
            and (outcome is None or record.outcome == outcome)
        )
        return tuple(
            sorted(
                selected,
                key=lambda record: (record.started_at, record.trace_id, record.span_id),
            )
        )

    @staticmethod
    def evaluate_process(
        *,
        traces: tuple[Mapping[str, object], ...],
        accepted_facts: tuple[Mapping[str, object], ...],
    ) -> dict[str, object]:
        """Evaluate deterministic EVAL-010 evidence-path gates for one run."""
        return evaluate_process(traces=traces, accepted_facts=accepted_facts)
