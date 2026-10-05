"""INV-111 acceptance for Committer-side live independent adjudication.

The production composition is driven through its public port factory. External transports,
mailboxes, verification, and storage are recording fakes; the application wiring under test is
real. A storage call before an independent decision is therefore directly observable.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Protocol, cast

import nodetrust_orchestration
import nodetrust_storage
import pytest
from nodetrust_worker import production_ports

_CONFIG = Path(__file__).resolve().parents[3] / "experiments/configs/m1-synthetic.json"
_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
_RUN_ID = "20000000-0000-4000-8000-000000000002"
_CLAIM_ID = "30000000-0000-4000-8000-000000000003"
_EVIDENCE_ID = "40000000-0000-4000-8000-000000000004"


class _CommitPort(Protocol):
    def commit(self, verified_claimset: object) -> object: ...


@dataclass(frozen=True)
class _Config:
    role: str
    mailbox_roots: Mapping[str, Path]
    operational_checkpoint_root: Path
    entity_id: str = "company-under-test"
    as_of: date = date(2026, 9, 10)
    database_url: str | None = "postgresql://nodetrust_committer@postgres/nodetrust"
    signing_key_path: Path | None = None
    signing_key_id: str | None = None
    graph_username: str | None = None
    graph_password: str | None = None
    egress_allowlist: Sequence[str] = ("https://api.mistral.ai/v1",)
    endpoint_allowlists: Mapping[str, tuple[str, ...]] = field(
        default_factory=lambda: {
            "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": ("https://api.mistral.ai/v1",)
        }
    )
    runtime_binding_path: Path | None = None
    run_config_path: Path | None = _CONFIG
    run_config_hash: str | None = _CONFIG_HASH
    model_credential: str | None = "role-local-mistral-key"
    source_routes: Mapping[str, Mapping[str, object]] = field(default_factory=dict)
    world_clock: Mapping[str, object] = field(default_factory=dict)
    retained_blob_root: Path | None = None
    trace_export_path: Path | None = None
    max_source_requests: int = 1


@dataclass
class _Judge:
    events: list[str]
    provider: str = "Mistral"
    model: str = "mistral-small-latest"
    model_version: str = "2026-09-10"
    prompt_version: str = "entailment-1.0.0"
    failure: Exception | None = None
    calls: list[tuple[dict[str, object], dict[str, object]]] = field(default_factory=list)

    def probe(self) -> None:
        return None

    def complete(self, *, role: str, prompt: str, schema: type[object]) -> object:
        del prompt, schema
        assert role == "judge"
        return self._result({}, {})

    def judge(
        self,
        *,
        claim: Mapping[str, object],
        proposal: Mapping[str, object],
    ) -> Mapping[str, object]:
        return self._result(dict(claim), dict(proposal)).output

    def _result(self, claim: dict[str, object], proposal: dict[str, object]) -> _ModelResponse:
        self.events.append("judge")
        self.calls.append((claim, proposal))
        if self.failure is not None:
            raise self.failure
        return _ModelResponse(
            output={
                "verdict": "entailed",
                "judged_against": "original",
                "judge_provider": self.provider,
                "judge_model": self.model,
                "judge_model_version": self.model_version,
            }
        )


@dataclass(frozen=True)
class _ModelResponse:
    output: Mapping[str, object]


@dataclass(frozen=True)
class _VerifiedClaimSet:
    payload: Mapping[str, object]
    signature_verified: bool = True
    payload_digest_verified: bool = True
    semantic_digest_verified: bool = True


@dataclass
class _Database:
    events: list[str]
    commits: list[object] = field(default_factory=list)

    def probe(self) -> None:
        return None

    def commit_claimset(self, aggregate: object) -> Mapping[str, object]:
        self.events.append("storage")
        self.commits.append(aggregate)
        return {"state": "committed"}

    def record_follow_up(self, decision: object, task: object) -> object:
        return {"decision": decision, "task": task}

    def resolve_entity(self, left_id: object, right_id: object, decision: object) -> object:
        return {"left_id": left_id, "right_id": right_id, "decision": decision}

    def retire_fact(self, fact_id: object, evidence: object) -> object:
        return {"fact_id": fact_id, "evidence": evidence}


@dataclass(frozen=True)
class _StepResult:
    actor: str
    state: str
    input_message_type: str | None
    output_message_type: str | None
    failure_codes: tuple[str, ...]
    next_options: tuple[str, ...]


@dataclass
class _DrivingStep:
    committer: _CommitPort
    verified: object
    error: Exception | None = None

    def run_once(self) -> _StepResult:
        try:
            self.committer.commit(self.verified)
        except Exception as error:
            self.error = error
            return _StepResult(
                actor="committer",
                state="partial",
                input_message_type="SignedClaimSetReference",
                output_message_type=None,
                failure_codes=(getattr(error, "code", type(error).__name__),),
                next_options=("retry only after correcting adjudication",),
            )
        return _StepResult(
            actor="committer",
            state="processed",
            input_message_type="SignedClaimSetReference",
            output_message_type=None,
            failure_codes=(),
            next_options=(),
        )


class _JudgeFailure(Exception):
    code = "quota_exhausted"


def _claimset(
    *,
    extractor_provider: str,
    extractor_version: str,
    include_source_records: bool = True,
    source_records: Sequence[Mapping[str, object]] | None = None,
) -> object:
    quoted = "The filing states that Company A controls Company B."
    proposal = {
        "evidence_id": _EVIDENCE_ID,
        "document_version_id": "50000000-0000-4000-8000-000000000005",
        "source_id": "60000000-0000-4000-8000-000000000006",
        "start_offset": 0,
        "end_offset": len(quoted),
        "offset_coordinate_system": "unicode_code_point",
        "offset_interval": "half_open",
        "quoted_text": quoted,
        "retrieval_context": {
            "request_id": "70000000-0000-4000-8000-000000000007",
            "request_digest": f"sha256:{'7' * 64}",
            "mode": "live",
            "world_clock_as_of": "2026-09-10T09:00:00Z",
            "locator": "https://primary.example.test/filing",
            "adapter_id": "web-fetch",
            "adapter_version": "1.0.0",
            "ingress_port": "Source",
        },
        "fetched_at": "2026-09-10T09:00:00Z",
        "published_at": "2026-09-10T08:00:00Z",
        "published_at_unknown_reason": None,
        "extractor_provider": extractor_provider,
        "extractor_model": "subscription-small",
        "extractor_version": extractor_version,
        "prompt_version": "extract-1.0.0",
    }
    claim = {
        "claim_id": _CLAIM_ID,
        "run_id": _RUN_ID,
        "subject_ref": {
            "kind": "resolved",
            "entity_id": "80000000-0000-4000-8000-000000000008",
        },
        "predicate": "CONTROLS",
        "object_ref": {
            "kind": "resolved",
            "entity_id": "90000000-0000-4000-8000-000000000009",
        },
        "qualifiers": {},
        "valid_from": None,
        "valid_to": None,
        "date_unknown_reason": "not_disclosed",
        "fact_or_inference": "fact",
        "evidence_ids": [_EVIDENCE_ID],
        "extractor_provider": extractor_provider,
        "extractor_model": "subscription-small",
        "extractor_version": extractor_version,
        "prompt_version": "extract-1.0.0",
        "semantic_digest": "a" * 64,
    }
    payload = {
        "claimset_id": "10000000-0000-4000-8000-000000000001",
        "run_id": _RUN_ID,
        "producer_id": "extractor",
        "producer_config_hash": _CONFIG_HASH,
        "as_of": "2026-09-10",
        "claims": [claim],
        "evidence": [proposal],
        "document_versions": [{"document_version_id": proposal["document_version_id"]}],
    }
    if include_source_records:
        # The complete Producer payload is authenticated before it crosses into the
        # Committer.  Storage must receive exactly this retained-source lineage,
        # rather than an empty batch component assembled by the Committer.
        payload["source_records"] = [
            dict(record)
            for record in (
                source_records
                if source_records is not None
                else (
                    {
                        "source_id": proposal["source_id"],
                        "source_key": "primary-filing-register",
                        "source_version": 1,
                        "independence": {"independence_group": "publisher:primary.example.test"},
                    },
                )
            )
        ]
    return _VerifiedClaimSet(payload=payload)


def _run_committer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    claimset: object,
    judge: _Judge,
) -> tuple[_Database, _DrivingStep]:
    signed_root = tmp_path / "signed-claimsets"
    checkpoint_root = tmp_path / "checkpoints"
    signed_root.mkdir()
    checkpoint_root.mkdir()
    database = _Database(judge.events)
    driver: _DrivingStep | None = None

    monkeypatch.setattr(
        nodetrust_orchestration,
        "create_routed_artifact_mailbox",
        lambda **configuration: object(),
    )
    monkeypatch.setattr(
        nodetrust_orchestration,
        "create_claimset_verifier",
        lambda **configuration: object(),
    )
    monkeypatch.setattr(
        nodetrust_storage,
        "create_committer_database_port",
        lambda dsn: database,
    )
    monkeypatch.setattr(
        production_ports,
        "create_authenticated_model_composition",
        lambda **configuration: judge,
    )

    def create_step(
        mailbox: object,
        verifier: object,
        committer: _CommitPort,
        *,
        owner_id: str,
    ) -> _DrivingStep:
        nonlocal driver
        del mailbox, verifier, owner_id
        driver = _DrivingStep(committer=committer, verified=claimset)
        return driver

    monkeypatch.setattr(nodetrust_orchestration, "create_committer_role_step", create_step)
    config = _Config(
        role="committer",
        mailbox_roots={"signed-claimset": signed_root},
        operational_checkpoint_root=checkpoint_root,
    )
    ports = production_ports.build_production_ports(config)
    runner = cast(Any, ports["runner"])
    runner.run_once(None)
    assert driver is not None
    return database, driver


def _records(value: object) -> list[Mapping[str, object]]:
    found: list[Mapping[str, object]] = []
    if isinstance(value, Mapping):
        record = cast(Mapping[str, object], value)
        found.append(record)
        for child in record.values():
            found.extend(_records(child))
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for child in value:
            found.extend(_records(child))
    return found


def _decision(committed: object) -> Mapping[str, object]:
    candidates = [
        record
        for record in _records(committed)
        if record.get("claim_id") == _CLAIM_ID and "judge_provider" in record
    ]
    assert len(candidates) == 1, "the storage aggregate must contain one decision for the claim"
    return candidates[0]


def test_model_claim_calls_an_independent_live_judge_before_storage_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    judge = _Judge(events)
    database, driver = _run_committer(
        tmp_path,
        monkeypatch,
        claimset=_claimset(
            extractor_provider="OpenAI",
            extractor_version="codex-prose-extractor-1",
        ),
        judge=judge,
    )

    assert driver.error is None
    assert events == ["judge", "storage"]
    assert len(judge.calls) == 1
    assert len(database.commits) == 1
    decision = _decision(database.commits[0])
    assert cast(Mapping[str, object], decision["evidence_assessment"])["independence_groups"] == [
        "publisher:primary.example.test"
    ]
    assert decision["judge_provider"] == "Mistral"
    assert decision["extractor_provider"] == "OpenAI"
    assert decision["judge_provider"] != decision["extractor_provider"]


def test_provider_collision_fails_before_judge_or_storage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    judge = _Judge(events)
    database, driver = _run_committer(
        tmp_path,
        monkeypatch,
        claimset=_claimset(
            extractor_provider="mIsTrAl",
            extractor_version="prose-extractor-1",
        ),
        judge=judge,
    )

    assert driver.error is not None
    assert judge.calls == []
    assert events == []
    assert database.commits == []


def test_judge_failure_commits_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    judge = _Judge(events, failure=_JudgeFailure("subscription quota exhausted"))
    database, driver = _run_committer(
        tmp_path,
        monkeypatch,
        claimset=_claimset(
            extractor_provider="Anthropic",
            extractor_version="claude-prose-extractor-1",
        ),
        judge=judge,
    )

    assert driver.error is not None
    assert len(judge.calls) == 1
    assert events == ["judge"]
    assert database.commits == []


def test_deterministic_authoritative_claim_records_its_explicit_no_judge_bar(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    judge = _Judge(events, failure=AssertionError("deterministic claims need no judge"))
    database, driver = _run_committer(
        tmp_path,
        monkeypatch,
        claimset=_claimset(
            extractor_provider="deterministic",
            extractor_version="gleif-json-pointer-v1",
        ),
        judge=judge,
    )

    assert driver.error is None
    assert judge.calls == []
    assert events == ["storage"]
    assert len(database.commits) == 1
    decision = _decision(database.commits[0])
    assert decision["judge_provider"] is None
    assert "single_authoritative" in {
        decision.get("bar"),
        decision.get("evidence_bar"),
    }


def test_authenticated_claimset_source_lineage_is_required_and_preserved_in_commit_batch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CTR-023 lineage has to close from each evidence span before storage sees it."""
    missing_root = tmp_path / "missing"
    missing_root.mkdir()
    missing_events: list[str] = []
    missing_database, missing_driver = _run_committer(
        missing_root,
        monkeypatch,
        claimset=_claimset(
            extractor_provider="deterministic",
            extractor_version="gleif-json-pointer-v1",
            include_source_records=False,
        ),
        judge=_Judge(missing_events),
    )

    assert missing_driver.error is not None
    assert missing_database.commits == []

    source_record = {
        "source_id": "60000000-0000-4000-8000-000000000006",
        "source_key": "primary-filing-register",
        "source_version": 1,
    }
    lined_root = tmp_path / "lined"
    lined_root.mkdir()
    lined_events: list[str] = []
    lined_database, lined_driver = _run_committer(
        lined_root,
        monkeypatch,
        claimset=_claimset(
            extractor_provider="deterministic",
            extractor_version="gleif-json-pointer-v1",
            source_records=(source_record,),
        ),
        judge=_Judge(lined_events),
    )

    assert lined_driver.error is None
    assert len(lined_database.commits) == 1
    committed = cast(Mapping[str, object], lined_database.commits[0])
    assert committed["source_records"] == [source_record]


