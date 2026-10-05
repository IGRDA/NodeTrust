"""Contract tests for DOM-003 bitemporal DELTA selection.

The selector consumes already-supported temporal changes.  It does not adjudicate
evidence, infer world time, or turn maintenance into a graph increment.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from importlib import import_module
from typing import Protocol, cast
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

UTC = timezone.utc
WORLD_START = date(2026, 7, 1)
WORLD_END = date(2026, 7, 3)
BELIEF_START = datetime(2026, 7, 5, tzinfo=UTC)
BELIEF_END = datetime(2026, 7, 7, tzinfo=UTC)


class _Selection(Protocol):
    @property
    def changes(self) -> Sequence[object]: ...

    @property
    def unknown_world_time(self) -> Sequence[object]: ...

    @property
    def no_supported_change(self) -> bool: ...


@dataclass(frozen=True)
class _DeltaApi:
    candidate: Callable[..., object]
    operation: Callable[[str], object]
    selection_type: type[object]
    window: Callable[..., object]
    select: Callable[[Sequence[object], object], _Selection]


def _api() -> _DeltaApi:
    package = import_module("nodetrust_domain")
    required = (
        "DeltaCandidate",
        "DeltaOperation",
        "DeltaSelection",
        "DeltaWindow",
        "select_delta",
    )
    missing = tuple(name for name in required if not hasattr(package, name))
    assert not missing, "DOM-003's public pure delta surface is missing: " + ", ".join(missing)

    candidate = getattr(package, "DeltaCandidate")
    operation = getattr(package, "DeltaOperation")
    selection = getattr(package, "DeltaSelection")
    window = getattr(package, "DeltaWindow")
    select = getattr(package, "select_delta")
    assert all(callable(value) for value in (candidate, operation, selection, window, select))
    return _DeltaApi(
        candidate=cast("Callable[..., object]", candidate),
        operation=cast("Callable[[str], object]", operation),
        selection_type=cast("type[object]", selection),
        window=cast("Callable[..., object]", window),
        select=cast("Callable[[Sequence[object], object], _Selection]", select),
    )


def _window(
    api: _DeltaApi,
    *,
    world_start: date = WORLD_START,
    world_end: date = WORLD_END,
    belief_start: datetime = BELIEF_START,
    belief_end: datetime = BELIEF_END,
) -> object:
    return api.window(
        world_start=world_start,
        world_end=world_end,
        belief_start=belief_start,
        belief_end=belief_end,
    )


def _candidate(
    api: _DeltaApi,
    ordinal: int,
    operation: str,
    *,
    world_effective_at: date | None,
    recorded_at: datetime,
    date_unknown_reason: str | None = None,
) -> object:
    return api.candidate(
        fact_id=UUID(int=ordinal),
        operation=api.operation(operation),
        world_effective_at=world_effective_at,
        recorded_at=recorded_at,
        date_unknown_reason=date_unknown_reason,
    )


def _select(api: _DeltaApi, candidates: Sequence[object], window: object) -> _Selection:
    selection = api.select(candidates, window)
    assert isinstance(selection, api.selection_type)
    return selection


def _fact_ids(candidates: Sequence[object]) -> set[UUID]:
    return {cast(UUID, getattr(candidate, "fact_id")) for candidate in candidates}


def test_delta_includes_create_retire_and_supersede_but_never_maintain() -> None:
    api = _api()
    candidates = (
        _candidate(
            api,
            1,
            "create",
            world_effective_at=WORLD_START,
            recorded_at=BELIEF_START,
        ),
        _candidate(
            api,
            2,
            "retire",
            world_effective_at=WORLD_START + timedelta(days=1),
            recorded_at=BELIEF_START + timedelta(days=1),
        ),
        _candidate(
            api,
            3,
            "supersede",
            world_effective_at=WORLD_START,
            recorded_at=BELIEF_START + timedelta(hours=1),
        ),
        _candidate(
            api,
            4,
            "maintain",
            world_effective_at=WORLD_START,
            recorded_at=BELIEF_START + timedelta(hours=2),
        ),
    )

    selection = _select(api, candidates, _window(api))

    assert _fact_ids(selection.changes) == {UUID(int=1), UUID(int=2), UUID(int=3)}
    assert tuple(selection.unknown_world_time) == ()
    assert selection.no_supported_change is False


def test_world_and_belief_windows_are_both_half_open() -> None:
    api = _api()
    candidates = (
        _candidate(
            api,
            10,
            "create",
            world_effective_at=WORLD_START,
            recorded_at=BELIEF_START,
        ),
        _candidate(
            api,
            11,
            "create",
            world_effective_at=WORLD_END,
            recorded_at=BELIEF_START,
        ),
        _candidate(
            api,
            12,
            "create",
            world_effective_at=WORLD_START,
            recorded_at=BELIEF_END,
        ),
        _candidate(
            api,
            13,
            "create",
            world_effective_at=WORLD_START - timedelta(days=1),
            recorded_at=BELIEF_START,
        ),
        _candidate(
            api,
            14,
            "create",
            world_effective_at=WORLD_START,
            recorded_at=BELIEF_START - timedelta(microseconds=1),
        ),
    )

    selection = _select(api, candidates, _window(api))

    assert _fact_ids(selection.changes) == {UUID(int=10)}


def test_late_discovery_uses_world_effective_and_belief_recorded_time_independently() -> None:
    api = _api()
    discovered_late = _candidate(
        api,
        20,
        "create",
        world_effective_at=date(2026, 7, 1),
        recorded_at=datetime(2026, 7, 5, tzinfo=UTC),
    )
    world_window = {
        "world_start": date(2026, 7, 1),
        "world_end": date(2026, 7, 2),
    }

    after_discovery = _select(
        api,
        (discovered_late,),
        _window(
            api,
            **world_window,
            belief_start=datetime(2026, 7, 5, tzinfo=UTC),
            belief_end=datetime(2026, 7, 6, tzinfo=UTC),
        ),
    )
    before_discovery = _select(
        api,
        (discovered_late,),
        _window(
            api,
            **world_window,
            belief_start=datetime(2026, 7, 1, tzinfo=UTC),
            belief_end=datetime(2026, 7, 2, tzinfo=UTC),
        ),
    )

    assert _fact_ids(after_discovery.changes) == {UUID(int=20)}
    assert tuple(before_discovery.changes) == ()
    assert before_discovery.no_supported_change is True


def test_late_correction_is_a_supersede_in_its_own_belief_window() -> None:
    api = _api()
    initial_belief = _candidate(
        api,
        30,
        "create",
        world_effective_at=date(2026, 7, 1),
        recorded_at=datetime(2026, 7, 5, tzinfo=UTC),
    )
    corrected_belief = _candidate(
        api,
        30,
        "supersede",
        world_effective_at=date(2026, 7, 1),
        recorded_at=datetime(2026, 7, 20, tzinfo=UTC),
    )

    selection = _select(
        api,
        (initial_belief, corrected_belief),
        _window(
            api,
            world_start=date(2026, 7, 1),
            world_end=date(2026, 7, 2),
            belief_start=datetime(2026, 7, 20, tzinfo=UTC),
            belief_end=datetime(2026, 7, 21, tzinfo=UTC),
        ),
    )

    assert tuple(selection.changes) == (corrected_belief,)


def test_unknown_world_time_is_explicit_and_is_never_inferred_from_recording() -> None:
    api = _api()
    unknown_world_time = _candidate(
        api,
        40,
        "create",
        world_effective_at=None,
        recorded_at=BELIEF_START,
        date_unknown_reason="not_disclosed",
    )

    selection = _select(api, (unknown_world_time,), _window(api))

    assert tuple(selection.changes) == ()
    assert tuple(selection.unknown_world_time) == (unknown_world_time,)
    assert getattr(selection.unknown_world_time[0], "date_unknown_reason") == "not_disclosed"
    assert selection.no_supported_change is False


def test_unknown_world_time_without_a_reason_is_unrepresentable() -> None:
    api = _api()

    with pytest.raises(ValueError, match="unknown|reason"):
        _candidate(
            api,
            41,
            "create",
            world_effective_at=None,
            recorded_at=BELIEF_START,
        )


def test_unknown_reason_cannot_be_attached_to_a_known_world_time() -> None:
    api = _api()

    with pytest.raises(ValueError, match="unknown|reason"):
        _candidate(
            api,
            41,
            "create",
            world_effective_at=WORLD_START,
            recorded_at=BELIEF_START,
            date_unknown_reason="not_disclosed",
        )


def test_unknown_world_time_outside_the_belief_window_is_not_reported() -> None:
    api = _api()
    not_yet_recorded = _candidate(
        api,
        42,
        "create",
        world_effective_at=None,
        recorded_at=BELIEF_END,
        date_unknown_reason="source_ambiguous",
    )

    selection = _select(api, (not_yet_recorded,), _window(api))

    assert tuple(selection.changes) == ()
    assert tuple(selection.unknown_world_time) == ()
    assert selection.no_supported_change is True


@pytest.mark.parametrize(
    ("world_start", "world_end", "belief_start", "belief_end"),
    (
        (WORLD_START, WORLD_START, BELIEF_START, BELIEF_END),
        (WORLD_END, WORLD_START, BELIEF_START, BELIEF_END),
        (WORLD_START, WORLD_END, BELIEF_START, BELIEF_START),
        (WORLD_START, WORLD_END, BELIEF_END, BELIEF_START),
    ),
)
def test_empty_or_reversed_delta_windows_are_rejected(
    world_start: date,
    world_end: date,
    belief_start: datetime,
    belief_end: datetime,
) -> None:
    api = _api()

    with pytest.raises(ValueError):
        _window(
            api,
            world_start=world_start,
            world_end=world_end,
            belief_start=belief_start,
            belief_end=belief_end,
        )


def test_only_maintenance_means_no_supported_change() -> None:
    api = _api()
    maintenance = _candidate(
        api,
        50,
        "maintain",
        world_effective_at=WORLD_START,
        recorded_at=BELIEF_START,
    )

    selection = _select(api, (maintenance,), _window(api))

    assert tuple(selection.changes) == ()
    assert tuple(selection.unknown_world_time) == ()
    assert selection.no_supported_change is True


def test_empty_input_means_no_supported_change() -> None:
    api = _api()

    selection = _select(api, (), _window(api))

    assert tuple(selection.changes) == ()
    assert tuple(selection.unknown_world_time) == ()
    assert selection.no_supported_change is True


@given(
    world_offset=st.integers(min_value=-2, max_value=3),
    belief_offset=st.integers(min_value=-2, max_value=3),
    operation=st.sampled_from(("create", "retire", "supersede")),
)
def test_selection_is_exactly_the_intersection_of_both_bounded_clocks(
    world_offset: int, belief_offset: int, operation: str
) -> None:
    api = _api()
    candidate = _candidate(
        api,
        60,
        operation,
        world_effective_at=WORLD_START + timedelta(days=world_offset),
        recorded_at=BELIEF_START + timedelta(days=belief_offset),
    )

    selection = _select(api, (candidate,), _window(api))
    expected = 0 <= world_offset < 2 and 0 <= belief_offset < 2

    assert (tuple(selection.changes) == (candidate,)) is expected
    assert selection.no_supported_change is (not expected)


@given(
    world_offset=st.integers(min_value=-1000, max_value=1000),
    belief_offset=st.integers(min_value=-1000, max_value=1000),
)
def test_maintenance_is_never_a_delta_increment(world_offset: int, belief_offset: int) -> None:
    api = _api()
    maintenance = _candidate(
        api,
        70,
        "maintain",
        world_effective_at=WORLD_START + timedelta(days=world_offset),
        recorded_at=BELIEF_START + timedelta(days=belief_offset),
    )

    selection = _select(api, (maintenance,), _window(api))

    assert tuple(selection.changes) == ()
    assert tuple(selection.unknown_world_time) == ()
    assert selection.no_supported_change is True
