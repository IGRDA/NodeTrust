"""Executable contract for EVAL-002 daily-change metrics and ratchets.

These tests deliberately exercise only the public ``nodetrust_evals`` surface.  Daily
increment metrics are set comparisons over accepted CREATE/RETIRE operations; MAINTAIN is
not an increment.  The evaluator must also make temporal leakage and unavailable ratios
explicit instead of silently manufacturing a score.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from fractions import Fraction
from importlib import import_module
from typing import Protocol, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

UTC = timezone.utc
DAY_1 = date(2026, 1, 10)
DAY_2 = date(2026, 1, 11)
DAY_3 = date(2026, 1, 12)
CONFIG_HASH_RUN_7 = "07" * 32
CONFIG_HASH_RUN_8 = "08" * 32
CONFIG_HASH_FUTURE = "fa" * 32
CONFIG_HASH_DAY_1 = "10" * 32


class _ChangeProposal(Protocol):
    """Opaque public proposal value consumed by the metric function."""


class _KnowableChange(Protocol):
    """Opaque public oracle value consumed by the metric function."""


class _MetricIdentity(Protocol):
    metric_name: str
    dataset_version: str
    tier: str
    quadrant: str


class _MetricThreshold(Protocol):
    identity: _MetricIdentity
    minimum: Fraction


class _DailyMetric(Protocol):
    day: date
    identity: _MetricIdentity
    config_hash: str
    proposed_count: int
    correct_count: int
    knowable_count: int
    precision: Fraction | None
    recall: Fraction | None
    precision_unavailable_reason: str | None
    recall_unavailable_reason: str | None
    increments_by_cause: tuple[tuple[str, int], ...]
    evidence_refs: tuple[str, ...]
    artifact_refs: tuple[str, ...]


class _WorldClock(Protocol):
    def now(self) -> datetime:
        """Return the evaluator's current belief-time boundary."""


class _ChangeProposalFactory(Protocol):
    def __call__(
        self,
        *,
        fact_id: str,
        operation: str,
        cause: str,
        accepted: bool,
        belief_at: datetime,
        evidence_published_at: datetime,
        evidence_ref: str,
        artifact_ref: str,
    ) -> _ChangeProposal: ...


class _KnowableChangeFactory(Protocol):
    def __call__(
        self,
        *,
        fact_id: str,
        operation: str,
        publicly_evidenced_at: datetime,
        already_held: bool,
        evidence_ref: str,
        artifact_ref: str,
    ) -> _KnowableChange: ...


class _MetricIdentityFactory(Protocol):
    def __call__(
        self,
        *,
        metric_name: str,
        dataset_version: str,
        tier: str,
        quadrant: str,
    ) -> _MetricIdentity: ...


class _MetricThresholdFactory(Protocol):
    def __call__(
        self,
        *,
        identity: _MetricIdentity,
        minimum: Fraction,
    ) -> _MetricThreshold: ...


class _ComputeDailyMetrics(Protocol):
    def __call__(
        self,
        *,
        proposals: Sequence[_ChangeProposal],
        knowable_changes: Sequence[_KnowableChange],
        days: Sequence[date],
        world_clock: _WorldClock,
        as_of: datetime,
        identity: _MetricIdentity,
        config_hash: str,
    ) -> tuple[_DailyMetric, ...]: ...


class _AdvanceRatchets(Protocol):
    def __call__(
        self,
        *,
        current: Sequence[_MetricThreshold],
        proposed: Sequence[_MetricThreshold],
    ) -> tuple[_MetricThreshold, ...]: ...


@dataclass(frozen=True)
class _Api:
    change_proposal: _ChangeProposalFactory
    knowable_change: _KnowableChangeFactory
    metric_identity: _MetricIdentityFactory
    metric_threshold: _MetricThresholdFactory
    compute_daily_change_metrics: _ComputeDailyMetrics
    advance_metric_ratchets: _AdvanceRatchets
    temporal_leakage_error: type[Exception]
    ratchet_violation: type[Exception]
    evaluation_contract_error: type[Exception]


@dataclass(frozen=True)
class _FrozenClock:
    current: datetime

    def now(self) -> datetime:
        return self.current