def test_source_candidate_binding_preserves_signed_claim_and_judge_input() -> None:
    verified = cast(
        _VerifiedClaimSet, _claimset(extractor_provider="OpenAI", extractor_version="workbench-1")
    )
    payload = cast(dict[str, Any], verified.payload)
    claim = payload["claims"][0]
    claim.update(
        predicate="OFFICER_OF",
        subject_ref={"kind": "mention", "entity_id": None, "mention_text": "Jane Doe"},
        object_ref={"kind": "mention", "entity_id": None, "mention_text": "Example Corporation"},
        qualifiers={"role_title": "Chief Executive Officer"},
    )
    quote = "Jane Doe is Chief Executive Officer of Example Corporation."
    payload["evidence"][0].update(quoted_text=quote, end_offset=len(quote))
    events: list[str] = []
    judge = _Judge(events)
    batches: list[dict[str, Any]] = []

    class Sink:
        def commit_batch(self, batch: object) -> Mapping[str, object]:
            events.append("storage")
            batches.append(cast(dict[str, Any], batch))
            return {"status": "prepared"}

    production_ports._AdjudicatingCommitPort(judge=judge, commit_port=Sink()).commit(verified)
    assert events == ["judge", "storage"]
    assert judge.calls[0][0]["subject_ref"] == claim["subject_ref"]
    assert claim["subject_ref"]["kind"] == "mention"
    committed = batches[0]
    assert [entity["type"] for entity in committed["entity_projections"]] == ["Person", "Company"]
    assert all(
        entity["identity_state"] == "candidate" for entity in committed["entity_projections"]
    )
    assert (
        committed["fact_projections"][0]["subject_id"]
        == committed["entity_projections"][0]["entity_id"]
    )


