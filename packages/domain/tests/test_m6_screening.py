"""T185 red DOM-007 contract for deterministic four-way screening priority."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from importlib import import_module
from typing import cast


def _screen(rows: tuple[Mapping[str, object], ...]) -> tuple[Mapping[str, object], ...]:
    domain = import_module("nodetrust_domain")
    screen = getattr(domain, "screen", None)
    assert callable(screen), "DOM-007 requires public pure nodetrust_domain.screen"
    result = screen(rows)
    assert isinstance(result, Iterable) and not isinstance(result, (str, bytes, Mapping))
    rendered = tuple(result)
    assert all(isinstance(row, Mapping) for row in rendered)
    return cast(tuple[Mapping[str, object], ...], rendered)


def _row(
    row_id: str,
    *,
    outcome: str = "resolved",
    upper: float | None = None,
    duplicate_of: str | None = None,
) -> dict[str, object]:
    return {
        "row_id": row_id,
        "outcome": outcome,
        "exposure": None if upper is None else {"lower": 0.0, "upper": upper},
        "duplicate_of": duplicate_of,
        "coverage": {"sources_checked": ["registry"], "unresolved": []},
    }


def test_screen_priority_is_deterministic_and_does_not_treat_unknown_as_low_concern() -> None:
    input_rows = (
        _row("low", upper=0.1),
        _row("unknown", outcome="unresolved"),
        _row("high", upper=0.9),
        _row("duplicate", outcome="duplicate", duplicate_of="high"),
        _row("bad", outcome="malformed"),
    )

    first = _screen(input_rows)
    second = _screen(tuple(reversed(input_rows)))

    assert first == second
    by_id = {str(row["row_id"]): row for row in first}
    assert set(by_id) == {"low", "unknown", "high", "duplicate", "bad"}
    assert by_id["high"]["priority"] == "high"
    assert by_id["low"]["priority"] == "low"
    assert by_id["unknown"]["priority"] == "unknown"
    assert by_id["unknown"]["priority"] != by_id["low"]["priority"]
    assert by_id["duplicate"]["duplicate_of"] == "high"
    assert by_id["bad"]["outcome"] == "malformed"


def test_screen_retains_four_way_outcomes_and_coverage_for_every_input_row() -> None:
    results = _screen(
        (
            _row("resolved", upper=0.5),
            _row("unresolved", outcome="unresolved"),
            _row("duplicate", outcome="duplicate", duplicate_of="resolved"),
            _row("malformed", outcome="malformed"),
        )
    )

    assert {row["outcome"] for row in results} == {
        "resolved",
        "unresolved",
        "duplicate",
        "malformed",
    }
    assert all("coverage" in row for row in results)
