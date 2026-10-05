"""Predicate-specific freshness policy.

Freshness is operational scheduling state.  Assessing it never creates a fact
version; callers use the returned due instant to plan a MAINTAIN check.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

_IN_FLIGHT_TRANSACTION_STATUSES = frozenset({"announced", "signed", "approved"})
_TARGET_DAYS_BY_PREDICATE = {
    "SANCTIONED_BY": 1,
    "HOLDS_ROLE_AT": 7,
    "OWNS": 30,
    "ACCOUNT_AT": 90,
    "CORRESPONDENT_FOR": 90,
    "HAS_CONTACT_INFORMATION": 90,
}

# `predicate_registry` is the owner of the corpus vocabulary.  A caller that has read a
# registry row therefore passes its category here instead of teaching this operational
# policy every spelling of a predicate.  These are OPS-001 cadence families, not a second
# predicate taxonomy: the registry remains the one-to-many mapping from predicate to family.
_TARGET_DAYS_BY_CATEGORY = {
    "Parents": 30,
    "Ownership, Control & Organizational Structure": 30,
    "Leadership & Management": 7,
    # The currently registered regulatory designation lives in Activities.  This is the
    # conservative cadence for that category until CTR-003 grows a more granular freshness
    # family; an unknown category still fails closed below.
    "Activities": 1,
    "Facilitation & Support": 30,
    "Business Associates": 30,
    "Financial Relationships": 90,
    "Contact Information": 90,
    "Transactions": 3,
}


@dataclass(frozen=True, slots=True)
class FreshnessAssessment:
    """A deterministic scheduling decision for one predicate."""

    target_days: int
    overdue: bool
    next_check_at: datetime
    fact_version_required: bool = False


def assess_freshness(
    predicate: str,
    *,
    last_verified_at: datetime | None,
    as_of: datetime,
    transaction_status: str | None = None,
    predicate_category: str | None = None,
) -> FreshnessAssessment:
    """Assess whether a predicate is due under OPS-001.

    The due boundary is inclusive.  A never-checked predicate is due at the
    supplied clock instant without inventing a verification timestamp.
    """

    normalized_as_of = _aware_utc(as_of, field="as_of")
    normalized_predicate = _predicate_name(predicate)
    normalized_status = _transaction_status(transaction_status)
    normalized_category = _predicate_category(predicate_category)

    if normalized_status in _IN_FLIGHT_TRANSACTION_STATUSES:
        target_days = 3
    elif normalized_category is not None:
        try:
            target_days = _TARGET_DAYS_BY_CATEGORY[normalized_category]
        except KeyError as error:
            raise ValueError(
                f"no freshness target for predicate category {predicate_category!r}"
            ) from error
    else:
        try:
            target_days = _TARGET_DAYS_BY_PREDICATE[normalized_predicate]
        except KeyError as error:
            raise ValueError(f"no freshness target for predicate {predicate!r}") from error

    if last_verified_at is None:
        return FreshnessAssessment(
            target_days=target_days,
            overdue=True,
            next_check_at=normalized_as_of,
        )

    normalized_verified_at = _aware_utc(last_verified_at, field="last_verified_at")
    if normalized_verified_at > normalized_as_of:
        raise ValueError("last_verified_at cannot be after as_of")

    due_at = normalized_verified_at + timedelta(days=target_days)
    return FreshnessAssessment(
        target_days=target_days,
        overdue=normalized_as_of >= due_at,
        next_check_at=due_at,
    )


def _aware_utc(value: datetime, *, field: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value.astimezone(UTC)


def _predicate_name(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("predicate must be a string")
    normalized = value.strip().upper()
    if not normalized:
        raise ValueError("predicate must not be empty")
    return normalized


def _transaction_status(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("transaction_status must be a string or None")
    normalized = value.strip().casefold()
    if not normalized:
        raise ValueError("transaction_status must not be empty")
    return normalized


def _predicate_category(value: str | None) -> str | None:
    """Validate a category copied verbatim from ``predicate_registry``.

    The Maintainer deliberately does not query or duplicate that registry: its caller owns
    the read capability and supplies the registry's result as data.
    """

    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("predicate_category must be a string or None")
    normalized = value.strip()
    if not normalized:
        raise ValueError("predicate_category must not be empty")
    return normalized
