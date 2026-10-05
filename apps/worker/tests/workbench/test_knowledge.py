import json
from pathlib import Path
from typing import Any, cast

import pytest
from hypothesis import given
from hypothesis import strategies as st
from nodetrust_contracts import ResearchRunRequest
from nodetrust_orchestration import RunStore
from nodetrust_orchestration.knowledge import KnowledgeSteward
from nodetrust_worker.workbench_ingestion import ingest_proposal


def fixture(root: Path, preview_only: bool = False) -> tuple[RunStore, KnowledgeSteward, str]:
    store = RunStore(root)
    run = store.submit(
        ResearchRunRequest.model_validate(
            {
                "question": "Who is president?",
                "source_mode": "urls",
                "urls": ["https://official.example"],
                "strategy": "focused",
                "model_id": "one",
                "judge_model_id": "two",
                "output_mode": "preview",
                "max_seconds": 60,
                "max_documents": 2,
                "max_cost_usd": None,
                "parent_run_id": None,
                "conversation_id": None,
                "idempotency_key": "preview",
            }
        ),
        execution_config={"models": {"one": {"provider": "a"}, "two": {"provider": "b"}}},
    )
    document: dict[str, Any] = {
        "url": "https://official.example",
        "text": "Jane is president.",
        "raw_text": "Jane is president.",
        "source": None if preview_only else {"source_id": "source"},
        "preview_only": preview_only,
        "document": {
            "document_version_id": "d1",
            "content_digest": "sha256:fixture",
            "fetched_at": "2026-09-19T12:00:00Z",
            "published_at": None,
        },
    }
    report = {
        "answer": "Jane",
        "findings": [
            {
                "statement": "Jane is president",
                "quote": "Jane is president.",
                "url": document["url"],
            }
        ],
    }
    (store.directory(run.run_id) / "document-1.json").write_text(json.dumps(document))
    steward = KnowledgeSteward(store)
    steward.propose(run.run_id, report, {document["url"]: document})
    store.finish(run.run_id, "completed", result=report)
    return store, steward, run.run_id


def test_preview_proposal_cannot_bypass_source_or_ingestion_readiness(tmp_path: Path) -> None:
    store, steward, identifier = fixture(tmp_path, preview_only=True)
    proposal = steward.get(identifier, ingestion_ready=False)
    assert len(proposal.findings) == 1
    assert len(proposal.blockers) == 2
    with pytest.raises(ValueError, match="source policy"):
        steward.decide(
            identifier, proposal_hash=proposal.proposal_hash, action="approve", ingestion_ready=True
        )
    assert len(store.recent()) == 1


def test_approval_is_idempotent_and_queued_ingestion_can_be_cancelled(tmp_path: Path) -> None:
    store, steward, identifier = fixture(tmp_path)
    digest = steward.get(identifier, ingestion_ready=True).proposal_hash
    first = steward.decide(identifier, proposal_hash=digest, action="approve", ingestion_ready=True)
    second = steward.decide(
        identifier, proposal_hash=digest, action="approve", ingestion_ready=True
    )
    assert first.ingestion_run_id == second.ingestion_run_id
    assert len(store.recent()) == 2
    assert first.ingestion_run_id is not None
    assert store.get(first.ingestion_run_id).request.output_mode == "ingest"
    assert store.get(identifier).request.output_mode == "preview"
    cancelled = steward.decide(
        identifier, proposal_hash=digest, action="dismiss", ingestion_ready=True
    )
    assert cancelled.status == "cancelled"
    assert not store.claim(first.ingestion_run_id)


def test_proposals_reject_stale_approvals_and_changed_evidence(tmp_path: Path) -> None:
    store, steward, identifier = fixture(tmp_path)
    digest = steward.get(identifier, ingestion_ready=True).proposal_hash
    with pytest.raises(ValueError, match="changed"):
        steward.decide(identifier, proposal_hash="0" * 64, action="approve", ingestion_ready=True)
    path = store.directory(identifier) / "document-1.json"
    doc = json.loads(path.read_text())
    doc["text"] = "Changed evidence"
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="evidence changed"):
        steward.decide(identifier, proposal_hash=digest, action="approve", ingestion_ready=True)


def test_running_preparation_can_be_cancelled_before_confirmation(tmp_path: Path) -> None:
    store, steward, identifier = fixture(tmp_path)
    digest = steward.get(identifier, ingestion_ready=True).proposal_hash
    proposal = steward.decide(
        identifier, proposal_hash=digest, action="approve", ingestion_ready=True
    )
    assert proposal.ingestion_run_id is not None
    store.claim(proposal.ingestion_run_id)
    cancelled = steward.decide(
        identifier, proposal_hash=digest, action="cancel", ingestion_ready=True
    )
    assert cancelled.status == "cancelled"
    assert store.cancelled(proposal.ingestion_run_id)


