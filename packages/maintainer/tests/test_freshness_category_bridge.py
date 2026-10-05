"""Public policy proof for the predicate-registry freshness bridge."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from nodetrust_maintainer import assess_freshness


@pytest.mark.parametrize(
    ("predicate", "predicate_category", "target_days"),
    [
        ("DIRECT_PARENT_OF", "Parents", 30),
        ("ULTIMATE_PARENT_OF", "Parents", 30),
        ("DIRECTOR_OF", "Leadership & Management", 7),
        ("OFFICER_OF", "Leadership & Management", 7),
        ("DESIGNATED_BY", "Activities", 1),
    ],
)
def test_registry_category_schedules_corpus_predicates(
    predicate: str,
    predicate_category: str,
    target_days: int,
) -> None:
    """A registry category selects the OPS-001 policy for its predicate."""
    assessment = assess_freshness(
        predicate,
        predicate_category=predicate_category,
        last_verified_at=None,
        as_of=datetime(2026, 9, 11, tzinfo=UTC),
    )

    assert assessment.target_days == target_days
    assert assessment.overdue is True


def test_unknown_registry_category_fails_closed() -> None:
    """A category with no freshness policy must never receive a guessed cadence."""
    with pytest.raises(ValueError, match="category"):
        assess_freshness(
            "DIRECT_PARENT_OF",
            predicate_category="Unregistered category",
            last_verified_at=None,
            as_of=datetime(2026, 9, 11, tzinfo=UTC),
        )