def test_long_lived_committer_scopes_judge_limits_to_each_run_and_retains_retry_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from uuid import uuid4

    monkeypatch.delenv("NODETRUST_WORKBENCH_RECEIPTS", raising=False)
    judges: list[_Judge] = []

    def factory() -> _Judge:
        judge = _Judge([])
        judges.append(judge)
        return judge

    class Sink:
        failed = False

        def commit_batch(self, batch: object) -> Mapping[str, object]:
            if not self.failed:
                self.failed = True
                raise RuntimeError("temporary database interruption")
            return {"status": "prepared"}

    port = production_ports._AdjudicatingCommitPort(
        judge=_Judge([]), commit_port=Sink(), judge_factory=factory
    )
    first = _claimset(extractor_provider="OpenAI", extractor_version="test-extractor")
    with pytest.raises(RuntimeError, match="temporary database interruption"):
        port.commit(first)
    port.commit(first)
    assert len(judges) == 1
    assert len(judges[0].calls) == 2  # Retry consumes the same run's model allowance.
    for _ in range(12):
        verified = cast(
            _VerifiedClaimSet,
            _claimset(extractor_provider="OpenAI", extractor_version="test-extractor"),
        )
        payload = cast(dict[str, Any], verified.payload)
        payload["run_id"] = str(uuid4())
        for claim in payload["claims"]:
            claim["run_id"] = payload["run_id"]
        port.commit(verified)
    assert len(judges) == 13
    assert all(len(judge.calls) == 1 for judge in judges[1:])