def test_ingestion_uses_reviewed_snapshot_without_fetching_and_waits_for_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, steward, identifier = fixture(tmp_path)
    digest = steward.get(identifier, ingestion_ready=True).proposal_hash
    proposal = steward.decide(
        identifier, proposal_hash=digest, action="approve", ingestion_ready=True
    )
    assert proposal.ingestion_run_id is not None
    run = store.get(proposal.ingestion_run_id)
    store.claim(run.run_id)
    calls = []

    def publish(*args: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append(args)
        assert args[2]["https://official.example"]["text"] == "Jane is president."
        return {"claimset_id": "c1", "ingestion_config_hash": "config"}

    class Models:
        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            raise AssertionError("Fake publisher does not call models")

    monkeypatch.setattr("nodetrust_worker.workbench_ingestion.publish_claims", publish)
    ingest_proposal(store, run, Models())
    assert len(calls) == 1
    assert steward.get(identifier, ingestion_ready=True).status == "preparing"
    assert store.reconcile_ingestion(
        run.run_id,
        {
            "run_id": run.run_id,
            "claimset_id": "c1",
            "ingestion_config_hash": "config",
            "accepted_facts": ["f1"],
        },
    )
    assert steward.get(identifier, ingestion_ready=True).status == "committed"


@pytest.mark.parametrize(
    ("raw", "quote", "expected"),
    [
        (
            "<h2>Jane Doe</h2><p>President &amp; CFO</p>",
            "Jane Doe\nPresident & CFO",
            "Jane Doe</h2><p>President &amp; CFO",
        ),
        ("<script>False statement</script><p>Verified statement</p>", "False\nstatement", None),
        ("Direct evidence.", "Direct evidence.", "Direct evidence."),
        ("<p>A &#38; B</p>", "A & B", "A &#38; B"),
    ],
)
def test_visible_quotes_map_back_to_exact_retained_bytes(
    raw: str, quote: str, expected: str | None
) -> None:
    from nodetrust_orchestration.knowledge import source_span

    span = source_span(raw, quote)
    if expected is None:
        assert span is None
        return
    assert span is not None
    assert raw[span[0] : span[1]] == expected


def test_canonical_ingestion_uses_raw_html_offsets_for_visible_quotes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nodetrust_orchestration.knowledge import retained_documents
    from nodetrust_worker.workbench_ingestion import publish_claims

    store, _, identifier = fixture(tmp_path)
    run = store.get(identifier)
    documents = retained_documents(store, identifier)
    retained = documents["https://official.example"]
    retained["raw_text"] = "<h2>Jane</h2><p>President &amp; CFO</p>"
    retained["document"].update(
        source_id="s1", retrieval_context={}, published_at_unknown_reason="Unknown"
    )
    report = {"findings": [{"url": retained["url"], "quote": "Jane\nPresident & CFO"}]}
    config = {
        "config_hash": "config",
        "model_assignments": [
            {"role": "extractor", "provider": "a", "model": "extract"},
            {"role": "judge", "provider": "b", "model": "judge"},
        ],
    }
    monkeypatch.setattr(
        "nodetrust_worker.workbench_ingestion.ingestion_settings",
        lambda: (config, tmp_path / "mailbox"),
    )

    class Models:
        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            context = json.loads(prompt.split("\n", 1)[1])
            evidence = context["evidence"][0]
            assert evidence["quoted_text"] == "Jane</h2><p>President &amp; CFO"
            assert (
                retained["raw_text"][evidence["start_offset"] : evidence["end_offset"]]
                == evidence["quoted_text"]
            )
            raise RuntimeError("Validated before mailbox publication")

    with pytest.raises(RuntimeError, match="Validated before mailbox"):
        publish_claims(
            run,
            report,
            documents,
            Models(),
            {"provider": "a", "model": "extract"},
            {"provider": "b", "model": "judge"},
        )
    assert not (tmp_path / "mailbox").exists()


@pytest.mark.parametrize("first_action", ["confirm", "cancel"])
def test_prepared_batch_requires_exact_confirmation_and_commands_survive_restarts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first_action: str
) -> None:
    from nodetrust_orchestration import atomic_json
    from nodetrust_worker.knowledge_commands import process_commands

    commands, receipts = tmp_path / "operator-commands", tmp_path / "receipts"
    monkeypatch.setenv("NODETRUST_WORKBENCH_COMMANDS", str(commands))
    monkeypatch.setenv("NODETRUST_WORKBENCH_RECEIPTS", str(receipts))
    store, steward, identifier = fixture(tmp_path)
    digest = steward.get(identifier, ingestion_ready=True).proposal_hash
    proposal = steward.decide(
        identifier, proposal_hash=digest, action="prepare", ingestion_ready=True
    )
    assert proposal.ingestion_run_id
    child_id = proposal.ingestion_run_id
    store.claim(child_id)
    store.finish(
        child_id, "running", result={"claimset_id": "claimset", "ingestion_config_hash": "config"}
    )
    receipts.mkdir()
    receipt = {
        "run_id": child_id,
        "claimset_id": "claimset",
        "ingestion_config_hash": "config",
        "batch_hash": "f" * 64,
        "status": "prepared",
        "expires_at": "2099-01-01T00:00:00Z",
        "changes": [],
        "decisions": [],
        "follow_up_count": 0,
        "accepted_facts": [],
        "graph_status": "not_applicable",
    }
    atomic_json(receipts / (child_id + ".json"), receipt)
    ready = steward.get(identifier, ingestion_ready=True)
    assert ready.status == "prepared"
    with pytest.raises(ValueError, match="review"):
        steward.decide(
            identifier,
            proposal_hash=digest,
            action="confirm",
            ingestion_ready=True,
            batch_hash="0" * 64,
        )
    with pytest.raises(ValueError, match="current database change state"):
        steward.decide(
            identifier,
            proposal_hash=digest,
            action="undo",
            ingestion_ready=True,
            batch_hash="f" * 64,
        )

    calls = []

    class Committer:
        def decide_knowledge_change(self, run_id: str, batch_hash: str, action: str) -> object:
            calls.append(action)
            receipt["status"] = {"confirm": "committed", "undo": "undone", "cancel": "cancelled"}[
                action
            ]
            return dict(receipt)

    pending = steward.decide(
        identifier,
        proposal_hash=digest,
        action=first_action,
        ingestion_ready=True,
        batch_hash="f" * 64,
    )
    assert pending.status == ("confirming" if first_action == "confirm" else "cancelling")
    assert calls == []  # API only publishes commands; it never writes knowledge.
    process_commands(Committer())
    assert steward.get(identifier, ingestion_ready=True).status == (
        "committed" if first_action == "confirm" else "cancelled"
    )
    if first_action == "confirm":
        steward.decide(
            identifier,
            proposal_hash=digest,
            action="undo",
            ingestion_ready=True,
            batch_hash="f" * 64,
        )
        process_commands(Committer())
        assert steward.get(identifier, ingestion_ready=True).status == "undone"
    process_commands(Committer())  # Simulates a fresh poll after a process restart.
    assert calls == (["confirm", "undo"] if first_action == "confirm" else ["cancel"])


