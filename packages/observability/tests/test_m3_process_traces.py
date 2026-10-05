"""T140 red contract for deterministic EVAL-010 trace assertions."""

from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module
from typing import Protocol, cast

import pytest

JsonObject = Mapping[str, object]

_RUN_ID = "11111111-1111-4111-8111-111111111111"
_FACT_ID = "22222222-2222-4222-8222-222222222222"
_EVIDENCE_ID = "33333333-3333-4333-8333-333333333333"


class _TraceQuery(Protocol):
    @staticmethod
    def evaluate_process(
        *, traces: tuple[JsonObject, ...], accepted_facts: tuple[JsonObject, ...]
    ) -> object: ...


class _ObservabilityApi(Protocol):
    TraceQuery: type[_TraceQuery]


def _api() -> _ObservabilityApi:
    module = import_module("nodetrust_observability")
    assert hasattr(module, "TraceQuery"), "INV-081 requires the public TraceQuery surface"
    trace_query = getattr(module, "TraceQuery")
    assert hasattr(trace_query, "evaluate_process"), (
        "EVAL-010 requires TraceQuery.evaluate_process for deterministic process gates"
    )
    return cast(_ObservabilityApi, module)


def _fetch(*, source_port: str = "Source", role: str = "researcher") -> dict[str, object]:
    return {
        "run_id": _RUN_ID,
        "sequence": 10,
        "role": role,
        "operation": "source.fetch",
        "source_port": source_port,
        "evidence_id": _EVIDENCE_ID,
        "span": "Acme Holdings owns Beta Limited.",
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


def _result(*traces: JsonObject, facts: tuple[JsonObject, ...] | None = None) -> Mapping[str, object]:
    result = _api().TraceQuery.evaluate_process(
        traces=tuple(traces),
        accepted_facts=(_fact(),) if facts is None else facts,
    )
    assert isinstance(result, Mapping), "process evaluation must return a deterministic report"
    return cast(Mapping[str, object], result)


def _violations(report: Mapping[str, object]) -> set[str]:
    raw = report["violations"]
    assert isinstance(raw, (tuple, list, set, frozenset))
    assert all(isinstance(item, str) for item in raw)
    return set(cast(tuple[str, ...], raw))


def test_fetch_through_source_port_before_fact_with_matching_evidence_passes() -> None:
    report = _result(_fetch(), _fact())

    assert report["passed"] is True
    assert _violations(report) == set()


@pytest.mark.parametrize(
    ("traces", "expected_violation"),
    (
        ((_fact(sequence=10), _fetch()), "fetch_after_fact"),
        ((_fetch(source_port="direct_http"), _fact()), "source_port_bypass"),
        ((_fetch(), _fact(evidence_ids=("44444444-4444-4444-8444-444444444444",))), "missing_evidence_path"),
        ((_fetch(role="committer"), _fact()), "role_scope_violation"),
        ((_fact(),), "unsourced_knowledge"),
    ),
)
def test_process_gate_rejects_each_deterministically_detectable_trace_defect(
    traces: tuple[JsonObject, ...], expected_violation: str
) -> None:
    report = _result(*traces)

    assert report["passed"] is False
    assert expected_violation in _violations(report)