def _public_api() -> _Api:
    package = import_module("nodetrust_evals")
    names = (
        "ChangeProposal",
        "KnowableChange",
        "MetricIdentity",
        "MetricThreshold",
        "compute_daily_change_metrics",
        "advance_metric_ratchets",
        "TemporalLeakageError",
        "RatchetViolation",
        "EvaluationContractError",
    )
    missing = tuple(name for name in names if not hasattr(package, name))
    assert not missing, (
        "EVAL-002 requires a public change-metrics/ratchet surface; missing exports: "
        f"{', '.join(missing)}"
    )
    return _Api(
        change_proposal=cast(_ChangeProposalFactory, getattr(package, "ChangeProposal")),
        knowable_change=cast(_KnowableChangeFactory, getattr(package, "KnowableChange")),
        metric_identity=cast(_MetricIdentityFactory, getattr(package, "MetricIdentity")),
        metric_threshold=cast(_MetricThresholdFactory, getattr(package, "MetricThreshold")),
        compute_daily_change_metrics=cast(
            _ComputeDailyMetrics,
            getattr(package, "compute_daily_change_metrics"),
        ),
        advance_metric_ratchets=cast(
            _AdvanceRatchets,
            getattr(package, "advance_metric_ratchets"),
        ),
        temporal_leakage_error=cast(
            type[Exception],
            getattr(package, "TemporalLeakageError"),
        ),
        ratchet_violation=cast(type[Exception], getattr(package, "RatchetViolation")),
        evaluation_contract_error=cast(
            type[Exception],
            getattr(package, "EvaluationContractError"),
        ),
    )