def test_committer_routes_workbench_claims_to_preparation_not_commit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nodetrust_worker.production_ports import _CommitFunctionsPort, _CommitterDatabaseDelegate

    monkeypatch.setenv("NODETRUST_WORKBENCH_COMMANDS", str(tmp_path / "commands"))
    monkeypatch.setenv("NODETRUST_WORKBENCH_RECEIPTS", str(tmp_path / "receipts"))
    calls = []

    class Database:
        def prepare_knowledge_change(self, batch: object) -> object:
            calls.append("prepare")
            return {"status": "prepared"}

        def commit_claimset(self, batch: object) -> object:
            raise AssertionError("Workbench claims must never commit without confirmation")

    port = _CommitFunctionsPort(cast(_CommitterDatabaseDelegate, Database()))
    result = port.commit_batch(
        {
            "source_records": [],
            "signed_claimset": {
                "payload": {
                    "evidence": [],
                    "claims": [
                        {
                            "extractor_version": "workbench-1",
                            "predicate": "OFFICER_OF",
                            "evidence_ids": [],
                        }
                    ],
                }
            },
        }
    )
    assert result["status"] == "prepared"
    assert calls == ["prepare"]


def test_failed_preparation_before_handoff_can_retry_once(tmp_path: Path) -> None:
    store, steward, identifier = fixture(tmp_path)
    digest = steward.get(identifier, ingestion_ready=True).proposal_hash
    first = steward.decide(identifier, proposal_hash=digest, action="prepare", ingestion_ready=True)
    assert first.ingestion_run_id is not None
    store.claim(first.ingestion_run_id)
    store.finish(first.ingestion_run_id, "failed", error="Model schema was rejected")
    failed = steward.get(identifier, ingestion_ready=True)
    assert "Model schema was rejected" in failed.decision
    retry = steward.decide(identifier, proposal_hash=digest, action="prepare", ingestion_ready=True)
    assert retry.ingestion_run_id != first.ingestion_run_id
    duplicate = steward.decide(
        identifier, proposal_hash=digest, action="prepare", ingestion_ready=True
    )
    assert duplicate.ingestion_run_id == retry.ingestion_run_id
    assert len(store.recent()) == 3


def test_failed_preparation_after_handoff_cannot_publish_twice(tmp_path: Path) -> None:
    store, steward, identifier = fixture(tmp_path)
    digest = steward.get(identifier, ingestion_ready=True).proposal_hash
    first = steward.decide(identifier, proposal_hash=digest, action="prepare", ingestion_ready=True)
    assert first.ingestion_run_id is not None
    store.claim(first.ingestion_run_id)
    store.finish(
        first.ingestion_run_id,
        "failed",
        result={"claimset_id": "submitted"},
        error="Receipt unavailable",
    )
    retry = steward.decide(identifier, proposal_hash=digest, action="prepare", ingestion_ready=True)
    assert retry.ingestion_run_id == first.ingestion_run_id
    assert len(store.recent()) == 2


def test_extraction_response_is_accepted_by_strict_model_transport() -> None:
    from nodetrust_models.cli_transport import _strict_response_schema
    from nodetrust_worker.workbench_ingestion import _ExtractionClaims

    schema = cast(dict[str, Any], _strict_response_schema(_ExtractionClaims.model_json_schema()))
    assert set(schema["properties"]) == {"claims"}
    claim = schema["properties"]["claims"]["items"]
    assert (
        not {"source_records", "document_versions", "extractor_provider", "claim_id"}
        & claim["properties"].keys()
    )


def test_extraction_preserves_typed_relationship_details_without_arbitrary_fields() -> None:
    from jsonschema import Draft202012Validator
    from nodetrust_worker.workbench_ingestion import _ExtractionClaims

    schema = _ExtractionClaims.model_json_schema()["$defs"]["FactQualifiers"]
    validator = Draft202012Validator(schema)
    assert validator.is_valid({"role_title": "Chief Financial Officer", "role_scope": "group"})
    assert validator.is_valid(
        {
            "transaction_reference": "Announcement 2026-09-19",
            "transaction_status": "announced",
            "amount": 1000,
            "currency": "EUR",
        }
    )
    assert validator.is_valid(
        {
            "authority": "Official regulator",
            "case_reference": "Case 123",
            "enforcement_status": "appealed",
        }
    )
    assert not validator.is_valid({"enforcement_status": "probably guilty"})
    assert not validator.is_valid({"unverified_guess": "anything"})


def test_shared_spans_are_stored_once_and_conflicting_judgments_refuse() -> None:
    from nodetrust_worker.production_ports import _coalesce_judged_evidence

    first = {
        "evidence_id": "span",
        "entailment": {"verdict": "entailed", "judged_at": "2026-09-19T10:00:00Z"},
    }
    repeated = {
        "evidence_id": "span",
        "entailment": {"verdict": "entailed", "judged_at": "2026-09-19T10:01:00Z"},
    }
    assert _coalesce_judged_evidence([first, repeated]) == [first]
    contradictory = {
        "evidence_id": "span",
        "entailment": {"verdict": "not_entailed", "judged_at": "2026-09-19T10:02:00Z"},
    }
    with pytest.raises(ValueError, match="conflicting judgments"):
        _coalesce_judged_evidence([first, contradictory])


def prepared_gap(
    root: Path, monkeypatch: pytest.MonkeyPatch, *, disposition: str = "abstain"
) -> tuple[RunStore, KnowledgeSteward, str]:
    from nodetrust_orchestration import atomic_json

    store, steward, identifier = fixture(root)
    proposal = steward.get(identifier, ingestion_ready=True)
    queued = steward.decide(
        identifier, proposal_hash=proposal.proposal_hash, action="prepare", ingestion_ready=True
    )
    assert queued.ingestion_run_id
    child_id = queued.ingestion_run_id
    store.finish(
        child_id, "running", result={"claimset_id": "claimset", "ingestion_config_hash": "config"}
    )
    receipts = root / "receipts"
    receipts.mkdir()
    monkeypatch.setenv("NODETRUST_WORKBENCH_RECEIPTS", str(receipts))
    atomic_json(
        receipts / (child_id + ".json"),
        {
            "run_id": child_id,
            "claimset_id": "claimset",
            "ingestion_config_hash": "config",
            "batch_hash": "f" * 64,
            "status": "prepared",
            "expires_at": "2099-01-01T00:00:00Z",
            "changes": [],
            "decisions": [
                {"disposition": disposition, "reason_codes": ["entity_resolution_required"]}
            ],
            "follow_up_count": 0,
            "graph_status": "not_applicable",
        },
    )
    return store, steward, identifier


