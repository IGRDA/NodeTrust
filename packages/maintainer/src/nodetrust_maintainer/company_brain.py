"""Compose one bounded daily diagnose-and-propose cycle (PRO-003, T059-T064).

The brain observes and proposes; it cannot mutate the system or the evaluator. This module
composes exactly three things, each already independently owned elsewhere: which runs are due
for diagnosis (a port, not a query this module writes), what a trace/eval read finds wrong with
one of them (also a port — this module never touches Postgres or the sealed repo directly), and
`nodetrust_maintainer.create_proposal` for the single-owner, forbidden-target-refusing proposal
itself. A run yielding no actionable diagnosis, or one whose diagnosis names a forbidden target,
is silently skipped rather than aborting the cycle — one bad run must never block the rest of a
bounded daily pass.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Protocol, cast

from .proposals import ForbiddenProposalTarget, create_proposal


class DueRunPort(Protocol):
    """Read-only: which completed runs are due for diagnosis today."""

    def due_runs(self, *, as_of: datetime, limit: int) -> Sequence[Mapping[str, object]]: ...


class DiagnosisPort(Protocol):
    """Read-only: trace/eval evidence for one run, or nothing actionable found.

    A returned mapping must carry exactly `create_proposal`'s keyword arguments other than
    `run_id`/`created_at` (`diagnostic_model`, `evidence_references`, `owner_package`,
    `change_key`, `acceptance_scenario`, `expected_benefit`).
    """

    def diagnose(self, *, run: Mapping[str, object]) -> Mapping[str, object] | None: ...


def run_daily_cycle(
    *,
    due_run_port: DueRunPort,
    diagnosis_port: DiagnosisPort,
    as_of: datetime,
    max_runs_per_cycle: int,
) -> tuple[dict[str, object], ...]:
    """Diagnose at most `max_runs_per_cycle` due runs and return their inert proposals.

    Every skip is a deliberate, silent no-op: no actionable diagnosis and a forbidden target
    are both legitimate, expected outcomes of one run, not failures of the cycle.
    """

    if max_runs_per_cycle < 1:
        raise ValueError("max_runs_per_cycle must be at least 1")

    due = due_run_port.due_runs(as_of=as_of, limit=max_runs_per_cycle)
    if len(due) > max_runs_per_cycle:
        raise RuntimeError("due_run_port returned more runs than the requested ceiling")

    proposals: list[dict[str, object]] = []
    for run in due:
        run_id = run.get("run_id")
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("a due run must carry a run_id")
        diagnosis = diagnosis_port.diagnose(run=run)
        if diagnosis is None:
            continue
        try:
            proposal = create_proposal(
                run_id=run_id,
                created_at=as_of,
                diagnostic_model=cast(Mapping[str, str], diagnosis["diagnostic_model"]),
                evidence_references=cast(Sequence[str], diagnosis["evidence_references"]),
                owner_package=cast(str, diagnosis["owner_package"]),
                change_key=cast(str, diagnosis["change_key"]),
                acceptance_scenario=cast(str, diagnosis["acceptance_scenario"]),
                expected_benefit=cast(str, diagnosis["expected_benefit"]),
            )
        except ForbiddenProposalTarget:
            continue
        proposals.append(proposal)
    return tuple(proposals)


__all__ = ["DiagnosisPort", "DueRunPort", "run_daily_cycle"]
