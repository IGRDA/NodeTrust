"""T169: pure, interval-safe exposure calculation contract."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import nodetrust_domain as domain
import pytest
from hypothesis import given
from hypothesis import strategies as st


def _exposure_api() -> tuple[Any, Any]:
    required = ("calculate_exposure", "profile_exposure_summary")
    missing = tuple(name for name in required if not callable(getattr(domain, name, None)))
    assert not missing, (
        "M6 exposure public boundary is incomplete; missing exports: "
        f"{', '.join(missing)}"
    )
    return tuple(getattr(domain, name) for name in required)


def _edge(
    source: str,
    target: str,
    *,
    predicate: str = "OWNS",
    lower: float | None = 1.0,
    upper: float | None = 1.0,
    evidence_id: str,
) -> dict[str, object]:
    return {
        "from": source,
        "to": target,
        "predicate": predicate,
        "lower": lower,
        "upper": upper,
        "evidence_id": evidence_id,
    }


def _calculate(edges: Sequence[Mapping[str, object]]) -> Mapping[str, object]:
    calculate, _profile = _exposure_api()
    result = calculate(
        edges=edges,
        source="risk-source",
        target="target",
        as_of="2026-09-09",
        threshold=0.5,
    )
    assert isinstance(result, Mapping)
    return result


def _number(result: Mapping[str, object], field: str) -> float:
    value = result[field]
    assert isinstance(value, (int, float)) and not isinstance(value, bool)
    return float(value)


def test_interval_arithmetic_propagates_ownership_not_commercial_predicates() -> None:
    """BEH-010: a known ownership chain multiplies; a supplier edge is not ownership."""

    result = _calculate(
        (
            _edge("risk-source", "holdco", evidence_id="evidence-source-holdco"),
            _edge(
                "holdco",
                "target",
                lower=0.6,
                upper=0.6,
                evidence_id="evidence-holdco-target",
            ),
            _edge(
                "risk-source",
                "target",
                predicate="SUPPLIES",
                lower=0.99,
                upper=0.99,
                evidence_id="evidence-commercial-only",
            ),
        ),
    )

    assert result["status"] == "determinate"
    assert result["lower"] == pytest.approx(0.6)
    assert result["upper"] == pytest.approx(0.6)
    assert result["weakest_hop"] == "evidence-holdco-target"
    assert result["paths"]
    assert result["reason"] is None


@given(st.floats(min_value=0.0, max_value=0.7, allow_nan=False, allow_infinity=False))
def test_adding_ownership_evidence_never_lowers_the_lower_bound(extra_share: float) -> None:
    """INV-042: additional independent ownership support is monotone in the lower bound."""

    baseline = _calculate(
        (_edge("risk-source", "target", lower=0.2, upper=0.2, evidence_id="baseline"),),
    )
    augmented = _calculate(
        (
            _edge("risk-source", "target", lower=0.2, upper=0.2, evidence_id="baseline"),
            _edge(
                "risk-source",
                "target",
                lower=extra_share,
                upper=extra_share,
                evidence_id="additional-evidence",
            ),
        ),
    )

    assert _number(augmented, "lower") >= _number(baseline, "lower")
    assert _number(augmented, "lower") <= _number(augmented, "upper")


def test_uncertain_threshold_is_indeterminate_without_false_certainty() -> None:
    """BEH-010/INV-044: an interval crossing 50% is a first-class indeterminate answer."""

    result = _calculate(
        (
            _edge(
                "risk-source",
                "target",
                lower=0.3,
                upper=0.7,
                evidence_id="uncertain-ownership",
            ),
        ),
    )

    assert result["status"] == "indeterminate"
    assert result["lower"] == pytest.approx(0.3)
    assert result["upper"] == pytest.approx(0.7)
    assert result["reason"] == "threshold_crossed"
    assert result["paths"]


def test_cycle_or_missing_bound_returns_explicit_indeterminacy_and_recomputes_canonically() -> None:
    """BEH-011/012: no cycle or unknown bound may collapse into a determinate answer."""

    cyclic = (
        _edge("risk-source", "intermediary", evidence_id="cycle-entry"),
        _edge("intermediary", "risk-source", evidence_id="cycle-return"),
    )
    missing_bound = (
        _edge(
            "risk-source",
            "target",
            lower=None,
            upper=0.6,
            evidence_id="unknown-share",
        ),
    )

    first_cycle = _calculate(cyclic)
    second_cycle = _calculate(tuple(reversed(cyclic)))
    unknown = _calculate(missing_bound)

    assert first_cycle == second_cycle
    assert first_cycle["status"] == "indeterminate"
    assert first_cycle["reason"] == "cycle_detected"
    assert unknown["status"] == "indeterminate"
    assert unknown["lower"] == pytest.approx(0.0)
    assert unknown["upper"] == pytest.approx(0.6)
    assert unknown["reason"] == "missing_bounds"


def test_profile_exposure_summary_preserves_the_safe_interval_result() -> None:
    """FR-016: PROFILE presents exposure as a range, never a confidence-collapsed score."""

    _calculate_exposure, profile_summary = _exposure_api()
    edges = (
        _edge(
            "risk-source",
            "target",
            lower=0.3,
            upper=0.7,
            evidence_id="profile-uncertainty",
        ),
    )

    summary = profile_summary(
        edges=edges,
        source="risk-source",
        target="target",
        as_of="2026-09-09",
        threshold=0.5,
    )

    assert summary["status"] == "indeterminate"
    assert summary["lower"] == pytest.approx(0.3)
    assert summary["upper"] == pytest.approx(0.7)
    assert summary["lower"] < summary["upper"]