@pytest.mark.parametrize(
    "node_type",
    [
        "Company",
        "Person",
        "Address",
        "BankAccount",
        "PhoneNumber",
        "RegistrationId",
        "RiskTopic",
        "Jurisdiction",
        "CompanyGroup",
    ],
)
def test_missing_identity_research_preserves_evidence_and_boundaries_for_all_node_types(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, node_type: str
) -> None:
    from nodetrust_orchestration import atomic_json

    store, steward, identifier = prepared_gap(tmp_path, monkeypatch)
    path = store.directory(identifier) / "proposal.json"
    original = json.loads(path.read_text())
    original["findings"][0]["statement"] = f"Unresolved {node_type} node in the cited evidence"
    atomic_json(path, original)
    before = steward.get(identifier, ingestion_ready=True)
    child = steward.research_missing_information(identifier)
    repeated = steward.research_missing_information(identifier)
    parent = store.get(identifier)
    assert repeated.run_id == child.run_id
    assert len(store.recent()) == 3
    assert child.request.output_mode == "preview"
    assert child.request.workflow == "research"
    assert child.request.parent_run_id == identifier
    assert child.request.conversation_id == identifier
    assert child.request.question == "Find stronger evidence: Who is president?"
    assert child.execution_config
    context = child.execution_config.model_dump()["research_follow_up"]
    assert f"Unresolved {node_type}" in str(context)
    assert "entity_resolution_required" in str(context)
    assert "Jane is president." in str(context)
    assert child.request.researcher_instructions == parent.request.researcher_instructions
    for field in (
        "source_mode",
        "urls",
        "model_id",
        "judge_model_id",
        "max_seconds",
        "max_documents",
        "max_cost_usd",
    ):
        assert getattr(child.request, field) == getattr(parent.request, field)
    assert parent.execution_config
    assert (
        child.execution_config.model_dump()["models"]
        == parent.execution_config.model_dump()["models"]
    )
    assert (
        child.execution_config and "knowledge_proposal" not in child.execution_config.model_dump()
    )
    assert steward.get(identifier, ingestion_ready=True) == before
    event = store.events(identifier)[-1]
    assert event["role"] == "knowledge_steward"
    assert event["data"]["research_run_id"] == child.run_id
    assert not (tmp_path / "commands").exists()


@pytest.mark.parametrize("disposition", ["reject", "follow_up"])
def test_other_adjudication_gaps_can_request_research(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disposition: str
) -> None:
    store, steward, identifier = prepared_gap(tmp_path, monkeypatch, disposition=disposition)
    assert steward.research_missing_information(identifier).request.output_mode == "preview"
    assert len(store.recent()) == 3


