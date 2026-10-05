"""T049/T053: the remaining EVAL-010 deterministic process gates.

`test_m3_process_traces.py` (T140) already covers unsourced knowledge, evidence-path, source-port
and role-scope violations. This file covers the four gates EVAL-010's own table lists that were
never implemented: duplicate fetch, silent budget exhaustion, a research-role database handle
(INV-062), and a non-allowlisted committer egress (INV-061).
"""

from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module
from typing import Protocol, cast

import pytest

JsonObject = Mapping[str, object]

_RUN_ID = "11111111-1111-4111-8111-111111111111"
_FACT_ID = "22222222-2222-4222-8222-222222222222"
_EVIDENCE_ID = "33333333-3333-4333-8333-333333333333"
_AS_OF = "2026-09-16T00:00:00Z"
_URL = "https://api.gleif.org/api/v1/lei-records/HWUPKR0MPOU8FGXBT394"


class _TraceQuery(Protocol):
    @staticmethod
    def evaluate_process(
        *, traces: tuple[JsonObject, ...], accepted_facts: tuple[JsonObject, ...]
    ) -> object: ...


class _ObservabilityApi(Protocol):
    TraceQuery: type[_TraceQuery]


def _api() -> _ObservabilityApi:
    module = import_module("nodetrust_observability")
    return cast(_ObservabilityApi, module)


def _fetch(*, url: str = _URL, as_of: str = _AS_OF, sequence: int = 10) -> dict[str, object]:
    return {
        "run_id": _RUN_ID,
        "sequence": sequence,
        "role": "researcher",
        "operation": "source.fetch",
        "source_port": "Source",
        "evidence_id": _EVIDENCE_ID,
        "url": url,
        "as_of": as_of,
    }


def _fact(*, sequence: int = 20, evidence_ids: tuple[str, ...] = (_EVIDENCE_ID,)) -> dict[str, object]:
    return {
        "run_id": _RUN_ID,
        "sequence": sequence,
        "role": "committer",
        "operation": "fact.accepted",
        "fact_id": _FACT_ID,
        "evidence_ids": evidence_ids,
    }


def _budget(
    *, exhausted_dimensions: tuple[str, ...] = (), coverage_status: str = "incomplete"
) -> dict[str, object]:
    return {
        "run_id": _RUN_ID,
        "sequence": 30,
        "role": "planner",
        "operation": "run.budget",
        "exhausted_dimensions": exhausted_dimensions,
        "coverage_status": coverage_status,
    }


def _capability(*, role: str, has_database_handle: bool) -> dict[str, object]:
    return {
        "run_id": _RUN_ID,
        "sequence": 1,
        "role": role,
        "operation": "process.capability",
        "has_database_handle": has_database_handle,
    }


def _resolve(*, role: str = "committer", allowlisted: bool) -> dict[str, object]:
    return {
        "run_id": _RUN_ID,
        "sequence": 5,
        "role": role,
        "operation": "network.resolve",
        "allowlisted": allowlisted,
    }


def _result(*traces: JsonObject) -> Mapping[str, object]:
    result = _api().TraceQuery.evaluate_process(
        traces=tuple(traces),
        accepted_facts=(_fact(),),
    )
    assert isinstance(result, Mapping)
    return cast(Mapping[str, object], result)


def _violations(report: Mapping[str, object]) -> set[str]:
    raw = report["violations"]
    assert isinstance(raw, (tuple, list, set, frozenset))
    return set(cast(tuple[str, ...], raw))


def test_a_clean_run_with_no_repeats_no_exhaustion_and_no_egress_escape_passes() -> None:
    report = _result(
        _fetch(),
        _fact(),
        _budget(),
        _capability(role="researcher", has_database_handle=False),
        _resolve(allowlisted=True),
    )

    assert report["passed"] is True
    assert _violations(report) == set()


def test_the_same_url_fetched_twice_at_the_same_as_of_is_a_duplicate_fetch() -> None:
    report = _result(_fetch(sequence=10), _fetch(sequence=11), _fact())

    assert "duplicate_fetch" in _violations(report)


def test_the_same_url_fetched_at_a_different_as_of_is_not_a_duplicate() -> None:
    report = _result(
        _fetch(sequence=10, as_of=_AS_OF),
        _fetch(sequence=11, as_of="2026-09-17T00:00:00Z"),
        _fact(),
    )

    assert "duplicate_fetch" not in _violations(report)


def test_claiming_complete_coverage_over_an_exhausted_dimension_is_silent_truncation() -> None:
    report = _result(
        _fetch(),
        _fact(),
        _budget(exhausted_dimensions=("max_source_requests",), coverage_status="complete"),
    )

    assert "budget_exhaustion_not_recorded" in _violations(report)


def test_exhaustion_paired_with_incomplete_coverage_is_honestly_recorded() -> None:
    report = _result(
        _fetch(),
        _fact(),
        _budget(exhausted_dimensions=("max_source_requests",), coverage_status="incomplete"),
    )

    assert "budget_exhaustion_not_recorded" not in _violations(report)


@pytest.mark.parametrize("role", ["researcher", "extractor"])
def test_a_research_role_process_observing_a_database_handle_violates_inv_062(role: str) -> None:
    report = _result(_fetch(), _fact(), _capability(role=role, has_database_handle=True))

    assert "research_process_has_database_handle" in _violations(report)


def test_a_planner_process_may_hold_a_database_handle() -> None:
    report = _result(_fetch(), _fact(), _capability(role="planner", has_database_handle=True))

    assert "research_process_has_database_handle" not in _violations(report)


def test_the_committer_resolving_a_non_allowlisted_host_violates_inv_061() -> None:
    report = _result(_fetch(), _fact(), _resolve(role="committer", allowlisted=False))

    assert "committer_egress_violation" in _violations(report)


def test_a_non_committer_role_resolving_any_host_is_out_of_scope_for_this_gate() -> None:
    report = _result(_fetch(), _fact(), _resolve(role="researcher", allowlisted=False))

    assert "committer_egress_violation" not in _violations(report)
