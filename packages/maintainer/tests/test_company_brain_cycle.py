"""T059: bounded daily composition over maintainer/trace/eval public ports."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

import nodetrust_contracts
import pytest
from nodetrust_maintainer.company_brain import run_daily_cycle

_AS_OF = datetime(2026, 9, 17, 9, 0, 0, tzinfo=UTC)


def _run(run_id: str) -> dict[str, object]:
    return {"run_id": run_id}


def _diagnosis(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "diagnostic_model": {"provider": "anthropic", "model": "claude-haiku-4-5", "version": "1"},
        "evidence_references": ["trace:aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"],
        "owner_package": "packages/sources",
        "change_key": "FR-201",
        "acceptance_scenario": "A retained filing with an unusual header is parsed.",
        "expected_benefit": "Recovers candidates the current header match silently drops.",
    }
    fields.update(overrides)
    return fields


@dataclass
class _DueRuns:
    runs: Sequence[Mapping[str, object]]
    calls: list[tuple[datetime, int]] = field(default_factory=list)

    def due_runs(self, *, as_of: datetime, limit: int) -> Sequence[Mapping[str, object]]:
        self.calls.append((as_of, limit))
        return self.runs[:limit]


@dataclass
class _Diagnosis:
    by_run_id: Mapping[str, Mapping[str, object] | None]
    calls: list[str] = field(default_factory=list)

    def diagnose(self, *, run: Mapping[str, object]) -> Mapping[str, object] | None:
        run_id = run["run_id"]
        assert isinstance(run_id, str)
        self.calls.append(run_id)
        return self.by_run_id.get(run_id)


def test_a_diagnosed_run_yields_one_ctr_041_valid_inert_proposal() -> None:
    due = _DueRuns(runs=[_run("11111111-1111-4111-8111-111111111111")])
    diagnosis = _Diagnosis(by_run_id={"11111111-1111-4111-8111-111111111111": _diagnosis()})

    proposals = run_daily_cycle(
        due_run_port=due,
        diagnosis_port=diagnosis,
        as_of=_AS_OF,
        max_runs_per_cycle=5,
    )

    assert len(proposals) == 1
    nodetrust_contracts.ImprovementProposal.model_validate(proposals[0])
    assert proposals[0]["state"] == "proposed"


def test_a_run_with_no_actionable_diagnosis_is_skipped_without_aborting_the_cycle() -> None:
    due = _DueRuns(
        runs=[_run("11111111-1111-4111-8111-111111111111"), _run("22222222-2222-4222-8222-222222222222")]
    )
    diagnosis = _Diagnosis(
        by_run_id={
            "11111111-1111-4111-8111-111111111111": None,
            "22222222-2222-4222-8222-222222222222": _diagnosis(),
        }
    )

    proposals = run_daily_cycle(
        due_run_port=due, diagnosis_port=diagnosis, as_of=_AS_OF, max_runs_per_cycle=5
    )

    assert len(proposals) == 1
    assert diagnosis.calls == [
        "11111111-1111-4111-8111-111111111111",
        "22222222-2222-4222-8222-222222222222",
    ]


def test_a_diagnosis_naming_a_forbidden_target_is_skipped_not_raised() -> None:
    due = _DueRuns(runs=[_run("11111111-1111-4111-8111-111111111111")])
    diagnosis = _Diagnosis(
        by_run_id={
            "11111111-1111-4111-8111-111111111111": _diagnosis(owner_package="packages/evals")
        }
    )

    proposals = run_daily_cycle(
        due_run_port=due, diagnosis_port=diagnosis, as_of=_AS_OF, max_runs_per_cycle=5
    )

    assert proposals == ()


def test_the_cycle_never_diagnoses_more_runs_than_its_own_ceiling() -> None:
    due = _DueRuns(
        runs=[_run(f"1111111{n}-1111-4111-8111-111111111111") for n in range(5)]
    )
    diagnosis = _Diagnosis(by_run_id={})

    run_daily_cycle(due_run_port=due, diagnosis_port=diagnosis, as_of=_AS_OF, max_runs_per_cycle=2)

    assert due.calls == [(_AS_OF, 2)]
    assert len(diagnosis.calls) <= 2


def test_a_due_run_port_that_ignores_the_ceiling_is_a_composition_error() -> None:
    class _Unbounded:
        def due_runs(self, *, as_of: datetime, limit: int) -> Sequence[Mapping[str, object]]:
            del as_of, limit
            return [_run("a"), _run("b"), _run("c")]

    with pytest.raises(RuntimeError, match="ceiling"):
        run_daily_cycle(
            due_run_port=_Unbounded(),
            diagnosis_port=_Diagnosis(by_run_id={}),
            as_of=_AS_OF,
            max_runs_per_cycle=1,
        )


def test_max_runs_per_cycle_must_be_at_least_one() -> None:
    with pytest.raises(ValueError, match="max_runs_per_cycle"):
        run_daily_cycle(
            due_run_port=_DueRuns(runs=[]),
            diagnosis_port=_Diagnosis(by_run_id={}),
            as_of=_AS_OF,
            max_runs_per_cycle=0,
        )