def test_accepted_proposal_cannot_spawn_gap_research(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, steward, identifier = prepared_gap(tmp_path, monkeypatch, disposition="accept")
    with pytest.raises(ValueError, match="No adjudication gaps"):
        steward.research_missing_information(identifier)
    assert len(store.recent()) == 2


def test_gap_objectives_target_the_cited_claim_without_internal_metadata() -> None:
    from nodetrust_orchestration.research_gaps import research_objectives

    findings = [
        {
            "statement": "Jane is president",
            "quote": "Jane",
            "url": "https://a.example",
            "document_version_id": "internal",
        },
        {
            "statement": "Beta bought Gamma",
            "quote": "Beta bought Gamma",
            "url": "https://b.example",
        },
    ]
    goals = research_objectives(
        [
            {
                "reason_codes": ["entity_resolution_required"],
                "evidence_assessment": {"evidence_refs": ["e1"]},
            }
        ],
        findings,
        {0: "e1", 1: "e2"},
    )
    assert goals[0]["findings"] == [
        {key: value for key, value in findings[0].items() if key != "document_version_id"}
    ]
    assert "both parties" in goals[0]["instruction"]


def test_legacy_nested_questions_are_unwrapped_before_search() -> None:
    from nodetrust_orchestration.research_gaps import LEGACY_PREFIX, original_question

    question = "Who runs Example?"
    for _ in range(3):
        question = (
            LEGACY_PREFIX + "\n" + json.dumps({"question": question, "decisions": ["internal"]})
        )
    assert original_question(question) == "Who runs Example?"


@pytest.mark.parametrize(
    "predicate", ["HOLDS_ROLE_AT", "IDENTIFIED_BY", "REGISTERED_AT", "HAS_ACCOUNT", "HAS_PHONE"]
)
def test_extraction_relationships_use_contract_grammar(predicate: str) -> None:
    from jsonschema import Draft202012Validator
    from nodetrust_worker.workbench_ingestion import _ExtractionClaims

    schema = _ExtractionClaims.model_json_schema()["properties"]["claims"]["items"]["properties"][
        "predicate"
    ]
    validator = Draft202012Validator(schema)
    assert validator.is_valid(predicate)
    assert not validator.is_valid("was identified as president in this filing")


def test_revoked_custom_source_blocks_queued_confirmation_but_allows_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from uuid import uuid4

    from nodetrust_contracts import SourceApprovalRequest, SourceRevocationRequest
    from nodetrust_orchestration import atomic_json
    from nodetrust_sources.approvals import SourceApprovals
    from nodetrust_worker.knowledge_commands import process_commands

    commands, receipts = tmp_path / "commands", tmp_path / "receipts"
    commands.mkdir()
    receipts.mkdir()
    monkeypatch.setenv("NODETRUST_WORKBENCH_COMMANDS", str(commands))
    monkeypatch.setenv("NODETRUST_WORKBENCH_RECEIPTS", str(receipts))
    monkeypatch.setenv("NODETRUST_SOURCE_APPROVALS", str(tmp_path / "approvals.json"))
    monkeypatch.setattr("nodetrust_sources.web.check_robots", lambda url: None)
    policies = SourceApprovals(tmp_path / "approvals.json")
    entry = policies.approve(
        SourceApprovalRequest.model_validate(
            {
                "domain": "publisher.example",
                "terms_url": "https://publisher.example/terms",
                "permission_basis": "Written permission",
                "reviewer": "Operator",
                "publisher_domain": "publisher.example",
                "original_publication_confirmed": True,
                "predicates": ["OFFICER_OF"],
                "retention": "project_lifetime",
                "confirmed": True,
                "expires_at": None,
            }
        )
    )
    source = policies.lookup(entry.domain)
    run_id = str(uuid4())
    receipt_path = receipts / (run_id + ".json")
    atomic_json(
        receipt_path,
        {
            "run_id": run_id,
            "status": "prepared",
            "batch_hash": "f" * 64,
            "source_policies": [source],
        },
    )
    policies.revoke(
        entry.policy_id, SourceRevocationRequest(reviewer="Operator", reason="Withdrawn")
    )
    calls = []

    class Port:
        def decide_knowledge_change(self, run_id: str, batch_hash: str, action: str) -> object:
            calls.append(action)
            return {"run_id": run_id, "status": "cancelled"}

    command_id = str(uuid4())
    atomic_json(
        commands / (command_id + ".json"),
        {"run_id": run_id, "batch_hash": "f" * 64, "action": "confirm"},
    )
    process_commands(Port())
    assert calls == []
    assert "revoked" in json.loads(receipt_path.read_text())["error"]
    assert (receipts / "commands" / (command_id + ".json")).exists()
    atomic_json(
        commands / (str(uuid4()) + ".json"),
        {"run_id": run_id, "batch_hash": "f" * 64, "action": "cancel"},
    )
    process_commands(Port())
    assert calls == ["cancel"]
    assert json.loads(receipt_path.read_text())["source_policies"] == [source]


def test_rejected_claimset_receipt_reconciles_and_allows_new_preparation(tmp_path: Path) -> None:
    from uuid import uuid4

    from nodetrust_worker.workbench_connection import record_rejection

    store, steward, identifier = fixture(tmp_path / "workbench")
    digest = steward.get(identifier, ingestion_ready=True).proposal_hash
    first = steward.decide(identifier, proposal_hash=digest, action="prepare", ingestion_ready=True)
    assert first.ingestion_run_id is not None
    store.claim(first.ingestion_run_id)
    claimset_id = str(uuid4())
    store.finish(
        first.ingestion_run_id,
        "running",
        result={"claimset_id": claimset_id, "ingestion_config_hash": "config"},
    )
    address = "sha256:" + "a" * 64
    envelope = tmp_path / "artifacts" / address / "envelope.json"
    envelope.parent.mkdir(parents=True)
    envelope.write_text(
        json.dumps({"protected": {"run_id": first.ingestion_run_id, "claimset_id": claimset_id}})
    )
    record_rejection(tmp_path, "config", address, "payload-schema-invalid")
    receipt = json.loads((tmp_path / "receipts" / (first.ingestion_run_id + ".json")).read_text())
    assert receipt["accepted_facts"] == []
    assert list((tmp_path / "rejections").glob("*.json"))
    assert store.reconcile_ingestion(first.ingestion_run_id, receipt)
    failed = steward.get(identifier, ingestion_ready=True)
    assert failed.status == "failed"
    assert "payload-schema-invalid" in failed.decision
    retry = steward.decide(identifier, proposal_hash=digest, action="prepare", ingestion_ready=True)
    assert retry.ingestion_run_id != first.ingestion_run_id
    duplicate = steward.decide(
        identifier, proposal_hash=digest, action="prepare", ingestion_ready=True
    )
    assert duplicate.ingestion_run_id == retry.ingestion_run_id


@pytest.mark.parametrize(
    ("code", "advice"),
    [("judge-quota", "session limit"), ("judge-unauthenticated", "Log in to Claude")],
)
def test_judge_access_receipt_gives_specific_advice(tmp_path: Path, code: str, advice: str) -> None:
    from uuid import uuid4

    from nodetrust_worker.workbench_connection import record_rejection

    address = "sha256:" + "a" * 64
    envelope = tmp_path / "artifacts" / address / "envelope.json"
    envelope.parent.mkdir(parents=True)
    envelope.write_text(json.dumps({"protected": {"run_id": str(uuid4()), "claimset_id": str(uuid4())}}))
    record_rejection(tmp_path, "config", address, code)
    receipt = json.loads((tmp_path / "rejections" / ("a" * 64 + ".json")).read_text())
    assert receipt["failure_stage"] == "adjudication"
    assert advice in receipt["error"]
    assert receipt["accepted_facts"] == []


@given(
    retained=st.sets(st.uuids().map(str), min_size=1, max_size=8),
    cited=st.lists(st.uuids().map(str), max_size=10),
)
def test_citation_check_accepts_exactly_retained_nonempty_ids(
    retained: set[str], cited: list[str]
) -> None:
    from nodetrust_worker.workbench_ingestion import _invalid_evidence_ids

    invalid = _invalid_evidence_ids([{"evidence_ids": cited}], retained)
    assert (not invalid) == (bool(cited) and set(cited) <= retained)


@pytest.mark.parametrize(
    ("quote", "claimed", "expected"),
    [
        ("CEO since January 2023.", "2023-01-01", None),
        ("CEO since 2023.", "2023-01-01", None),
        ("CEO since March 31, 2026.", "2026-03-31", "2026-03-31"),
        ("CEO since 1 January 2023.", "2023-01-01", "2023-01-01"),
        ("CEO effective 2023-01-01.", "2023-01-01", "2023-01-01"),
        ("Appointed March 31, 2026.", "2026-03-03", None),
        # Regression: El Corte Inglés's chair date was present in Spanish but dropped.
        ("Cristina Álvarez es desde este jueves, 15 de enero de 2026, presidenta de El Corte Inglés.", "2026-01-15", "2026-01-15"),
        ("Cristina Álvarez es presidenta desde enero de 2026.", "2026-01-01", None),
    ],
)
def test_producer_never_invents_calendar_precision(
    quote: str, claimed: str, expected: str | None
) -> None:
    from nodetrust_worker.workbench_ingestion import _normalize_claim_dates

    claim: dict[str, Any] = {"valid_from": claimed, "valid_to": None, "date_unknown_reason": None}
    _normalize_claim_dates(claim, [quote])
    assert claim["valid_from"] == expected
    assert claim["date_unknown_reason"] == ("source_ambiguous" if expected is None else None)


@given(year=st.integers(min_value=1900, max_value=2099), month=st.integers(min_value=1, max_value=12))
def test_a_spanish_month_without_a_day_never_becomes_the_first(year: int, month: int) -> None:
    from nodetrust_worker.workbench_ingestion import _SPANISH_MONTHS, _normalize_claim_dates

    claim: dict[str, Any] = {"valid_from": f"{year}-{month:02d}-01", "date_unknown_reason": None}
    _normalize_claim_dates(claim, [f"Nombrada en {_SPANISH_MONTHS[month]} de {year}."])
    assert claim["valid_from"] is None
    assert claim["date_unknown_reason"] == "source_ambiguous"


@pytest.mark.parametrize("qualifiers", [None, {"role_title": "Chief Executive Officer"}])
@pytest.mark.parametrize("invalid_mode", ["never", "first", "both"])
def test_producer_publishes_a_verifier_valid_unknown_date_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qualifiers: dict[str, str] | None,
    invalid_mode: str,
) -> None:
    import hashlib
    from uuid import uuid4

    from nodetrust_orchestration import ArtifactMailbox, validate_claimset_payload
    from nodetrust_orchestration.knowledge import retained_documents
    from nodetrust_worker.workbench_ingestion import publish_claims

    store, _, identifier = fixture(tmp_path)
    run = store.get(identifier)
    documents = retained_documents(store, identifier)
    retained = documents["https://official.example"]
    quote = "Jane Doe is Chief Executive Officer of Example Corporation."
    retained.update(text=quote, raw_text=quote)
    source_id = str(uuid4())
    retained["source"] = {"source_id": source_id}
    digest = "sha256:" + hashlib.sha256(quote.encode()).hexdigest()
    retained["document"].update(
        document_id=str(uuid4()),
        content_digest=digest,
        blob_ref="blob:" + digest,
        byte_size=len(quote.encode()),
        charset="utf-8",
        media_type="text/plain",
        parser_version="fixture-1",
        valid_from=None,
        valid_to=None,
        valid_from_unknown_reason="Not stated",
        recorded_from="2026-09-19T12:00:00Z",
        recorded_to=None,
        integrity={
            "algorithm": "sha-256",
            "verified_at": "2026-09-19T12:00:00Z",
            "verified_content_digest": digest,
            "verifier_id": "fixture-verifier",
        },
        document_version_id=str(uuid4()),
        source_id=source_id,
        published_at_unknown_reason="Not stated",
        retrieval_context={
            "request_id": str(uuid4()),
            "request_digest": "sha256:" + "a" * 64,
            "mode": "live",
            "world_clock_as_of": "2026-09-19T12:00:00Z",
            "locator": "https://official.example",
            "adapter_id": "web-fetch",
            "adapter_version": "1.0.0",
            "ingress_port": "Source",
        },
    )
    config = {
        "config_hash": "a" * 64,
        "model_assignments": [
            {"role": "extractor", "provider": "a", "model": "extract"},
            {"role": "judge", "provider": "b", "model": "judge"},
        ],
    }
    mailbox_path = tmp_path / "producer-handoff"
    monkeypatch.setattr(
        "nodetrust_worker.workbench_ingestion.ingestion_settings", lambda: (config, mailbox_path)
    )

    calls = 0

    class Models:
        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            context, _ = json.JSONDecoder().raw_decode(prompt.split("\n", 1)[1])
            return {
                "claims": [
                    {
                        "subject_ref": {
                            "kind": "mention",
                            "entity_id": None,
                            "mention_text": "Jane Doe",
                        },
                        "object_ref": {
                            "kind": "mention",
                            "entity_id": None,
                            "mention_text": "Example Corporation",
                        },
                        "predicate": "OFFICER_OF",
                        "qualifiers": qualifiers,
                        "valid_from": None,
                        "valid_to": None,
                        "date_unknown_reason": None,
                        "evidence_ids": ["missing-evidence" if invalid_mode == "both" or (invalid_mode == "first" and calls == 1) else context["evidence"][0]["evidence_id"]],
                        "fact_or_inference": "fact",
                    }
                ]
            }

    def publish() -> None:
        publish_claims(
            run,
            {"findings": [{"url": retained["url"], "quote": quote}]},
            documents,
            Models(),
            {"provider": "a", "model": "extract"},
            {"provider": "b", "model": "judge"},
        )

    if invalid_mode == "both":
        with pytest.raises(ValueError, match="outside the retained set after one repair attempt"):
            publish()
        assert calls == 2
        assert not mailbox_path.exists()
        return
    publish()
    mailbox = ArtifactMailbox(mailbox_path, max_artifact_bytes=16 * 1024 * 1024)
    lease = mailbox.claim_next(target_actor="claimset-signer", owner_id="test-signer")
    assert lease is not None
    payload = json.loads(mailbox.read_payload(lease, owner_id="test-signer"))
    validate_claimset_payload(payload, expected_config_hash="a" * 64)
    assert payload["claims"][0]["date_unknown_reason"] == "not_disclosed"
    assert payload["claims"][0]["qualifiers"] == (qualifiers or {})
    assert calls == (2 if invalid_mode == "first" else 1)


