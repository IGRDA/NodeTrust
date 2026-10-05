import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from nodetrust_contracts import SourceApprovalRequest, SourceRevocationRequest
from nodetrust_contracts_codegen import schema_validator
from nodetrust_sources import WebSources
from nodetrust_sources.approvals import SourceApprovals


def approval(**changes: Any) -> SourceApprovalRequest:
    return SourceApprovalRequest.model_validate(
        {
            "domain": "publisher.example",
            "terms_url": "https://publisher.example/terms",
            "permission_basis": "Written permission to retain evidence for the project lifetime",
            "reviewer": "Test operator",
            "publisher_domain": "publisher.example",
            "original_publication_confirmed": True,
            "predicates": ["OFFICER_OF"],
            "confirmed": True,
            "retention": "project_lifetime",
            "expires_at": None,
            **changes,
        }
    )


@pytest.fixture
def policies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SourceApprovals:
    monkeypatch.delenv("NODETRUST_SOURCE_REGISTRY", raising=False)
    monkeypatch.setattr(
        "nodetrust_sources.web.validate_public_url",
        lambda url: (url.split("/")[2], "93.184.216.34", 443),
    )
    monkeypatch.setattr(
        "nodetrust_sources.web.public_get",
        lambda url: (b"User-agent: *\nAllow: /", "text/plain")
        if url.endswith("robots.txt")
        else (b"Jane is an officer of Example.", "text/plain"),
    )
    return SourceApprovals(tmp_path / "approvals.json")


def test_approval_is_durable_idempotent_scoped_and_contract_valid(
    policies: SourceApprovals,
) -> None:
    before = policies.entries()
    entry = policies.approve(approval())
    assert policies.approve(approval()).policy_id == entry.policy_id
    restarted = SourceApprovals(policies.path)
    assert len(restarted.entries()) == len(before) + 1
    source = restarted.lookup("publisher.example")
    assert source is not None
    assert source["eligibility"]["source_class"] == "corroborating"
    assert source["predicate_authority"] == [
        {"predicate": "OFFICER_OF", "authority": "corroborating"}
    ]
    assert restarted.lookup("sub.publisher.example") is None
    assert restarted.lookup("publisher.example.attacker.com") is None
    schema = json.loads(
        (Path(__file__).resolve().parents[3] / "contracts/schema/source.schema.json").read_text()
    )
    schema_validator()(schema).validate(source)
    assert entry.request and entry.request.permission_basis == approval().permission_basis
    assert [item for item in restarted.entries() if item.origin != "custom"] == before


def test_refresh_fetches_new_evidence_without_promoting_the_old_preview(
    policies: SourceApprovals, tmp_path: Path
) -> None:
    web = WebSources(blob_root=tmp_path / "blobs", registry={}, source_lookup=policies.lookup)

    def clock() -> dict[str, object]:
        return {"mode": "live", "as_of": datetime.now(UTC).isoformat()}

    preview: Any = web.fetch(
        {"url": "https://publisher.example/page", "purpose": "preview"}, clock()
    )
    assert preview["preview_only"] and preview["source"] is None
    entry = policies.approve(approval())
    retained: Any = web.fetch(
        {"url": "https://publisher.example/page", "purpose": "preview"}, clock()
    )
    assert retained["source"]["source_id"] == entry.source_id
    assert retained["document"]["source_id"] == entry.source_id
    assert retained["raw_text"] == preview["raw_text"]
    assert preview["source"] is None
    policies.revoke(
        entry.policy_id, SourceRevocationRequest(reviewer="Operator", reason="Permission withdrawn")
    )
    assert policies.lookup("publisher.example") is None
    with pytest.raises(ValueError, match="revoked, expired"):
        policies.require_current([retained["source"]])
    assert policies.entries()[-1].revoked_by == "Operator"
    assert retained["source"]["status"]["state"] == "active"


@pytest.mark.parametrize(
    "domain",
    [
        "www.sec.gov",
        "opensanctions.org",
        "foo.opensanctions.org",
        "localhost",
        "127.0.0.1",
        "*.example.com",
        "example.com/path",
        "example.com:443",
        "service.internal",
    ],
)
def test_custom_approval_cannot_override_maintained_or_forbidden_sources(
    policies: SourceApprovals, domain: str
) -> None:
    with pytest.raises(ValueError):
        policies.approve(approval(domain=domain))
    assert not policies.path.exists()


def test_expiry_replacement_and_tampering_fail_closed(policies: SourceApprovals) -> None:
    entry = policies.approve(
        approval(expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat())
    )
    source = policies.lookup(entry.domain)
    assert source
    altered = deepcopy(source)
    altered["predicate_authority"][0]["authority"] = "authoritative"
    with pytest.raises(ValueError, match="changed"):
        policies.require_current([altered])
    rows = json.loads(policies.path.read_text())
    rows[0]["entry"]["request"]["expires_at"] = "2000-01-01T00:00:00Z"
    policies.path.write_text(json.dumps(rows))
    assert policies.entries()[-1].status == "expired"
    assert policies.lookup(entry.domain) is None
    with pytest.raises(ValueError, match="expired"):
        policies.require_current([source])
    replacement = policies.approve(approval())
    assert replacement.source_id != entry.source_id
    with pytest.raises(ValueError, match="expired"):
        policies.require_current([source])


def test_relationship_scope_cannot_be_expanded_by_extractor(policies: SourceApprovals) -> None:
    policies.approve(approval())
    source = policies.lookup("publisher.example")
    assert source
    evidence = [{"evidence_id": "e1", "source_id": source["source_id"]}]
    policies.require_claim_scope(
        [source], [{"predicate": "OFFICER_OF", "evidence_ids": ["e1"]}], evidence
    )
    with pytest.raises(ValueError, match="relationship scope"):
        policies.require_claim_scope(
            [source], [{"predicate": "OWNS", "evidence_ids": ["e1"]}], evidence
        )


def test_robots_denial_and_missing_permission_do_not_create_approval(
    policies: SourceApprovals, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "nodetrust_sources.web.public_get",
        lambda url: (b"User-agent: *\nDisallow: /", "text/plain"),
    )
    with pytest.raises(ValueError, match="robots"):
        policies.approve(approval())
    with pytest.raises(ValueError):
        approval(confirmed=False)
    with pytest.raises(ValueError):
        approval(permission_basis=" ")
    assert not policies.path.exists()
