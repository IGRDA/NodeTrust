"""T186: watch-target portfolios and bounded maintenance follow-ups."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import nodetrust_maintainer as maintainer


def _registry_type() -> type[Any]:
    registry = getattr(maintainer, "WatchTargetRegistry", None)
    assert registry is not None, "M6 watch-target registry must be exported publicly"
    assert isinstance(registry, type)
    return registry


def _watch_target(
    *,
    watch_target_id: str,
    kind: str,
    target_id: str,
    cadence_days: int,
    next_check_at: str,
    priority_rank: int,
) -> dict[str, object]:
    target: dict[str, object] = {"kind": kind}
    if kind == "portfolio":
        target["portfolio_id"] = target_id
    else:
        target["party_id"] = target_id
    return {
        "watch_target_id": watch_target_id,
        "target": target,
        "predicate_scope": ["OWNS"],
        "source_policy": {
            "policy_id": "official-sources-v1",
            "hash_algorithm": "sha256",
            "policy_hash": "a" * 64,
        },
        "cadence_days": cadence_days,
        "next_check_at": next_check_at,
        "priority": {"rank": priority_rank, "reason": "material risk"},
        "yield_score": 0,
        "consecutive_empty": 0,
        "consecutive_failures": 0,
        "verification": {"state": "never_checked", "reason": "not_yet_checked"},
        "status": {"state": "active"},
        "valid_from": None,
        "valid_from_unknown_reason": "not_yet_known",
        "valid_to": None,
        "recorded_from": "2026-09-01T00:00:00Z",
        "recorded_to": None,
    }


def _registry() -> Any:
    return _registry_type()()


def test_company_person_and_portfolio_targets_can_be_created_listed_and_updated() -> None:
    """OPS-001: all durable target kinds retain explicit cadence and scheduling state."""

    registry = _registry()
    company = _watch_target(
        watch_target_id="10000000-0000-4000-8000-000000000001",
        kind="company",
        target_id="20000000-0000-4000-8000-000000000001",
        cadence_days=30,
        next_check_at="2026-10-01T00:00:00Z",
        priority_rank=4,
    )
    person = _watch_target(
        watch_target_id="10000000-0000-4000-8000-000000000002",
        kind="person",
        target_id="20000000-0000-4000-8000-000000000002",
        cadence_days=7,
        next_check_at="2026-09-08T00:00:00Z",
        priority_rank=1,
    )
    portfolio = _watch_target(
        watch_target_id="10000000-0000-4000-8000-000000000003",
        kind="portfolio",
        target_id="30000000-0000-4000-8000-000000000001",
        cadence_days=1,
        next_check_at="2026-09-09T00:00:00Z",
        priority_rank=0,
    )

    assert registry.register(company)["watch_target_id"] == company["watch_target_id"]
    assert registry.register(person)["target"]["kind"] == "person"
    assert registry.register(portfolio)["target"]["kind"] == "portfolio"

    updated = registry.update(
        person["watch_target_id"],
        cadence_days=3,
        priority_rank=0,
    )

    listed = registry.list()
    assert tuple(target["watch_target_id"] for target in listed) == (
        company["watch_target_id"],
        person["watch_target_id"],
        portfolio["watch_target_id"],
    )
    assert updated["cadence_days"] == 3
    assert updated["priority"]["rank"] == 0
    assert updated["next_check_at"] == person["next_check_at"]


def test_portfolio_coverage_retains_covered_ambiguous_and_unresolved_rows() -> None:
    """Portfolio coverage reports what is known without deleting difficult or ambiguous rows."""

    registry = _registry()
    portfolio_id = "30000000-0000-4000-8000-000000000001"
    rows: Sequence[Mapping[str, object]] = (
        {"row_id": "row-covered", "subject_id": "entity-a", "coverage": "covered"},
        {"row_id": "row-ambiguous", "subject_id": "entity-b", "coverage": "ambiguous"},
        {"row_id": "row-unresolved", "subject_id": "entity-c", "coverage": "unresolved"},
    )

    registered = registry.register_portfolio(portfolio_id, rows)
    coverage = registry.portfolio_coverage(portfolio_id)

    assert registered["portfolio_id"] == portfolio_id
    assert tuple(registered["rows"]) == rows
    assert coverage == {
        "portfolio_id": portfolio_id,
        "total_rows": 3,
        "covered_row_ids": ("row-covered",),
        "unresolved_row_ids": ("row-ambiguous", "row-unresolved"),
    }


def test_due_follow_ups_obey_capacity_and_carry_only_bounded_research_context() -> None:
    """OPS-001 schedules due work, not unbounded research or factual decisions."""

    registry = _registry()
    due_company = _watch_target(
        watch_target_id="10000000-0000-4000-8000-000000000004",
        kind="company",
        target_id="20000000-0000-4000-8000-000000000004",
        cadence_days=30,
        next_check_at="2026-09-08T00:00:00Z",
        priority_rank=2,
    )
    due_person = _watch_target(
        watch_target_id="10000000-0000-4000-8000-000000000005",
        kind="person",
        target_id="20000000-0000-4000-8000-000000000005",
        cadence_days=7,
        next_check_at="2026-09-08T00:00:00Z",
        priority_rank=0,
    )
    future = _watch_target(
        watch_target_id="10000000-0000-4000-8000-000000000006",
        kind="company",
        target_id="20000000-0000-4000-8000-000000000006",
        cadence_days=30,
        next_check_at="2026-10-08T00:00:00Z",
        priority_rank=0,
    )
    for target in (due_company, due_person, future):
        registry.register(target)

    as_of = datetime(2026, 9, 9, tzinfo=UTC)
    limited = registry.plan_follow_ups(as_of=as_of, capacity=1)
    none = registry.plan_follow_ups(as_of=as_of, capacity=0)

    assert len(limited) == 1
    assert limited[0] == {
        "watch_target_id": due_person["watch_target_id"],
        "subject_id": "20000000-0000-4000-8000-000000000005",
        "predicate_scope": ("OWNS",),
        "scheduled_at": "2026-09-09T00:00:00Z",
    }
    assert none == ()
    assert not {"decision", "accepted", "fact_id", "approval"}.intersection(limited[0])