@pytest.mark.parametrize(("prepared_status", "action", "ended"), [
    ("prepared", "cancel", "cancelled"),
    # Undo then prepare is how a wrongly linked, committed batch is corrected.
    ("committed", "undo", "undone"),
])
def test_a_cancelled_or_undone_batch_can_be_prepared_again_without_new_research(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prepared_status: str, action: str, ended: str
) -> None:
    from nodetrust_orchestration import atomic_json
    from nodetrust_worker.knowledge_commands import process_commands

    commands, receipts = tmp_path / "operator-commands", tmp_path / "receipts"
    monkeypatch.setenv("NODETRUST_WORKBENCH_COMMANDS", str(commands))
    monkeypatch.setenv("NODETRUST_WORKBENCH_RECEIPTS", str(receipts))
    store, steward, identifier = fixture(tmp_path)
    digest = steward.get(identifier, ingestion_ready=True).proposal_hash
    first = steward.decide(identifier, proposal_hash=digest, action="prepare", ingestion_ready=True)
    child_id = str(first.ingestion_run_id)
    store.claim(child_id)
    store.finish(child_id, "running", result={"claimset_id": "c", "ingestion_config_hash": "h"})
    receipts.mkdir()
    receipt = {
        "run_id": child_id, "claimset_id": "c", "ingestion_config_hash": "h",
        "batch_hash": "f" * 64, "status": prepared_status, "expires_at": "2099-01-01T00:00:00Z",
        "changes": [], "decisions": [], "follow_up_count": 0, "accepted_facts": [],
        "graph_status": "not_applicable",
    }
    atomic_json(receipts / (child_id + ".json"), receipt)

    class Committer:
        def decide_knowledge_change(self, run_id: str, batch_hash: str, action: str) -> object:
            receipt["status"] = ended
            return dict(receipt)

    steward.decide(identifier, proposal_hash=digest, action=action, ingestion_ready=True, batch_hash="f" * 64)
    process_commands(Committer())
    assert steward.get(identifier, ingestion_ready=True).status == ended

    again = steward.decide(identifier, proposal_hash=digest, action="prepare", ingestion_ready=True)
    assert again.status == "queued"
    assert again.ingestion_run_id not in (None, child_id)
    # Same retained evidence, no new search: the new preparation reads the reviewed snapshot.
    new_run = store.get(str(again.ingestion_run_id))
    assert new_run.request.output_mode == "ingest"
    assert new_run.request.parent_run_id == identifier
    assert "command" not in json.loads((store.directory(identifier) / "proposal.json").read_text())


