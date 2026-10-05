from collections.abc import Mapping
from typing import Any

import pytest
from nodetrust_worker.production_ports import _AdjudicatingCommitPort

FACT = "11111111-1111-4111-8111-111111111111"


def port(state: Mapping[str, object] | None) -> tuple[_AdjudicatingCommitPort, list[object]]:
    calls: list[object] = []

    def adjudicate(**context: Any) -> Mapping[str, object]:
        calls.append(context.get("existing_fact"))
        if context.get("existing_fact") is not None:
            return {"decision_event": {"accepted_fact_refs": [FACT]}, "fact_projections": []}
        return {
            "decision_event": {"accepted_fact_refs": [FACT]},
            "fact_projections": [{"fact_id": FACT, "version_no": 1, "change_op": "create"}],
        }

    committer = _AdjudicatingCommitPort(
        judge=object(), commit_port=object(), fact_state=lambda fact_id: state  # type: ignore[arg-type]
    )
    committer._adjudicate_model_claim = adjudicate  # type: ignore[method-assign]
    return committer, calls


def reconcile(committer: _AdjudicatingCommitPort) -> Mapping[str, object]:
    first = committer._adjudicate_model_claim(
        verified_claimset=object(), payload={}, claim={}, evidence=[]
    )
    return committer._against_known_facts(
        first, verified_claimset=object(), payload={}, claim={}, evidence=[], traced_judge=None
    )


def test_a_new_fact_is_created_as_its_first_version() -> None:
    committer, calls = port(None)
    assert reconcile(committer)["fact_projections"] == [
        {"fact_id": FACT, "version_no": 1, "change_op": "create"}
    ]
    assert calls == [None]


def test_an_undone_fact_is_believed_again_as_its_next_version() -> None:
    committer, calls = port({"max_version": 2, "current": None})
    assert reconcile(committer)["fact_projections"] == [
        {"fact_id": FACT, "version_no": 3, "change_op": "create"}
    ]
    assert calls == [None]


def test_a_known_current_fact_is_reverified_not_inserted_twice() -> None:
    current = {"fact_id": FACT, "version_no": 1, "status": "accepted"}
    committer, calls = port({"max_version": 1, "current": current})
    result = reconcile(committer)
    assert result["fact_projections"] == []
    assert calls == [None, current]


def test_a_fact_state_without_a_version_is_refused() -> None:
    committer, _ = port({"max_version": None, "current": None})
    with pytest.raises(RuntimeError, match="no version number"):
        reconcile(committer)
