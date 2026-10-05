"""Spec 005: the research loop runs, and the trust boundary holds while it does."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest
from nodetrust_cli.research_loop.adapters import (
    AdjudicationUnavailable,
    DeterministicAdjudicator,
    GleifResearchSource,
    RetainedDocumentStore,
    SourceRefused,
    StructuredExtractor,
    build_commit_batch,
)
from nodetrust_cli.research_loop.keys import DEV_KEY_ID, ensure_dev_signing_key
from nodetrust_orchestration.m1_pipeline import M1ApplicationPipeline

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "experiments/configs/m1-synthetic.json"
CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
FIXTURE = ROOT / "packages/sources/fixtures/corpus/gleif/records/former-name.json"
RUN_ID = "11111111-1111-4111-8111-111111111111"


def _payload(tmp_path: Path) -> dict[str, Any]:
    store = RetainedDocumentStore(tmp_path / "blobs")
    document = GleifResearchSourceStub(FIXTURE.read_bytes()).acquire({}, mode="capture")
    store.retain(document)
    extractor = StructuredExtractor(store, config_hash=CONFIG_HASH)
    return cast(dict[str, Any], extractor.extract(document.document_version_id, run_id=RUN_ID))


class GleifResearchSourceStub(GleifResearchSource):
    """A Source bound to retained bytes, so the unit tests never touch the network."""

    def __init__(self, content: bytes) -> None:
        super().__init__()
        self._content = content

    def _fetch(self, resource: str) -> bytes:
        del resource
        return self._content

    def acquire(self, task: Any, *, mode: str) -> Any:
        return super().acquire(
            {"resource": "https://api.gleif.org/api/v1/lei-records/HWUPKR0MPOU8FGXBT394"},
            mode=mode,
        )


# ── the payload the Producer signs ────────────────────────────────────────────


def test_the_extracted_payload_satisfies_the_ctr_007_contract(tmp_path: Path) -> None:
    from nodetrust_orchestration.signing import _validate_claimset_payload

    _validate_claimset_payload(_payload(tmp_path), expected_config_hash=CONFIG_HASH)


def test_every_claim_cites_evidence_that_resolves_in_the_retained_document(
    tmp_path: Path,
) -> None:
    payload = _payload(tmp_path)
    document = FIXTURE.read_bytes().decode("utf-8")
    evidence = {item["evidence_id"]: item for item in payload["evidence"]}
    assert payload["claims"]
    for claim in payload["claims"]:
        for evidence_id in claim["evidence_ids"]:
            item = evidence[evidence_id]
            retained = document[item["start_offset"] : item["end_offset"]]
            assert retained == item["quoted_text"], "a span that does not resolve is not evidence"


def test_offsets_are_unicode_code_points_not_bytes(tmp_path: Path) -> None:
    """CTR-006 records code points. A byte offset would point inside a character."""

    payload = _payload(tmp_path)
    for item in payload["evidence"]:
        assert item["offset_coordinate_system"] == "unicode_code_point"
        assert item["end_offset"] > item["start_offset"]


def test_reference_closure_is_exact(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    cited = {ref for claim in payload["claims"] for ref in claim["evidence_ids"]}
    assert cited == {item["evidence_id"] for item in payload["evidence"]}
    assert {item["document_version_id"] for item in payload["evidence"]} == {
        item["document_version_id"] for item in payload["document_versions"]
    }


def test_no_model_is_named_on_the_structured_fact_path(tmp_path: Path) -> None:
    """ADR-0061. The 'extractor' is a JSON Pointer read, and says so."""

    payload = _payload(tmp_path)
    for claim in payload["claims"]:
        assert claim["extractor_provider"] == "deterministic"
        assert claim["prompt_version"] == "none"


# ── adjudication ──────────────────────────────────────────────────────────────


class _Verified:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload


def test_a_deterministic_claim_records_the_bar_it_cleared(tmp_path: Path) -> None:
    """INV-108. No fact commits without a DecisionEvent naming its basis."""

    decision = DeterministicAdjudicator(config_hash=CONFIG_HASH).adjudicate(
        _Verified(_payload(tmp_path))
    )
    decisions = cast(list[dict[str, Any]], decision["decisions"])
    assert decisions
    for item in decisions:
        assert item["disposition"] == "accept"
        assert item["bar"] == "single_authoritative"
        assert item["reason_codes"] == ["authoritative_source"]
        assert item["judge_provider"] is None
        assert "ADR-0061" in item["basis"]


def test_a_claim_needing_a_judge_fails_closed_when_no_provider_is_configured(
    tmp_path: Path,
) -> None:
    """ADR-0065 / SC-204. Never simulated, never guessed."""

    payload = _payload(tmp_path)
    payload["claims"][0]["extractor_version"] = "prose-extractor-1"
    with pytest.raises(AdjudicationUnavailable) as refusal:
        DeterministicAdjudicator(config_hash=CONFIG_HASH).adjudicate(_Verified(payload))
    assert refusal.value.code == "adjudicator-provider-unconfigured"


def test_a_rejected_claim_produces_no_fact_projection(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    decision = {
        "decisions": [
            {
                "decision_id": "d", "claim_id": payload["claims"][0]["claim_id"],
                "disposition": "reject", "reason_codes": ["evidence_bar_not_met"],
            }
        ]
    }
    batch = build_commit_batch(
        payload=payload, decision=decision, config_hash=CONFIG_HASH,
        started_at="2026-09-10T00:00:00Z", envelope={"protected": {}},
    )
    assert batch["fact_projections"] == []


# ── the trust boundary ────────────────────────────────────────────────────────


def test_producer_and_committer_capabilities_are_distinct_objects(tmp_path: Path) -> None:
    """INV-109. The pipeline rejects a collapsed boundary; prove ours is not collapsed."""

    from nodetrust_cli.research_loop.adapters import build_pipeline

    ensure_dev_signing_key(tmp_path / "key.pem")
    pipeline, _, _ = build_pipeline(
        database_url="postgresql://unused/unused",
        artifact_root=tmp_path / "artifacts",
        blob_root=tmp_path / "blobs",
        private_key_path=tmp_path / "key.pem",
        run_config_path=CONFIG,
        config_hash=CONFIG_HASH,
        key_id=DEV_KEY_ID,
    )
    assert isinstance(pipeline, M1ApplicationPipeline)


def test_the_researcher_and_extractor_hold_no_database_handle(tmp_path: Path) -> None:
    """INV-109, checked structurally rather than by inspection."""

    store = RetainedDocumentStore(tmp_path / "blobs")
    source = GleifResearchSourceStub(FIXTURE.read_bytes())
    extractor = StructuredExtractor(store, config_hash=CONFIG_HASH)
    for producer in (source, store, extractor):
        state = vars(producer)
        rendered = json.dumps({key: str(value) for key, value in state.items()})
        assert "psycopg" not in rendered.lower()
        assert "postgresql://" not in rendered
        for value in state.values():
            assert not hasattr(value, "execute"), f"{producer!r} holds something executable"


def test_a_source_outside_the_allowlisted_origin_is_refused() -> None:
    with pytest.raises(SourceRefused) as refusal:
        GleifResearchSource().acquire({"resource": "https://evil.test/x"}, mode="capture")
    assert refusal.value.code == "source_ineligible"


def test_replay_without_a_retained_recording_refuses_rather_than_fetching() -> None:
    with pytest.raises(SourceRefused) as refusal:
        GleifResearchSource().acquire(
            {"resource": "https://api.gleif.org/api/v1/lei-records/HWUPKR0MPOU8FGXBT394"},
            mode="replay",
        )
    assert refusal.value.code == "undated_replay"


# ── the development key ───────────────────────────────────────────────────────


def test_the_development_key_matches_the_pinned_public_key(tmp_path: Path) -> None:
    """The signer and verifier must agree with no operator-supplied credential (FR-209)."""

    from cryptography.hazmat.primitives import serialization

    path = ensure_dev_signing_key(tmp_path / "key.pem")
    material = path.read_bytes()
    assert b"NO security" in material, "the key must announce that it is not a secret"
    private = serialization.load_pem_private_key(
        material[material.index(b"-----BEGIN") :], password=None
    )
    public = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    manifest = json.loads(CONFIG.read_text())["orchestration"]["claimset_key_manifest"]
    import base64

    pinned = manifest["keys"][0]["public_key"]
    assert base64.urlsafe_b64decode(pinned + "=" * (-len(pinned) % 4)) == public


def test_the_key_is_written_read_only_to_its_owner(tmp_path: Path) -> None:
    path = ensure_dev_signing_key(tmp_path / "key.pem")
    assert path.stat().st_mode & 0o077 == 0