def test_claims_outside_an_approved_sources_scope_are_left_out_before_signing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nodetrust_orchestration.knowledge import retained_documents
    from nodetrust_worker.workbench_ingestion import publish_claims

    store, _, identifier = fixture(tmp_path)
    documents = retained_documents(store, identifier)
    retained = documents["https://official.example"]
    retained["source"] = {
        "source_id": "s1",
        "source_key": "custom-web-s1",
        "predicate_authority": [{"predicate": "OFFICER_OF", "authority": "corroborating"}],
    }
    retained["document"].update(source_id="s1", retrieval_context={}, published_at_unknown_reason="Unknown")
    report = {"findings": [{"url": retained["url"], "quote": "Jane is president."}]}
    config = {
        "config_hash": "config",
        "model_assignments": [
            {"role": "extractor", "provider": "a", "model": "extract"},
            {"role": "judge", "provider": "b", "model": "judge"},
        ],
    }
    monkeypatch.setattr(
        "nodetrust_worker.workbench_ingestion.ingestion_settings", lambda: (config, tmp_path / "mailbox")
    )
    prompts: list[dict[str, Any]] = []

    class Models:
        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            context = json.loads(prompt.split("\n", 1)[1])
            prompts.append(context)
            evidence_id = context["evidence"][0]["evidence_id"]
            mention = {"kind": "mention", "entity_id": None, "mention_id": None, "script": None}
            return {
                "claims": [
                    {
                        "subject_ref": {**mention, "mention_text": "Jane Roe"},
                        "predicate": "LEASED_TO",  # invented; not something the approval allows
                        "object_ref": {**mention, "mention_text": "Official Example SA"},
                        "qualifiers": {},
                        "valid_from": None,
                        "valid_to": None,
                        "date_unknown_reason": "not_disclosed",
                        "fact_or_inference": "fact",
                        "evidence_ids": [evidence_id],
                    }
                ]
            }

    # The only claim is out of scope, so nothing reaches the signer and the reason is explicit.
    with pytest.raises(ValueError, match="no supported entity relationships"):
        publish_claims(
            store.get(identifier),
            report,
            documents,
            Models(),
            {"provider": "a", "model": "extract"},
            {"provider": "b", "model": "judge"},
        )
    assert prompts[0]["allowed_relationship_identifiers"] == ["OFFICER_OF"]
    assert not (tmp_path / "mailbox").exists()


@pytest.mark.parametrize(
    ("qualifiers", "missing", "reference"),
    [
        # The cited passage identifies the transaction when the extractor named no reference.
        ({"transaction_status": "completed"}, [], "evidence-1"),
        ({"transaction_status": "signed", "transaction_reference": "deal-7"}, [], "deal-7"),
        # A status only the source can state stays unknown, and the claim cannot be recorded.
        ({}, ["transaction_status"], "evidence-1"),
    ],
)
def test_required_transaction_qualifiers_are_settled_before_signing(
    qualifiers: dict[str, str], missing: list[str], reference: str
) -> None:
    from nodetrust_worker.workbench_ingestion import _missing_qualifiers

    claim: dict[str, Any] = {"predicate": "ACQUIRED", "qualifiers": dict(qualifiers), "evidence_ids": ["evidence-1"]}
    assert _missing_qualifiers(claim) == missing
    assert claim["qualifiers"]["transaction_reference"] == reference


def test_a_relationship_without_required_qualifiers_is_unchanged() -> None:
    from nodetrust_worker.workbench_ingestion import _missing_qualifiers

    claim = {"predicate": "OFFICER_OF", "qualifiers": {}, "evidence_ids": ["evidence-1"]}
    assert _missing_qualifiers(claim) == []
    assert claim["qualifiers"] == {}


def test_transaction_amount_keeps_explicit_stake_investment() -> None:
    from nodetrust_worker.workbench_ingestion import _normalize_transaction_amount

    claim = {"predicate": "SOLD_ASSET_TO", "qualifiers": {"amount": 340000000, "currency": "USD"}}
    _normalize_transaction_amount(
        claim,
        ["Stonepeak has agreed to invest $340 million to acquire a 46.3 percent stake from Repsol."],
    )
    assert claim["qualifiers"] == {"amount": 340000000, "currency": "USD"}


