"""T171 red API contract for generated CTR-018 PATH and PROFILE exposure summaries."""

from __future__ import annotations

from importlib import import_module
from typing import Any


def _contracts() -> Any:
    contracts = import_module("nodetrust_contracts")
    query_path = getattr(contracts, "QueryPath", None)
    assert query_path is not None, "CTR-018 generated QueryPath must be exported before API wiring"
    return contracts


def test_path_api_is_wired_to_the_generated_ctr_018_request_result_type() -> None:
    contracts = _contracts()
    api = import_module("nodetrust_api")
    router_factory = getattr(api, "create_path_router", None)
    assert callable(router_factory), "BEH-021 requires a thin public PATH router factory"
    router = router_factory(path_port=object())
    paths = {(route.path, tuple(route.methods or ())) for route in router.routes}
    assert ("/paths", ("POST",)) in paths
    assert contracts.QueryPath is not None


def test_generated_path_type_preserves_temporal_view_and_path_outcomes() -> None:
    query_path = _contracts().QueryPath
    request = query_path.model_validate(
        {
            "document_type": "PATH_REQUEST",
            "schema_version": "1.0.0",
            "source_entity_ref": "11111111-1111-4111-8111-111111111111",
            "target_entity_ref": "22222222-2222-4222-8222-222222222222",
            "as_of": "2026-09-09T00:00:00Z",
            "temporal_view": "world",
        }
    )
    assert request.temporal_view == "world"
    assert {"ambiguous", "cycle_detected"}.issubset(set(query_path.path_outcomes()))


def test_profile_result_exposes_interval_exposure_with_derivation_and_unknown_segments() -> None:
    contracts = import_module("nodetrust_contracts")
    profile = getattr(contracts, "QueryProfile", None)
    assert profile is not None
    fields = getattr(profile, "model_fields", {})
    assert "exposure" in fields, (
        "DOM-007 PROFILE must expose lower/upper exposure summaries with derivation and unknown segments"
    )
