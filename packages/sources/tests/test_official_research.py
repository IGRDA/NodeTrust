import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from nodetrust_contracts_codegen import schema_validator
from nodetrust_sources.official_research import (
    authority_for_url,
    sanctions_queries,
    source_coverage,
)


def test_official_discovery_covers_four_regimes_without_aggregators() -> None:
    queries = sanctions_queries("Jane Doe")
    assert len(queries) == 4
    assert all("Jane Doe" in query for query in queries)
    assert "UK Sanctions List" in queries[2]
    assert authority_for_url("https://gov.uk.attacker.example/sanctions") is None
    assert authority_for_url("https://opensanctions.org/entities") is None
    assert authority_for_url("https://main.un.org/securitycouncil") == "UN"


def test_retrieval_never_claims_screening_or_clearance() -> None:
    coverage = source_coverage(
        ["https://ofac.treasury.gov/a"],
        ["https://ofac.treasury.gov/a", "https://gov.uk/b"],
        "2026-09-19T10:00:00Z",
    )
    by_authority = {row["authority"]: row for row in coverage}
    assert by_authority["US"]["status"] == "documents_retrieved"
    assert by_authority["UK"]["status"] == "retrieval_incomplete"
    assert by_authority["EU"]["status"] == "not_checked"
    assert by_authority["EU"]["checked_at"] is None


def test_synthetic_sources_cannot_enter_live_research() -> None:
    import pytest
    from nodetrust_sources.policy import ClockBoundary, admit_source
    from nodetrust_sources.port import SourceRefusal

    clock = ClockBoundary.from_mapping({"mode": "live", "as_of": "2026-09-19T00:00:00Z"})
    with pytest.raises(SourceRefusal, match="Synthetic fixtures"):
        admit_source({}, adapter_id="synthetic", clock=clock)


def test_all_four_regimes_have_primary_source_policies() -> None:
    from nodetrust_contracts import Source
    from nodetrust_sources.registry import web_source_registry

    registry = web_source_registry()
    schema = json.loads(
        (Path(__file__).resolve().parents[3] / "contracts/schema/source.schema.json").read_text()
    )
    for host in ("ofac.treasury.gov", "eur-lex.europa.eu", "www.gov.uk", "main.un.org"):
        record = cast(dict[str, Any], registry[host])
        Source.model_validate(record)
        schema_validator()(schema).validate(record)
        assert record["eligibility"]["source_class"] == "primary"
        assert {"predicate": "DESIGNATED_BY", "authority": "authoritative"} in record[
            "predicate_authority"
        ]


def test_official_retrieval_retains_robots_observation_and_publisher_independence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nodetrust_sources.registry import web_source_registry
    from nodetrust_sources.web import WebSources

    registry = web_source_registry()
    host = "main.un.org"
    monkeypatch.setattr(
        "nodetrust_sources.web.validate_public_url", lambda url: (host, "1.1.1.1", 443)
    )
    monkeypatch.setattr(
        "nodetrust_sources.web.public_get",
        lambda url: (b"User-agent: *\nAllow: /", "text/plain")
        if url.endswith("robots.txt")
        else (b"<main>Official notice</main>", "text/html"),
    )
    before = datetime.now(UTC)
    result = cast(
        dict[str, Any],
        WebSources(blob_root=tmp_path, registry=registry).fetch(
            {"url": "https://main.un.org/notice"},
            {"mode": "live", "as_of": "2026-09-19T00:00:00Z"},
        ),
    )
    source = result["source"]
    schema = json.loads(
        (Path(__file__).resolve().parents[3] / "contracts/schema/source.schema.json").read_text()
    )
    schema_validator()(schema).validate(source)
    assert datetime.fromisoformat(source["legal"]["robots"]["checked_at"]) >= before
    assert source["source_id"] != registry[host]["source_id"]
    assert source["independence"]["independence_group"] == "un-security-council"
    assert cast(dict[str, Any], registry[host])["legal"]["robots"]["state"] == "unknown"
    assert result["document"]["source_id"] == source["source_id"]


def test_custom_retention_permission_does_not_make_a_penalty_authoritative(tmp_path: Path) -> None:
    import pytest
    from nodetrust_sources.approvals import SourceApprovals
    from nodetrust_sources.registry import web_source_registry

    policies = SourceApprovals(tmp_path / "approvals.json")
    secondary = {
        "source_id": "s",
        "source_key": "custom-web-news",
        "eligibility": {"source_class": "corroborating"},
        "predicate_authority": [{"predicate": "FINED_BY", "authority": "corroborating"}],
    }
    claim = {"predicate": "FINED_BY", "evidence_ids": ["e"]}
    evidence = [{"evidence_id": "e", "source_id": "s"}]
    with pytest.raises(ValueError, match="authoritative primary"):
        policies.require_claim_scope([secondary], [claim], evidence)
    official = web_source_registry()["ofac.treasury.gov"]
    policies.require_claim_scope(
        [official], [claim], [{"evidence_id": "e", "source_id": official["source_id"]}]
    )