def test_masdar_portfolio_valuation_is_not_stake_consideration() -> None:
    """The live Repsol–Masdar quote values the whole portfolio, not Masdar's 49.99% stake."""
    from nodetrust_worker.workbench_ingestion import _normalize_transaction_amount

    claim = {"predicate": "SOLD_ASSET_TO", "qualifiers": {"amount": 849000000, "currency": "EUR"}}
    _normalize_transaction_amount(
        claim,
        [
            "Repsol and Abu Dhabi Future Energy Company – Masdar have signed an agreement "
            "for Masdar to acquire a 49.99% stake in a renewable energy portfolio in Spain. "
            "The transaction values the portfolio at €849 million."
        ],
    )
    assert claim["qualifiers"] == {
        "amount": None,
        "currency": None,
        "amount_unknown_reason": "consideration_not_disclosed",
    }


@given(amount=st.integers(min_value=1, max_value=10**15), currency=st.sampled_from(["EUR", "USD"]))
def test_valuation_only_never_becomes_transaction_consideration(amount: int, currency: str) -> None:
    from nodetrust_worker.workbench_ingestion import _normalize_transaction_amount

    claim: dict[str, Any] = {"predicate": "ACQUIRED", "qualifiers": {"amount": amount, "currency": currency}}
    _normalize_transaction_amount(claim, ["The transaction values the portfolio at €849 million."])
    assert claim["qualifiers"]["amount"] is None
    assert claim["qualifiers"]["currency"] is None
    assert claim["qualifiers"]["amount_unknown_reason"] == "consideration_not_disclosed"


def test_company_acquisition_without_asset_wording_is_preserved() -> None:
    from nodetrust_worker.workbench_ingestion import _asset_purchase_is_not_company_acquisition

    assert not _asset_purchase_is_not_company_acquisition(
        {"predicate": "ACQUIRED"}, ["El Corte Inglés compró Galerías Preciados."]
    )


def test_galerias_preciados_asset_purchase_is_not_company_acquisition() -> None:
    """The live El País quote names Galerías Preciados as seller of assets, not acquired company."""
    from nodetrust_worker.workbench_ingestion import _asset_purchase_is_not_company_acquisition

    assert _asset_purchase_is_not_company_acquisition(
        {"predicate": "ACQUIRED"},
        [
            "El Corte Inglés firmará hoy la compra de los activos de Galerías Preciados "
            "por un total de 30.000 millones de pesetas"
        ],
    )


@given(verb=st.sampled_from(["compra", "adquisición"]), article=st.sampled_from(["los ", "las ", ""]))
def test_asset_purchase_wording_never_proves_company_acquisition(verb: str, article: str) -> None:
    from nodetrust_worker.workbench_ingestion import _asset_purchase_is_not_company_acquisition

    assert _asset_purchase_is_not_company_acquisition(
        {"predicate": "ACQUIRED"}, [f"la {verb} de {article}activos de Galerías Preciados"]
    )


def test_non_transaction_citations_are_unchanged() -> None:
    from nodetrust_worker.workbench_ingestion import _transaction_citations

    claim = {
        "predicate": "OFFICER_OF",
        "subject_ref": {"mention_text": "Jane Doe"},
        "object_ref": {"mention_text": "Example SA"},
    }
    assert _transaction_citations(claim, ["a", "b"], {}) == ["a", "b"]


def test_repsol_deal_uses_party_naming_quote_not_valuation_or_closing_context() -> None:
    """The live Stonepeak preparation cited three snippets; only the first names both parties."""
    from nodetrust_worker.workbench_ingestion import _transaction_citations

    claim = {
        "predicate": "SOLD_ASSET_TO",
        "subject_ref": {"mention_text": "Repsol"},
        "object_ref": {"mention_text": "Stonepeak"},
    }
    evidence = {
        "deal": {"quoted_text": "Stonepeak has agreed to invest $340 million for a stake from Repsol."},
        "value": {"quoted_text": "The transaction values the portfolio at $735 million."},
        "closing": {"quoted_text": "The transaction is expected to close in the third quarter."},
    }
    assert _transaction_citations(claim, list(evidence), evidence) == ["deal"]


@given(
    context=st.lists(st.text(alphabet="abc 123", min_size=1), min_size=0, max_size=10),
)
def test_transaction_context_without_both_parties_cannot_expand_citations(context: list[str]) -> None:
    from nodetrust_worker.workbench_ingestion import _transaction_citations

    claim = {
        "predicate": "ACQUIRED",
        "subject_ref": {"mention_text": "Repsol"},
        "object_ref": {"mention_text": "Masdar"},
    }
    evidence = {"deal": {"quoted_text": "Repsol signed an agreement with Masdar."}}
    evidence.update({str(index): {"quoted_text": quote} for index, quote in enumerate(context)})
    assert _transaction_citations(claim, list(evidence), evidence) == ["deal"]


def test_current_ownership_statement_remains_eligible() -> None:
    from nodetrust_worker.workbench_ingestion import _disclaimed_current_ownership

    assert not _disclaimed_current_ownership(
        {"predicate": "OWNS"}, ["The filing confirms Foundation A owns 37% of Company B."]
    )


def test_el_corte_ingles_2018_percentages_are_not_current_ownership() -> None:
    """The live Modaes finding expressly warned its 2018 stakes might not hold in 2026."""
    from nodetrust_worker.workbench_ingestion import _disclaimed_current_ownership

    statement = (
        "Modaes atribuye a la Fundación Ramón Areces el 37,39% de El Corte Inglés, "
        "a Cartera de Valores IASA el 22,18%, a Corporación Ceslar el 9% y a Cartera Mancor "
        "el 7%. La fuente está fechada el 15 de junio de 2018, por lo que no demuestra "
        "que esos porcentajes sigan vigentes en 2026."
    )
    assert _disclaimed_current_ownership({"predicate": "OWNS"}, [statement])


@given(
    denial=st.sampled_from(["no demuestra", "no confirma", "does not show", "does not confirm"]),
    currency=st.sampled_from(["vigentes", "current", "still"]),
)
def test_express_staleness_warning_blocks_undated_ownership(denial: str, currency: str) -> None:
    from nodetrust_worker.workbench_ingestion import _disclaimed_current_ownership

    assert _disclaimed_current_ownership(
        {"predicate": "OWNS"}, [f"The 2018 shares {denial} the percentages are {currency} today."]
    )