def _at(day: date, hour: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


def _identity(
    api: _Api,
    metric_name: str = "daily_increment_precision_recall",
) -> _MetricIdentity:
    return api.metric_identity(
        metric_name=metric_name,
        dataset_version="synthetic-change-v3",
        tier="T1",
        quadrant="①",
    )


def _clock() -> _FrozenClock:
    return _FrozenClock(_at(DAY_2, 23))


def _proposal(
    api: _Api,
    *,
    fact_id: str,
    operation: str,
    cause: str,
    day: date,
    evidence_ref: str,
    artifact_ref: str,
    accepted: bool = True,
    evidence_day: date | None = None,
) -> _ChangeProposal:
    published_day = evidence_day if evidence_day is not None else day
    return api.change_proposal(
        fact_id=fact_id,
        operation=operation,
        cause=cause,
        accepted=accepted,
        belief_at=_at(day, 16),
        evidence_published_at=_at(published_day, 8),
        evidence_ref=evidence_ref,
        artifact_ref=artifact_ref,
    )


def _knowable(
    api: _Api,
    *,
    fact_id: str,
    operation: str,
    day: date,
    evidence_ref: str,
    artifact_ref: str,
    already_held: bool = False,
) -> _KnowableChange:
    return api.knowable_change(
        fact_id=fact_id,
        operation=operation,
        publicly_evidenced_at=_at(day, 8),
        already_held=already_held,
        evidence_ref=evidence_ref,
        artifact_ref=artifact_ref,
    )


def _two_day_inputs(
    api: _Api,
) -> tuple[list[_ChangeProposal], list[_KnowableChange]]:
    correct_create = _proposal(
        api,
        fact_id="fact-a",
        operation="create",
        cause="new_evidence",
        day=DAY_1,
        evidence_ref="evidence/proposal-a.json#L1",
        artifact_ref="runs/run-7/day-1/claim-a.json",
    )
    proposals = [
        correct_create,
        # The duplicate cannot inflate a set-valued metric.
        correct_create,
        _proposal(
            api,
            fact_id="fact-x",
            operation="create",
            cause="new_evidence",
            day=DAY_1,
            evidence_ref="evidence/proposal-x.json#L4",
            artifact_ref="runs/run-7/day-1/claim-x.json",
        ),
        _proposal(
            api,
            fact_id="fact-r",
            operation="maintain",
            cause="re_evaluation",
            day=DAY_1,
            evidence_ref="evidence/maintain-r.json#L2",
            artifact_ref="runs/run-7/day-1/maintain-r.json",
        ),
        _proposal(
            api,
            fact_id="fact-rejected",
            operation="retire",
            cause="new_evidence",
            day=DAY_1,
            evidence_ref="evidence/rejected.json#L8",
            artifact_ref="runs/run-7/day-1/rejected.json",
            accepted=False,
        ),
        _proposal(
            api,
            fact_id="fact-r",
            operation="retire",
            cause="re_evaluation",
            day=DAY_2,
            evidence_ref="evidence/retire-r.json#L7",
            artifact_ref="runs/run-7/day-2/retire-r.json",
            evidence_day=DAY_1,
        ),
        # This is an accepted increment, but its operation disagrees with the oracle.
        _proposal(
            api,
            fact_id="fact-d",
            operation="create",
            cause="re_evaluation",
            day=DAY_2,
            evidence_ref="evidence/wrong-d.json#L3",
            artifact_ref="runs/run-7/day-2/wrong-d.json",
        ),
    ]
    knowable = [
        _knowable(
            api,
            fact_id="fact-a",
            operation="create",
            day=DAY_1,
            evidence_ref="oracle/a.json#L1",
            artifact_ref="oracle/day-1.json",
        ),
        _knowable(
            api,
            fact_id="fact-r",
            operation="retire",
            day=DAY_1,
            evidence_ref="oracle/r.json#L2",
            artifact_ref="oracle/day-1.json",
        ),
        _knowable(
            api,
            fact_id="fact-held",
            operation="create",
            day=DAY_1,
            evidence_ref="oracle/held.json#L5",
            artifact_ref="oracle/pre-run.json",
            already_held=True,
        ),
        _knowable(
            api,
            fact_id="fact-d",
            operation="retire",
            day=DAY_2,
            evidence_ref="oracle/d.json#L9",
            artifact_ref="oracle/day-2.json",
        ),
    ]
    return proposals, knowable


def _compute_two_days(
    api: _Api,
    proposals: Sequence[_ChangeProposal],
    knowable: Sequence[_KnowableChange],
) -> tuple[_DailyMetric, ...]:
    return api.compute_daily_change_metrics(
        proposals=proposals,
        knowable_changes=knowable,
        # Caller order is deliberately not chronological.
        days=(DAY_2, DAY_1),
        world_clock=_clock(),
        as_of=_at(DAY_2, 23),
        identity=_identity(api),
        config_hash=CONFIG_HASH_RUN_7,
    )


def _metric_projection(metric: _DailyMetric) -> tuple[object, ...]:
    return (
        metric.day,
        metric.identity.metric_name,
        metric.identity.dataset_version,
        metric.identity.tier,
        metric.identity.quadrant,
        metric.config_hash,
        metric.proposed_count,
        metric.correct_count,
        metric.knowable_count,
        metric.precision,
        metric.recall,
        metric.precision_unavailable_reason,
        metric.recall_unavailable_reason,
        metric.increments_by_cause,
        metric.evidence_refs,
        metric.artifact_refs,
    )


def test_daily_series_counts_accepted_create_and_retire_as_sets() -> None:
    api = _public_api()
    proposals, knowable = _two_day_inputs(api)

    result = _compute_two_days(api, proposals, knowable)

    assert tuple(metric.day for metric in result) == (DAY_1, DAY_2)
    assert (
        result[0].proposed_count,
        result[0].correct_count,
        result[0].knowable_count,
        result[0].precision,
        result[0].recall,
    ) == (2, 1, 2, Fraction(1, 2), Fraction(1, 2))
    # fact-a is held after its correct day-1 acceptance; fact-r remains in the backlog and
    # fact-d becomes newly knowable on day 2.
    assert (
        result[1].proposed_count,
        result[1].correct_count,
        result[1].knowable_count,
        result[1].precision,
        result[1].recall,
    ) == (2, 1, 2, Fraction(1, 2), Fraction(1, 2))


def test_change_cause_breakdown_does_not_conflate_operation_or_maintain() -> None:
    api = _public_api()
    proposals, knowable = _two_day_inputs(api)

    result = _compute_two_days(api, proposals, knowable)

    assert result[0].increments_by_cause == (("create:new_evidence", 2),)
    assert result[1].increments_by_cause == (
        ("create:re_evaluation", 1),
        ("retire:re_evaluation", 1),
    )
    assert all(
        "maintain" not in classification
        for metric in result
        for classification, _count in metric.increments_by_cause
    )


def test_each_daily_record_carries_immutable_evidence_and_metric_identity() -> None:
    api = _public_api()
    proposals, knowable = _two_day_inputs(api)

    day_1_metric = _compute_two_days(api, proposals, knowable)[0]

    assert day_1_metric.identity.dataset_version == "synthetic-change-v3"
    assert day_1_metric.identity.tier == "T1"
    assert day_1_metric.identity.quadrant == "①"
    assert day_1_metric.config_hash == CONFIG_HASH_RUN_7
    assert day_1_metric.evidence_refs == (
        "evidence/proposal-a.json#L1",
        "evidence/proposal-x.json#L4",
    )
    assert day_1_metric.artifact_refs == (
        "runs/run-7/day-1/claim-a.json",
        "runs/run-7/day-1/claim-x.json",
    )
    assert isinstance(day_1_metric.evidence_refs, tuple)
    assert isinstance(day_1_metric.artifact_refs, tuple)
    with pytest.raises((AttributeError, TypeError)):
        setattr(day_1_metric, "config_hash", "rewritten-after-the-run")


def test_daily_metrics_reject_a_config_hash_outside_the_run_contract() -> None:
    api = _public_api()

    with pytest.raises(api.evaluation_contract_error, match="config_hash"):
        api.compute_daily_change_metrics(
            proposals=(),
            knowable_changes=(),
            days=(DAY_1,),
            world_clock=_FrozenClock(_at(DAY_1, 23)),
            as_of=_at(DAY_1, 23),
            identity=_identity(api),
            config_hash="config-sha256-7",
        )


def test_zero_denominators_are_unavailable_not_zero_or_nan() -> None:
    api = _public_api()
    identity = _identity(api)
    wrong_proposal = _proposal(
        api,
        fact_id="not-in-oracle",
        operation="create",
        cause="new_evidence",
        day=DAY_3,
        evidence_ref="evidence/wrong.json#L1",
        artifact_ref="runs/run-8/day-3/wrong.json",
    )
    pending = _knowable(
        api,
        fact_id="pending",
        operation="create",
        day=DAY_2,
        evidence_ref="oracle/pending.json#L1",
        artifact_ref="oracle/day-2.json",
    )

    result = api.compute_daily_change_metrics(
        proposals=(wrong_proposal,),
        knowable_changes=(pending,),
        days=(DAY_1, DAY_2, DAY_3),
        world_clock=_FrozenClock(_at(DAY_3, 23)),
        as_of=_at(DAY_3, 23),
        identity=identity,
        config_hash=CONFIG_HASH_RUN_8,
    )

    assert (result[0].precision, result[0].precision_unavailable_reason) == (
        None,
        "no_accepted_increments",
    )
    assert (result[0].recall, result[0].recall_unavailable_reason) == (
        None,
        "no_knowable_increments",
    )
    assert (result[1].precision, result[1].precision_unavailable_reason) == (
        None,
        "no_accepted_increments",
    )
    assert (result[1].recall, result[1].recall_unavailable_reason) == (
        Fraction(0, 1),
        None,
    )
    assert (result[2].precision, result[2].precision_unavailable_reason) == (
        Fraction(0, 1),
        None,
    )
    assert (result[2].recall, result[2].recall_unavailable_reason) == (
        Fraction(0, 1),
        None,
    )


@pytest.mark.parametrize(
    ("belief_at", "evidence_published_at", "as_of", "clock_now"),
    (
        (
            _at(DAY_1, 12),
            _at(DAY_2, 8),
            _at(DAY_1, 23),
            _at(DAY_1, 23),
        ),
        (
            _at(DAY_2, 12),
            _at(DAY_1, 8),
            _at(DAY_1, 23),
            _at(DAY_1, 23),
        ),
        (
            _at(DAY_1, 12),
            _at(DAY_1, 8),
            _at(DAY_2, 23),
            _at(DAY_1, 23),
        ),
    ),
)
def test_world_clock_and_as_of_boundaries_detect_temporal_leakage(
    belief_at: datetime,
    evidence_published_at: datetime,
    as_of: datetime,
    clock_now: datetime,
) -> None:
    api = _public_api()
    proposal = api.change_proposal(
        fact_id="future-informed-fact",
        operation="create",
        cause="new_evidence",
        accepted=True,
        belief_at=belief_at,
        evidence_published_at=evidence_published_at,
        evidence_ref="evidence/future.json#L1",
        artifact_ref="runs/run-future/day-1.json",
    )

    with pytest.raises(api.temporal_leakage_error, match="future-informed-fact|as.of|clock"):
        api.compute_daily_change_metrics(
            proposals=(proposal,),
            knowable_changes=(),
            days=(DAY_1,),
            world_clock=_FrozenClock(clock_now),
            as_of=as_of,
            identity=_identity(api),
            config_hash=CONFIG_HASH_FUTURE,
        )


def test_future_oracle_changes_are_omitted_until_they_are_knowable() -> None:
    api = _public_api()
    future_change = _knowable(
        api,
        fact_id="tomorrows-fact",
        operation="create",
        day=DAY_2,
        evidence_ref="oracle/tomorrow.json#L1",
        artifact_ref="oracle/day-2.json",
    )

    result = api.compute_daily_change_metrics(
        proposals=(),
        knowable_changes=(future_change,),
        days=(DAY_1,),
        world_clock=_FrozenClock(_at(DAY_1, 23)),
        as_of=_at(DAY_1, 23),
        identity=_identity(api),
        config_hash=CONFIG_HASH_DAY_1,
    )

    assert result[0].knowable_count == 0
    assert result[0].recall is None
    assert result[0].recall_unavailable_reason == "no_knowable_increments"


@given(order=st.permutations((0, 1, 2, 3, 4, 5, 6)))
@settings(max_examples=24, deadline=None)
def test_daily_aggregation_is_deterministic_and_preserves_caller_sequences(
    order: tuple[int, ...],
) -> None:
    api = _public_api()
    proposals, knowable = _two_day_inputs(api)
    proposals_before = tuple(proposals)
    knowable_before = tuple(knowable)
    baseline = _compute_two_days(api, proposals, knowable)
    reordered = [proposals[index] for index in order]

    candidate = _compute_two_days(api, reordered, tuple(reversed(knowable)))

    assert tuple(map(_metric_projection, candidate)) == tuple(map(_metric_projection, baseline))
    assert tuple(proposals) == proposals_before
    assert tuple(knowable) == knowable_before


def _thresholds(
    api: _Api,
    precision_minimum: Fraction,
    recall_minimum: Fraction,
) -> tuple[_MetricThreshold, _MetricThreshold]:
    precision_identity = _identity(api, "daily_increment_precision")
    recall_identity = _identity(api, "daily_increment_recall")
    return (
        api.metric_threshold(
            identity=precision_identity,
            minimum=precision_minimum,
        ),
        api.metric_threshold(identity=recall_identity, minimum=recall_minimum),
    )


def test_ratchet_advancement_is_non_decreasing_and_deterministic() -> None:
    api = _public_api()
    current = _thresholds(api, Fraction(1, 2), Fraction(2, 5))
    proposed = _thresholds(api, Fraction(3, 5), Fraction(2, 5))
    current_before = tuple(current)
    proposed_before = tuple(proposed)

    advanced = api.advance_metric_ratchets(
        current=tuple(reversed(current)),
        proposed=tuple(reversed(proposed)),
    )

    assert tuple(item.identity.metric_name for item in advanced) == (
        "daily_increment_precision",
        "daily_increment_recall",
    )
    assert tuple(item.minimum for item in advanced) == (
        Fraction(3, 5),
        Fraction(2, 5),
    )
    assert current == current_before
    assert proposed == proposed_before


def _replace_one_threshold(
    thresholds: Sequence[_MetricThreshold],
    index: int,
    replacement: _MetricThreshold,
) -> tuple[_MetricThreshold, ...]:
    return tuple(replacement if offset == index else item for offset, item in enumerate(thresholds))


@pytest.mark.parametrize("violation", ("missing", "regressed", "mismatched", "duplicate"))
def test_ratchets_reject_missing_regressed_or_mismatched_metric_identity(
    violation: str,
) -> None:
    api = _public_api()
    current = _thresholds(api, Fraction(1, 2), Fraction(2, 5))
    proposed: tuple[_MetricThreshold, ...] = _thresholds(
        api,
        Fraction(3, 5),
        Fraction(1, 2),
    )
    if violation == "missing":
        proposed = proposed[:1]
    elif violation == "regressed":
        proposed = _replace_one_threshold(
            proposed,
            0,
            api.metric_threshold(
                identity=proposed[0].identity,
                minimum=Fraction(49, 100),
            ),
        )
    elif violation == "mismatched":
        mismatched_identity = api.metric_identity(
            metric_name="daily_increment_recall",
            dataset_version="different-synthetic-dataset",
            tier="T1",
            quadrant="①",
        )
        proposed = _replace_one_threshold(
            proposed,
            1,
            api.metric_threshold(
                identity=mismatched_identity,
                minimum=Fraction(1, 2),
            ),
        )
    else:
        proposed = (*proposed, proposed[0])

    with pytest.raises(api.ratchet_violation, match="identity|missing|regress|duplicate"):
        api.advance_metric_ratchets(current=current, proposed=proposed)


@given(
    old_numerator=st.integers(min_value=0, max_value=100),
    proposed_numerator=st.integers(min_value=0, max_value=100),
)
@settings(max_examples=48, deadline=None)
def test_ratchet_never_turns_a_lower_proposal_into_an_accepted_threshold(
    old_numerator: int,
    proposed_numerator: int,
) -> None:
    api = _public_api()
    identity = _identity(api, "daily_increment_precision")
    old = api.metric_threshold(
        identity=identity,
        minimum=Fraction(old_numerator, 100),
    )
    proposed = api.metric_threshold(
        identity=identity,
        minimum=Fraction(proposed_numerator, 100),
    )

    if proposed_numerator < old_numerator:
        with pytest.raises(api.ratchet_violation):
            api.advance_metric_ratchets(current=(old,), proposed=(proposed,))
    else:
        advanced = api.advance_metric_ratchets(current=(old,), proposed=(proposed,))
        assert advanced[0].minimum == Fraction(proposed_numerator, 100)
        assert advanced[0].minimum >= old.minimum
