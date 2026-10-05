"""T138: public contract for deterministic, independence-aware evidence policy."""

from __future__ import annotations

from typing import Any

import nodetrust_adjudication as adjudication
import pytest
from hypothesis import given
from hypothesis import strategies as st


def _public_policy_api() -> tuple[type[Any], type[Any], Any, type[BaseException]]:
    """Resolve only the supported public boundary, with an assertion-based red proof."""

    required = (
        "EvidenceItem",
        "EvidenceAssessment",
        "EvidencePolicy",
        "evaluate_evidence",
        "AdjudicationError",
    )
    missing = tuple(name for name in required if not hasattr(adjudication, name))
    assert not missing, (
        "M3 evidence-policy public boundary is incomplete; missing exports: "
        f"{', '.join(missing)}"
    )

    return (
        getattr(adjudication, "EvidenceItem"),
        getattr(adjudication, "EvidenceAssessment"),
        getattr(adjudication, "evaluate_evidence"),
        getattr(adjudication, "AdjudicationError"),
    )


def _policy(*, authority_rank_max_by_predicate: dict[str, int]) -> Any:
    _item, _assessment, _evaluate, _error = _public_policy_api()
    policy_type: Any = getattr(adjudication, "EvidencePolicy")
    return policy_type(
        policy_version="m3-evidence-policy-test",
        minimum_creation_independence_groups=2,
        authoritative_source_rank_max=9,
        authority_rank_max_by_predicate=authority_rank_max_by_predicate,
        max_follow_up_tasks=1,
        allowed_follow_up_sources=("registry",),
        follow_up_budget={
            "max_tokens_in": 4096,
            "max_tokens_out": 1024,
            "max_cost_usd": 0.25,
            "max_tool_calls": 1,
            "max_wall_seconds": 30,
        },
    )


def _item(
    *,
    source_id: str,
    predicate: str = "OWNS",
    independence_group: str,
    authority_rank: int = 1,
    extractor_provider: str = "extractor-provider",
    judge_provider: str = "judge-provider",
    verdict: str = "entailed",
) -> Any:
    item_type, _assessment, _evaluate, _error = _public_policy_api()
    return item_type(
        source_id=source_id,
        predicate=predicate,
        independence_group=independence_group,
        authority_rank=authority_rank,
        extractor_provider=extractor_provider,
        judge_provider=judge_provider,
        verdict=verdict,
    )


def _evaluate(policy: Any, items: tuple[Any, ...]) -> Any:
    _item_type, _assessment, evaluate, _error = _public_policy_api()
    return evaluate(policy, items)


@given(st.integers(min_value=1, max_value=25))
def test_duplicate_citations_never_increase_independent_corroboration(
    duplicate_count: int,
) -> None:
    """INV-031: citation volume from one origin cannot satisfy a two-origin bar."""

    policy = _policy(authority_rank_max_by_predicate={"OWNS": 1})
    duplicates = tuple(
        _item(source_id=f"reprint-{index}", independence_group="shared-press-release")
        for index in range(duplicate_count)
    )

    assessment = _evaluate(policy, duplicates)

    assert assessment.disposition == "abstain"
    assert assessment.independent_group_count == 1
    assert assessment.authoritative is True
    assert assessment.reason == "insufficient_independent_groups"


def test_authority_is_evaluated_for_the_predicate_not_the_source_globally() -> None:
    """DOM-004: the same source rank can be unsuitable for OWNS but suitable for a role."""

    policy = _policy(
        authority_rank_max_by_predicate={"OWNS": 1, "HOLDS_ROLE_AT": 2},
    )
    ownership = (
        _item(source_id="company-site", independence_group="company-a", authority_rank=2),
        _item(source_id="filing", independence_group="registry-a", authority_rank=1),
    )
    role = (
        _item(
            source_id="company-site",
            predicate="HOLDS_ROLE_AT",
            independence_group="company-a",
            authority_rank=2,
        ),
        _item(
            source_id="filing",
            predicate="HOLDS_ROLE_AT",
            independence_group="registry-a",
            authority_rank=1,
        ),
    )

    ownership_assessment = _evaluate(policy, ownership)
    role_assessment = _evaluate(policy, role)

    assert ownership_assessment.disposition == "abstain"
    assert ownership_assessment.authoritative is False
    assert ownership_assessment.reason == "insufficient_predicate_authority"
    assert role_assessment.disposition == "accept"
    assert role_assessment.authoritative is True


def test_same_provider_judge_and_extractor_is_a_hard_policy_failure() -> None:
    """INV-030: differing model IDs cannot substitute for provider independence."""

    policy = _policy(authority_rank_max_by_predicate={"OWNS": 1})
    unsafe = _item(
        source_id="registry",
        independence_group="registry-a",
        extractor_provider="provider-a",
        judge_provider="provider-a",
    )
    _item_type, _assessment, _evaluate_function, error_type = _public_policy_api()

    with pytest.raises(error_type, match="provider"):
        _evaluate(policy, (unsafe,))


def test_corroboration_is_order_independent_and_abstains_without_two_origins() -> None:
    """INV-031/032: ordering is immaterial and unentailed material never fills a gap."""

    policy = _policy(authority_rank_max_by_predicate={"OWNS": 1})
    registry = _item(source_id="registry", independence_group="registry-a")
    regulator = _item(source_id="regulator", independence_group="regulator-a")

    forward = _evaluate(policy, (registry, regulator))
    reverse = _evaluate(policy, (regulator, registry))
    insufficient = _evaluate(
        policy,
        (
            registry,
            _item(
                source_id="regulator",
                independence_group="regulator-a",
                verdict="not_entailed",
            ),
        ),
    )

    assert forward.disposition == reverse.disposition == "accept"
    assert forward.independent_group_count == reverse.independent_group_count == 2
    assert forward.authoritative is reverse.authoritative is True
    assert insufficient.disposition == "abstain"
    assert insufficient.independent_group_count == 1
    assert insufficient.reason == "insufficient_independent_groups"
