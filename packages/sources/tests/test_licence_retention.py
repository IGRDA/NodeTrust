"""T216: restrictive source licences fail closed until CTR-027 deletion is verified."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import nodetrust_sources as sources
import pytest


def _admission_boundary() -> tuple[Any, type[Any]]:
    admit = getattr(sources, "admit_source", None)
    clock_type = getattr(sources, "ClockBoundary", None)
    missing: list[str] = []
    if not callable(admit):
        missing.append("admit_source")
    if not isinstance(clock_type, type):
        missing.append("ClockBoundary")
    assert not missing, (
        "CTR-027 source-admission boundary is incomplete; missing exports: "
        f"{', '.join(missing)}"
    )
    assert callable(admit)
    assert isinstance(clock_type, type)
    return admit, clock_type


def _source() -> dict[str, object]:
    source_id = "10000000-0000-4000-8000-000000000216"
    return {
        "source_id": source_id,
        "source_key": "licence-retention-test",
        "source_version": 1,
        "name": "Licence retention test registry",
        "kind": "registry",
        "adapter": {"adapter_id": "synthetic", "adapter_version": "1.2.3", "transport": "file"},
        "eligibility": {
            "source_class": "primary",
            "producer_use": "evidence",
            "policy_version": "m1-test-policy-v1",
            "reason": "Public conformance source.",
        },
        "predicate_authority": [
            {"predicate": "HAS_LEGAL_NAME", "authority": "authoritative"},
        ],
        "independence": {
            "state": "known",
            "derivation": "origin",
            "independence_group": "origin-licence-test",
            "source_family": "family-licence-test",
            "origin_source_ids": [source_id],
            "derived_from_source_ids": [],
            "assessment_method": "declared",
            "policy_version": "m1-test-policy-v1",
            "unknown_reason": None,
        },
        "legal": {
            "access": {
                "classification": "public",
                "content_login_required": False,
                "terms_url": "https://example.test/terms",
            },
            "licence": {
                "state": "known",
                "identifier": "CC-BY-4.0",
                "name": "Creative Commons Attribution 4.0",
                "terms_url": "https://example.test/licence",
                "redistribution": "permitted",
                "retention": "project_lifetime",
                "attribution_required": True,
                "unknown_reason": None,
            },
            "robots": {
                "state": "respected",
                "checked_at": "2026-09-08T08:00:00Z",
                "user_agent": "NodeTrust-test/1.0",
                "unknown_reason": None,
            },
            "terms": {
                "status": "accepted",
                "url": "https://example.test/terms",
                "version": "2026-09-01",
                "reviewed_at": "2026-09-08T08:00:00Z",
                "unknown_reason": None,
            },
        },
        "coverage": {
            "jurisdiction_scope": "explicit",
            "jurisdictions": ["GB"],
            "jurisdiction_unknown_reason": None,
            "languages": ["en"],
            "language_unknown_reason": None,
        },
        "validity": {
            "valid_from": "2026-09-01T00:00:00Z",
            "valid_from_unknown_reason": None,
            "valid_to": None,
            "valid_to_state": "open",
            "valid_to_unknown_reason": None,
        },
        "status": {"state": "active", "reason": None},
    }


def _clock() -> Any:
    _admit, clock_type = _admission_boundary()
    return clock_type.from_mapping({"mode": "synthetic", "as_of": "2026-09-09T00:00:00Z"})


def _restrictive_source() -> dict[str, object]:
    restricted = deepcopy(_source())
    legal = restricted["legal"]
    assert isinstance(legal, dict)
    licence = legal["licence"]
    assert isinstance(licence, dict)
    licence["retention"] = "time_limited"
    return restricted


def test_project_lifetime_admits_but_restrictive_licence_refuses_with_coverage_option() -> None:
    """CON-003: a source is not admitted on a promise to solve deletion later."""

    admit, _clock_type = _admission_boundary()
    admitted = admit(_source(), adapter_id="synthetic", clock=_clock())

    assert admitted is not None
    with pytest.raises(sources.SourceRefusal) as refusal:
        admit(_restrictive_source(), adapter_id="synthetic", clock=_clock())

    assert refusal.value.reason is sources.SourceRefusalReason.LICENCE_RETENTION
    detail = refusal.value.detail.lower()
    assert "coverage" in detail
    assert any(option in detail for option in ("licence", "license", "obtain", "alternative"))


@pytest.mark.parametrize(
    "deletion_capability",
    (
        None,
        {"ctr_027_active": True, "inv_102_verified": True, "deletion_workflow_verified": False},
        {"ctr_027_active": True, "inv_102_verified": False, "deletion_workflow_verified": True},
        {"ctr_027_active": False, "inv_102_verified": True, "deletion_workflow_verified": True},
    ),
)
def test_partial_or_missing_deletion_capability_never_admits_restrictive_licence(
    deletion_capability: dict[str, bool] | None,
) -> None:
    """CTR-027 and INV-102 require all deletion/re-adjudication controls, not a partial flag."""

    admit, _clock_type = _admission_boundary()

    with pytest.raises(sources.SourceRefusal) as refusal:
        admit(
            _restrictive_source(),
            adapter_id="synthetic",
            clock=_clock(),
            deletion_capability=deletion_capability,
        )

    assert refusal.value.reason is sources.SourceRefusalReason.LICENCE_RETENTION


def test_fully_verified_ctr_027_and_inv_102_capability_admits_restrictive_licence() -> None:
    """A restrictive source becomes admissible only after every required control is verified."""

    admit, _clock_type = _admission_boundary()

    admitted = admit(
        _restrictive_source(),
        adapter_id="synthetic",
        clock=_clock(),
        deletion_capability={
            "ctr_027_active": True,
            "inv_102_verified": True,
            "deletion_workflow_verified": True,
        },
    )

    assert admitted is not None
