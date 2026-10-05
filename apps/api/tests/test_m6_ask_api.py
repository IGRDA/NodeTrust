"""T201 red API contract for generated, provenance-complete CTR-021 ASK responses."""

from __future__ import annotations

from importlib import import_module
from typing import Any


def _contracts() -> Any:
    contracts = import_module("nodetrust_contracts")
    query_ask = getattr(contracts, "QueryAsk", None)
    assert query_ask is not None, "CTR-021 generated QueryAsk must be exported before API wiring"
    return contracts


def test_ask_api_is_a_thin_router_over_the_generated_ctr_021_boundary() -> None:
    contracts = _contracts()
    api = import_module("nodetrust_api")
    router_factory = getattr(api, "create_ask_router", None)
    assert callable(router_factory), "BEH-024 requires a thin public ASK router factory"
    router = router_factory(ask_port=object())
    routes = {(route.path, tuple(route.methods or ())) for route in router.routes}
    assert ("/asks", ("POST",)) in routes
    assert contracts.QueryAsk is not None


def test_generated_ask_answer_requires_fact_evidence_and_citation_chain_provenance() -> None:
    query_ask = _contracts().QueryAsk
    fields = getattr(query_ask, "model_fields", {})
    assert {"assertions", "citations", "as_of"}.issubset(fields)
    assertion_type = fields["assertions"].annotation
    assert assertion_type is not None


def test_generated_ask_abstention_has_no_assertions_and_exposes_missing_knowledge_follow_up() -> None:
    query_ask = _contracts().QueryAsk
    result = query_ask.model_validate(
        {
            "document_type": "ASK_RESULT",
            "schema_version": "1.0.0",
            "question": "Who owns the unrecorded company?",
            "as_of": "2026-09-09T00:00:00Z",
            "outcome": "abstain",
            "assertions": [],
            "missing_knowledge": ["No retained ownership evidence"],
            "follow_up": ["Research a dated primary ownership filing"],
        }
    )
    assert result.outcome == "abstain"
    assert result.assertions == []
