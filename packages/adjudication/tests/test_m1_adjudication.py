"""BEH-003 and BEH-006 adjudication boundary behavior."""

from __future__ import annotations

import ast
import importlib
import importlib.util
import inspect
import uuid
from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import date
from enum import Enum
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast, runtime_checkable

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

REPO_ROOT = Path(__file__).resolve().parents[3]
PACKAGE_ROOT = REPO_ROOT / "packages" / "adjudication"
SOURCE_PACKAGE = PACKAGE_ROOT / "src" / "nodetrust_adjudication"

CLAIMSET_ID = "10000000-0000-4000-8000-000000000001"
RUN_ID = "20000000-0000-4000-8000-000000000002"
CLAIM_ID = "30000000-0000-4000-8000-000000000003"
FACT_ID = "40000000-0000-4000-8000-000000000004"
SUBJECT_ID = "50000000-0000-4000-8000-000000000005"
OBJECT_ID = "60000000-0000-4000-8000-000000000006"
CONFIG_HASH = "7" * 64
DECIDED_AT = "2026-09-08T12:00:00Z"
AS_OF = "2026-09-08"
EXTRACTOR_PROVIDER = "extractor-vendor"
JUDGE_PROVIDER = "independent-judge-vendor"
SHARED_MODEL_ID = "shared-model-name"
POLICY_VERSION = "m1-evidence-policy-v1"

REQUIRED_EXPORTS = frozenset({"Adjudicator", "EvidencePolicy"})
AGGREGATE_KEYS = frozenset(
    {
        "decision_event",
        "judged_evidence",
        "fact_projections",
        "follow_up_tasks",
        "absence_observations",
    }
)
PROPOSAL_ONLY_FIELDS = frozenset(
    {
        "source_id",
        "retrieval_context",
        "fetched_at",
        "published_at",
        "published_at_unknown_reason",
        "extractor_provider",
        "extractor_model",
        "extractor_version",
        "prompt_version",
        "offset_coordinate_system",
        "offset_interval",
    }
)
JUDGED_EVIDENCE_FIELDS = frozenset(
    {
        "evidence_id",
        "document_version_id",
        "start_offset",
        "end_offset",
        "quoted_text",
        "entailment",
        "independence_group",
        "source_authority_rank",
    }
)
FORBIDDEN_AGGREGATE_FIELDS = frozenset(
    {
        "connection",
        "database",
        "db_handle",
        "fetch",
        "human_review",
        "human_review_queue",
        "network_client",
        "raw_document",
        "review_case",
        "search",
        "source_adapter",
    }
)
FORBIDDEN_IMPORT_ROOTS = frozenset(
    {
        "aiohttp",
        "anthropic",
        "asyncpg",
        "httpx",
        "litellm",
        "nodetrust_sources",
        "nodetrust_storage",
        "openai",
        "psycopg",
        "requests",
        "socket",
        "sqlalchemy",
        "subprocess",
        "urllib",
    }
)

JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject = dict[str, JsonValue]


@runtime_checkable
class _ModelDump(Protocol):
    def model_dump(self, *, mode: str) -> dict[str, object]: ...


class _Adjudicator(Protocol):
    def adjudicate(
        self,
        verified_claimset: Mapping[str, object],
        *,
        evidence_contexts: Mapping[str, Mapping[str, object]],
        decided_at: str,
        existing_fact: Mapping[str, object] | None = None,
        change_signal: Mapping[str, object] | None = None,
    ) -> object: ...


class _AdjudicatorType(Protocol):
    def __call__(
        self,
        *,
        judge: object,
        commit_port: object,
        policy: object,
    ) -> _Adjudicator: ...


class _PolicyType(Protocol):
    def __call__(
        self,
        *,
        policy_version: str,
        minimum_creation_independence_groups: int,
        authoritative_source_rank_max: int,
        max_follow_up_tasks: int,
        allowed_follow_up_sources: Sequence[str],
        follow_up_budget: Mapping[str, int | float],
    ) -> object: ...


def _module_state() -> tuple[ModuleType | None, BaseException | None]:
    try:
        spec = importlib.util.find_spec("nodetrust_adjudication")
    except BaseException as error:  # pragma: no cover - only a broken package reaches this.
        return None, error
    if spec is None:
        return None, None
    try:
        return importlib.import_module("nodetrust_adjudication"), None
    except BaseException as error:  # pragma: no cover - exercised after GREEN exists.
        return None, error


def _require_export(name: str) -> object:
    module, error = _module_state()
    if module is None:
        reason = "package absent" if error is None else f"package import failed: {error!r}"
        pytest.skip(f"dependent adjudication behavior awaits public surface ({reason})")
    candidate = getattr(module, name, None)
    if candidate is None:
        pytest.skip(f"dependent adjudication behavior awaits public export {name}")
    return candidate


def _adjudicator_type() -> _AdjudicatorType:
    return cast(_AdjudicatorType, _require_export("Adjudicator"))


def _policy_type() -> _PolicyType:
    return cast(_PolicyType, _require_export("EvidencePolicy"))


def _record(value: object) -> dict[str, object]:
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    if isinstance(value, _ModelDump):
        return value.model_dump(mode="json")
    if is_dataclass(value) and not isinstance(value, type):
        return cast(dict[str, object], asdict(value))
    raise AssertionError("expected a closed boundary record")


def _record_sequence(value: object) -> list[dict[str, object]]:
    assert isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))
    return [_record(item) for item in value]


def _walk_keys(value: object) -> set[str]:
    if isinstance(value, Mapping):
        object_keys = {str(key) for key in value}
        for child in value.values():
            object_keys.update(_walk_keys(child))
        return object_keys
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        sequence_keys: set[str] = set()
        for child in value:
            sequence_keys.update(_walk_keys(child))
        return sequence_keys
    return set()


def _error_code(error: Exception) -> str:
    value = getattr(error, "code", getattr(error, "reason", None))
    assert value is not None, "typed contract failure must expose code or reason"
    if isinstance(value, Enum):
        value = value.value
    assert isinstance(value, str) and value.strip()
    return value.casefold().replace("_", "-")


def _expect_contract_failure(
    call: object,
    *reason_fragments: str,
) -> Exception:
    assert callable(call)
    with pytest.raises(Exception) as caught:
        call()
    error = caught.value
    assert type(error) not in {Exception, RuntimeError, TypeError, ValueError}
    reason = _error_code(error)
    assert any(fragment in reason for fragment in reason_fragments), (
        f"expected one of {reason_fragments!r} in contract failure {reason!r}"
    )
    return error


def _stable_uuid(namespace: str, index: int) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://nodetrust.local/{namespace}/{index}"))


def _proposal(
    index: int,
    *,
    source_id: str | None = None,
    quoted_text: str = "Company A controls Company B.",
) -> JsonObject:
    return {
        "evidence_id": _stable_uuid("evidence-proposal", index),
        "document_version_id": _stable_uuid("document-version", index),
        "source_id": source_id or _stable_uuid("source", index),
        "start_offset": 0,
        "end_offset": len(quoted_text),
        "offset_coordinate_system": "unicode_code_point",
        "offset_interval": "half_open",
        "quoted_text": quoted_text,
        "retrieval_context": {
            "request_id": _stable_uuid("request", index),
            "request_digest": f"sha256:{index:064x}",
            "mode": "synthetic",
            "world_clock_as_of": f"{AS_OF}T09:00:00Z",
            "locator": f"synthetic://adjudication/document/{index}",
            "adapter_id": "synthetic",
            "adapter_version": "1.0.0",
            "ingress_port": "Source",
        },
        "fetched_at": f"{AS_OF}T09:00:00Z",
        "published_at": f"{AS_OF}T08:00:00Z",
        "published_at_unknown_reason": None,
        "extractor_provider": EXTRACTOR_PROVIDER,
        "extractor_model": SHARED_MODEL_ID,
        "extractor_version": "extractor-1.0.0",
        "prompt_version": "extract-1.0.0",
    }


def _claim(
    proposals: Sequence[JsonObject],
    *,
    valid_to: str | None = None,
) -> JsonObject:
    return {
        "claim_id": CLAIM_ID,
        "subject_ref": {"kind": "resolved", "entity_id": SUBJECT_ID},
        "predicate": "CONTROLS",
        "object_ref": {"kind": "resolved", "entity_id": OBJECT_ID},
        "valid_from": None,
        "valid_to": valid_to,
        "date_unknown_reason": "not_disclosed",
        "evidence_ids": [cast(str, proposal["evidence_id"]) for proposal in proposals],
        "extractor_provider": EXTRACTOR_PROVIDER,
        "extractor_version": "extractor-1.0.0",
        "extractor_model": SHARED_MODEL_ID,
        "prompt_version": "extract-1.0.0",
        "run_id": RUN_ID,
        "semantic_digest": "8" * 64,
    }


def _verified_claimset(
    proposals: Sequence[JsonObject],
    *,
    claim: JsonObject | None = None,
    signature_verified: bool = True,
    payload_digest_verified: bool = True,
    semantic_digest_verified: bool = True,
) -> dict[str, object]:
    selected_claim = _claim(proposals) if claim is None else claim
    return {
        "payload": {
            "claimset_id": CLAIMSET_ID,
            "run_id": RUN_ID,
            "producer_id": "extractor-1",
            "producer_config_hash": CONFIG_HASH,
            "as_of": AS_OF,
            "claims": [selected_claim],
            "evidence": list(proposals),
            "document_versions": [
                {"document_version_id": proposal["document_version_id"]} for proposal in proposals
            ],
        },
        "signature_verified": signature_verified,
        "payload_digest_verified": payload_digest_verified,
        "semantic_digest_verified": semantic_digest_verified,
    }


def _evidence_contexts(
    proposals: Sequence[JsonObject],
    *,
    origins: Sequence[str] | None = None,
    authority_ranks: Sequence[int] | None = None,
) -> dict[str, Mapping[str, object]]:
    selected_origins = (
        tuple(origins)
        if origins is not None
        else tuple(_stable_uuid("origin", index) for index in range(len(proposals)))
    )
    selected_ranks = (
        tuple(authority_ranks) if authority_ranks is not None else tuple(2 for _ in proposals)
    )
    assert len(selected_origins) == len(proposals)
    assert len(selected_ranks) == len(proposals)
    return {
        cast(str, proposal["evidence_id"]): {
            "origin_id": origin,
            "source_authority_rank": rank,
        }
        for proposal, origin, rank in zip(
            proposals,
            selected_origins,
            selected_ranks,
            strict=True,
        )
    }


@dataclass
class _Judge:
    responses: Mapping[str, Mapping[str, object]]
    provider: str = JUDGE_PROVIDER
    model: str = SHARED_MODEL_ID
    prompt_version: str = "entailment-1.0.0"
    events: list[str] = field(default_factory=list)
    calls: list[tuple[dict[str, object], dict[str, object]]] = field(default_factory=list)

    def judge(
        self,
        *,
        claim: Mapping[str, object],
        proposal: Mapping[str, object],
    ) -> Mapping[str, object]:
        evidence_id = cast(str, proposal["evidence_id"])
        self.events.append(f"judge:{evidence_id}")
        self.calls.append((deepcopy(dict(claim)), deepcopy(dict(proposal))))
        return deepcopy(self.responses[evidence_id])


@dataclass
class _CommitPort:
    events: list[str]
    calls: list[dict[str, object]] = field(default_factory=list)

    def commit(self, aggregate: object) -> None:
        record = _record(aggregate)
        assert set(record) == AGGREGATE_KEYS
        assert FORBIDDEN_AGGREGATE_FIELDS.isdisjoint(_walk_keys(record))
        judged = _record_sequence(record["judged_evidence"])
        judged_by_id = {item["evidence_id"]: item for item in judged}
        facts = _record_sequence(record["fact_projections"])
        for fact in facts:
            evidence_ids = cast(Sequence[object], fact["evidence_ids"])
            assert evidence_ids
            assert all(
                _record(judged_by_id[evidence_id]["entailment"])["verdict"] == "entailed"
                for evidence_id in evidence_ids
            ), "a Fact reached the commit port before entailed judged evidence"
        self.events.append("commit")
        self.calls.append(deepcopy(record))


def _responses(
    proposals: Sequence[JsonObject],
    verdicts: Sequence[str],
) -> dict[str, Mapping[str, object]]:
    assert len(proposals) == len(verdicts)
    return {
        cast(str, proposal["evidence_id"]): {
            "verdict": verdict,
            "judged_against": "original",
        }
        for proposal, verdict in zip(proposals, verdicts, strict=True)
    }


def _policy() -> object:
    return _policy_type()(
        policy_version=POLICY_VERSION,
        minimum_creation_independence_groups=2,
        authoritative_source_rank_max=1,
        max_follow_up_tasks=1,
        allowed_follow_up_sources=("gleif", "approved_web"),
        follow_up_budget={
            "max_tokens_in": 1024,
            "max_tokens_out": 256,
            "max_cost_usd": 0.25,
            "max_tool_calls": 2,
            "max_wall_seconds": 30,
        },
    )


def _run(
    proposals: Sequence[JsonObject],
    verdicts: Sequence[str],
    *,
    origins: Sequence[str] | None = None,
    authority_ranks: Sequence[int] | None = None,
    existing_fact: Mapping[str, object] | None = None,
    change_signal: Mapping[str, object] | None = None,
    judge_provider: str = JUDGE_PROVIDER,
    claim: JsonObject | None = None,
) -> tuple[dict[str, object], _Judge, _CommitPort]:
    judge = _Judge(
        responses=_responses(proposals, verdicts),
        provider=judge_provider,
    )
    commit = _CommitPort(events=judge.events)
    adjudicator = _adjudicator_type()(judge=judge, commit_port=commit, policy=_policy())
    aggregate = _record(
        adjudicator.adjudicate(
            _verified_claimset(proposals, claim=claim),
            evidence_contexts=_evidence_contexts(
                proposals,
                origins=origins,
                authority_ranks=authority_ranks,
            ),
            decided_at=DECIDED_AT,
            existing_fact=existing_fact,
            change_signal=change_signal,
        )
    )
    assert len(commit.calls) == 1
    assert commit.calls[0] == aggregate
    return aggregate, judge, commit


def _decision(aggregate: Mapping[str, object]) -> dict[str, object]:
    return _record(aggregate["decision_event"])


def _assert_common_decision(
    decision: Mapping[str, object],
    *,
    disposition: str,
    assessment_result: str,
) -> None:
    variant_field = {
        "accept": "accepted_fact_refs",
        "follow_up": "follow_up_research_task_refs",
    }.get(disposition)
    expected = {
        "decision_id",
        "claim_id",
        "run_id",
        "config_hash",
        "policy_version",
        "decided_at",
        "disposition",
        "reason_codes",
        "reason_detail",
        "evidence_bar",
        "evidence_assessment",
        "extractor_provider",
        "judge_provider",
    }
    if variant_field is not None:
        expected.add(variant_field)
    assert set(decision) == expected
    assert decision["claim_id"] == CLAIM_ID
    assert decision["run_id"] == RUN_ID
    assert decision["config_hash"] == CONFIG_HASH
    assert decision["policy_version"] == POLICY_VERSION
    assert decision["decided_at"] == DECIDED_AT
    assert decision["disposition"] == disposition
    reason_codes = cast(Sequence[object], decision["reason_codes"])
    assert reason_codes and len(reason_codes) == len(set(reason_codes))
    assert all(isinstance(code, str) and code.strip() for code in reason_codes)
    assert decision["extractor_provider"] == EXTRACTOR_PROVIDER
    assert decision["judge_provider"] == JUDGE_PROVIDER
    assert decision["extractor_provider"] != decision["judge_provider"]
    assessment = _record(decision["evidence_assessment"])
    assert set(assessment) == {"result", "evidence_refs", "independence_groups"}
    assert assessment["result"] == assessment_result
    assert cast(Sequence[object], assessment["evidence_refs"])
    groups = cast(Sequence[object], assessment["independence_groups"])
    assert groups and len(groups) == len(set(groups))


def _assert_judged_evidence(
    aggregate: Mapping[str, object],
    proposals: Sequence[JsonObject],
    verdicts: Sequence[str],
) -> list[dict[str, object]]:
    judged = _record_sequence(aggregate["judged_evidence"])
    assert len(judged) == len(proposals)
    assert [item["evidence_id"] for item in judged] == sorted(
        cast(str, proposal["evidence_id"]) for proposal in proposals
    )
    expected_verdicts = {
        cast(str, proposal["evidence_id"]): verdict
        for proposal, verdict in zip(proposals, verdicts, strict=True)
    }
    for item in judged:
        assert set(item) == JUDGED_EVIDENCE_FIELDS
        assert PROPOSAL_ONLY_FIELDS.isdisjoint(item)
        entailment = _record(item["entailment"])
        assert set(entailment) == {
            "verdict",
            "judge_provider",
            "judge_model",
            "judge_prompt_version",
            "judged_at",
            "judged_against",
        }
        evidence_id = cast(str, item["evidence_id"])
        assert entailment["verdict"] == expected_verdicts[evidence_id]
        assert entailment["judge_provider"] == JUDGE_PROVIDER
        assert entailment["judge_model"] == SHARED_MODEL_ID
        assert entailment["judge_prompt_version"] == "entailment-1.0.0"
        assert entailment["judged_at"] == DECIDED_AT
        assert entailment["judged_against"] == "original"
    return judged


def _existing_fact() -> JsonObject:
    return {
        "fact_id": FACT_ID,
        "version_no": 1,
        "subject_id": SUBJECT_ID,
        "predicate": "CONTROLS",
        "object_id": OBJECT_ID,
        "valid_from": None,
        "valid_to": None,
        "date_unknown_reason": "not_disclosed",
        "recorded_from": "2026-01-01T00:00:00Z",
        "recorded_to": None,
        "status": "accepted",
        "change_op": "create",
        "evidence_ids": [_stable_uuid("historic-evidence", 1)],
        "independence_groups": [_stable_uuid("historic-origin", 1)],
        "confidence": 0.9,
        "last_verified_at": "2026-09-01T00:00:00Z",
        "retirement_evidence_id": None,
        "policy_version": "m1-evidence-policy-v0",
        "extractor_version": "extractor-0.9.0",
        "taxonomy_version": "taxonomy-1.0.0",
        "run_id": RUN_ID,
    }


def test_beh_003_and_beh_006_public_adjudication_surface_exists() -> None:
    """One explicit post-collection RED; dependent behavior skips until T101 exists."""
    module, error = _module_state()
    assert module is not None, (
        "BEH-003/BEH-006 require an import-safe public nodetrust_adjudication surface"
        if error is None
        else f"nodetrust_adjudication import failed offline: {error!r}"
    )
    missing = sorted(name for name in REQUIRED_EXPORTS if getattr(module, name, None) is None)
    assert not missing, f"missing public adjudication exports: {missing}"


def test_fixture_is_a_verified_claimset_of_unjudged_proposals() -> None:
    proposal = _proposal(1)
    verified = _verified_claimset([proposal])
    payload = cast(Mapping[str, object], verified["payload"])
    evidence = cast(Sequence[Mapping[str, object]], payload["evidence"])

    assert verified["signature_verified"] is True
    assert verified["payload_digest_verified"] is True
    assert verified["semantic_digest_verified"] is True
    assert len(evidence) == 1
    assert "entailment" not in evidence[0]
    assert "independence_group" not in evidence[0]
    assert PROPOSAL_ONLY_FIELDS.issubset(evidence[0])


def test_commit_oracle_rejects_a_fact_without_prior_entailed_judged_evidence() -> None:
    commit = _CommitPort(events=[])
    invalid = {
        "decision_event": {},
        "judged_evidence": [],
        "fact_projections": [{"evidence_ids": [_stable_uuid("missing", 1)]}],
        "follow_up_tasks": [],
        "absence_observations": [],
    }

    with pytest.raises(KeyError):
        commit.commit(invalid)
    assert commit.calls == []


def test_two_independent_entailed_origins_accept_and_commit_a_fact() -> None:
    proposals = [_proposal(1), _proposal(2)]
    original = deepcopy(proposals)
    aggregate, judge, _commit = _run(
        proposals,
        ["entailed", "entailed"],
        origins=[_stable_uuid("origin", 1), _stable_uuid("origin", 2)],
        authority_ranks=[2, 2],
        change_signal={"kind": "create"},
    )

    decision = _decision(aggregate)
    _assert_common_decision(decision, disposition="accept", assessment_result="met")
    judged = _assert_judged_evidence(aggregate, proposals, ["entailed", "entailed"])
    facts = _record_sequence(aggregate["fact_projections"])
    assert len(facts) == 1
    fact = facts[0]
    assert fact["status"] == "accepted"
    assert fact["change_op"] == "create"
    assert set(cast(Sequence[object], fact["evidence_ids"])) == {
        item["evidence_id"] for item in judged
    }
    assert set(cast(Sequence[object], fact["independence_groups"])) == {
        item["independence_group"] for item in judged
    }
    assert decision["accepted_fact_refs"] == [fact["fact_id"]]
    assert aggregate["follow_up_tasks"] == []
    assert aggregate["absence_observations"] == []
    assert judge.model == SHARED_MODEL_ID
    assert judge.events[-1] == "commit"
    assert all(event.startswith("judge:") for event in judge.events[:-1])
    assert proposals == original, "adjudication must not mutate signed proposals"


def test_not_entailed_span_is_judged_then_rejected_without_a_fact() -> None:
    proposals = [_proposal(1, quoted_text="The companies announced a marketing agreement.")]
    aggregate, judge, _commit = _run(
        proposals,
        ["not_entailed"],
        change_signal={"kind": "create"},
    )

    decision = _decision(aggregate)
    _assert_common_decision(decision, disposition="reject", assessment_result="not_met")
    judged = _assert_judged_evidence(aggregate, proposals, ["not_entailed"])
    assert _record(judged[0]["entailment"])["verdict"] == "not_entailed"
    assert "unsupported_by_cited_span" in cast(Sequence[object], decision["reason_codes"])
    assert aggregate["fact_projections"] == []
    assert aggregate["follow_up_tasks"] == []
    assert judge.events[-1] == "commit"


def test_conflicting_independent_evidence_abstains_deterministically() -> None:
    proposals = [_proposal(1), _proposal(2)]
    aggregate, _judge, _commit = _run(
        proposals,
        ["entailed", "not_entailed"],
        origins=[_stable_uuid("origin", 1), _stable_uuid("origin", 2)],
        change_signal={"kind": "create"},
    )

    decision = _decision(aggregate)
    _assert_common_decision(decision, disposition="abstain", assessment_result="indeterminate")
    _assert_judged_evidence(aggregate, proposals, ["entailed", "not_entailed"])
    assert "conflicting_independent_evidence" in cast(Sequence[object], decision["reason_codes"])
    assert aggregate["fact_projections"] == []
    assert aggregate["follow_up_tasks"] == []


def test_one_non_authoritative_origin_emits_one_bounded_follow_up() -> None:
    proposals = [_proposal(1)]
    aggregate, _judge, _commit = _run(
        proposals,
        ["entailed"],
        origins=[_stable_uuid("origin", 1)],
        authority_ranks=[2],
        change_signal={"kind": "create"},
    )

    decision = _decision(aggregate)
    _assert_common_decision(decision, disposition="follow_up", assessment_result="insufficient")
    _assert_judged_evidence(aggregate, proposals, ["entailed"])
    assert "insufficient_independent_evidence" in cast(Sequence[object], decision["reason_codes"])
    assert aggregate["fact_projections"] == []
    tasks = _record_sequence(aggregate["follow_up_tasks"])
    assert len(tasks) == 1
    task = tasks[0]
    assert set(task) == {
        "task_id",
        "question",
        "entity_id",
        "predicate_scope",
        "as_of",
        "allowed_sources",
        "freshness_target_days",
        "reason",
        "budget",
        "run_id",
        "seed",
    }
    assert len(cast(str, task["question"])) >= 20
    assert task["entity_id"] == SUBJECT_ID
    assert task["predicate_scope"] == ["CONTROLS"]
    assert task["as_of"] == AS_OF
    assert set(cast(Sequence[object], task["allowed_sources"])) == {
        "gleif",
        "approved_web",
    }
    assert "opensanctions" not in cast(Sequence[object], task["allowed_sources"])
    assert task["reason"] == "targeted_followup"
    budget = _record(task["budget"])
    assert budget == {
        "max_tokens_in": 1024,
        "max_tokens_out": 256,
        "max_cost_usd": 0.25,
        "max_tool_calls": 2,
        "max_wall_seconds": 30,
    }
    assert decision["follow_up_research_task_refs"] == [task["task_id"]]
    assert FORBIDDEN_AGGREGATE_FIELDS.isdisjoint(_walk_keys(aggregate))


def test_syndicated_copies_share_one_independence_group() -> None:
    proposals = [_proposal(index) for index in range(1, 6)]
    shared_origin = _stable_uuid("press-release-origin", 1)
    aggregate, _judge, _commit = _run(
        proposals,
        ["entailed"] * len(proposals),
        origins=[shared_origin] * len(proposals),
        authority_ranks=[2] * len(proposals),
        change_signal={"kind": "create"},
    )

    decision = _decision(aggregate)
    assert decision["disposition"] == "follow_up"
    assessment = _record(decision["evidence_assessment"])
    assert len(cast(Sequence[object], assessment["independence_groups"])) == 1
    judged = _assert_judged_evidence(aggregate, proposals, ["entailed"] * len(proposals))
    assert len({item["independence_group"] for item in judged}) == 1
    assert aggregate["fact_projections"] == []


@settings(max_examples=12, deadline=None)
@given(copy_count=st.integers(min_value=1, max_value=12))
def test_inv_031_more_copies_of_one_origin_never_satisfy_corroboration(
    copy_count: int,
) -> None:
    proposals = [_proposal(index) for index in range(1, copy_count + 1)]
    aggregate, _judge, _commit = _run(
        proposals,
        ["entailed"] * copy_count,
        origins=[_stable_uuid("one-origin", 1)] * copy_count,
        authority_ranks=[2] * copy_count,
        change_signal={"kind": "create"},
    )

    decision = _decision(aggregate)
    assessment = _record(decision["evidence_assessment"])
    assert decision["disposition"] == "follow_up"
    assert assessment["result"] == "insufficient"
    assert len(cast(Sequence[object], assessment["independence_groups"])) == 1
    assert aggregate["fact_projections"] == []


def test_positive_entailed_departure_evidence_can_retire_the_existing_fact() -> None:
    proposal = _proposal(1, quoted_text="Person P stepped down on 2026-06-30.")
    claim = _claim([proposal], valid_to="2026-06-30")
    existing = _existing_fact()
    aggregate, _judge, _commit = _run(
        [proposal],
        ["entailed"],
        origins=[_stable_uuid("official-announcement", 1)],
        authority_ranks=[1],
        existing_fact=existing,
        change_signal={
            "kind": "positive_retirement",
            "fact_id": FACT_ID,
            "valid_to": "2026-06-30",
            "evidence_id": proposal["evidence_id"],
        },
        claim=claim,
    )

    decision = _decision(aggregate)
    _assert_common_decision(decision, disposition="accept", assessment_result="met")
    judged = _assert_judged_evidence(aggregate, [proposal], ["entailed"])
    facts = _record_sequence(aggregate["fact_projections"])
    assert len(facts) == 1
    retired = facts[0]
    assert retired["fact_id"] == FACT_ID
    assert retired["status"] == "retired"
    assert retired["change_op"] == "retire"
    assert retired["valid_to"] == "2026-06-30"
    assert retired["retirement_evidence_id"] == proposal["evidence_id"]
    assert retired["retirement_evidence_id"] in {item["evidence_id"] for item in judged}
    assert _record(judged[0]["entailment"])["verdict"] == "entailed"
    assert aggregate["absence_observations"] == []


@settings(max_examples=12, deadline=None)
@given(proposed_end=st.dates())
def test_inv_020_absence_never_retires_even_when_given_a_proposed_end(
    proposed_end: date,
) -> None:
    proposal = _proposal(1, quoted_text="The current page does not list Person P.")
    existing = _existing_fact()
    aggregate, _judge, _commit = _run(
        [proposal],
        ["entailed"],
        origins=[_stable_uuid("current-page", 1)],
        authority_ranks=[1],
        existing_fact=existing,
        change_signal={
            "kind": "absence_observation",
            "fact_id": FACT_ID,
            "proposed_valid_to": str(proposed_end),
        },
    )

    decision = _decision(aggregate)
    assert decision["disposition"] == "follow_up"
    assert "positive_retirement_evidence_required" in cast(
        Sequence[object], decision["reason_codes"]
    )
    assert aggregate["fact_projections"] == []
    observations = _record_sequence(aggregate["absence_observations"])
    assert len(observations) == 1
    assert observations[0]["fact_id"] == FACT_ID
    assert "valid_to" not in observations[0]
    assert "retirement_evidence_id" not in observations[0]
    assert _existing_fact() == existing
    assert len(_record_sequence(aggregate["follow_up_tasks"])) <= 1


def test_same_provider_is_rejected_before_judge_or_commit_even_with_different_models() -> None:
    proposal = _proposal(1)
    judge = _Judge(
        responses=_responses([proposal], ["entailed"]),
        provider=EXTRACTOR_PROVIDER,
        model="different-model-name",
    )
    commit = _CommitPort(events=judge.events)
    adjudicator = _adjudicator_type()(judge=judge, commit_port=commit, policy=_policy())

    _expect_contract_failure(
        lambda: adjudicator.adjudicate(
            _verified_claimset([proposal]),
            evidence_contexts=_evidence_contexts([proposal]),
            decided_at=DECIDED_AT,
            change_signal={"kind": "create"},
        ),
        "provider",
        "independence",
    )

    assert judge.calls == []
    assert judge.events == []
    assert commit.calls == []


@pytest.mark.parametrize(
    "failed_check",
    ["signature_verified", "payload_digest_verified", "semantic_digest_verified"],
)
def test_unverified_claimset_is_rejected_before_judge_or_commit(failed_check: str) -> None:
    proposal = _proposal(1)
    flags = {
        "signature_verified": True,
        "payload_digest_verified": True,
        "semantic_digest_verified": True,
    }
    flags[failed_check] = False
    judge = _Judge(responses=_responses([proposal], ["entailed"]))
    commit = _CommitPort(events=judge.events)
    adjudicator = _adjudicator_type()(judge=judge, commit_port=commit, policy=_policy())

    _expect_contract_failure(
        lambda: adjudicator.adjudicate(
            _verified_claimset(
                [proposal],
                signature_verified=flags["signature_verified"],
                payload_digest_verified=flags["payload_digest_verified"],
                semantic_digest_verified=flags["semantic_digest_verified"],
            ),
            evidence_contexts=_evidence_contexts([proposal]),
            decided_at=DECIDED_AT,
            change_signal={"kind": "create"},
        ),
        "verified",
        "integrity",
        "claimset",
    )

    assert judge.calls == []
    assert judge.events == []
    assert commit.calls == []


def test_disposition_and_evidence_order_are_stable_when_input_is_reordered() -> None:
    proposals = [_proposal(3), _proposal(1), _proposal(2)]
    origins = {
        cast(str, proposal["evidence_id"]): _stable_uuid("origin", index)
        for index, proposal in enumerate(proposals, start=1)
    }

    def execute(order: Sequence[JsonObject]) -> dict[str, object]:
        aggregate, _judge, _commit = _run(
            order,
            ["entailed"] * len(order),
            origins=[origins[cast(str, proposal["evidence_id"])] for proposal in order],
            authority_ranks=[2] * len(order),
            change_signal={"kind": "create"},
        )
        return aggregate

    first = execute(proposals)
    reordered = execute(tuple(reversed(proposals)))
    first_decision = _decision(first)
    reordered_decision = _decision(reordered)
    for field_name in (
        "disposition",
        "reason_codes",
        "evidence_bar",
        "evidence_assessment",
        "accepted_fact_refs",
    ):
        assert first_decision[field_name] == reordered_decision[field_name]
    assert first["judged_evidence"] == reordered["judged_evidence"]
    assert first["fact_projections"] == reordered["fact_projections"]


def test_no_human_review_fetch_network_or_database_capability_is_exposed() -> None:
    _require_export("Adjudicator")
    module, error = _module_state()
    assert module is not None, f"public package disappeared after discovery: {error!r}"
    adjudicator_type = _adjudicator_type()
    constructor = inspect.signature(adjudicator_type)
    assert {"judge", "commit_port", "policy"}.issubset(constructor.parameters)
    assert FORBIDDEN_AGGREGATE_FIELDS.isdisjoint(constructor.parameters)
    assert "HumanReviewQueue" not in dir(module)
    assert "ReviewCaseQueue" not in dir(module)

    proposal = _proposal(1)
    aggregate, _judge, _commit = _run(
        [proposal],
        ["entailed"],
        origins=[_stable_uuid("origin", 1)],
        authority_ranks=[2],
        change_signal={"kind": "create"},
    )
    assert set(aggregate) == AGGREGATE_KEYS
    assert FORBIDDEN_AGGREGATE_FIELDS.isdisjoint(_walk_keys(aggregate))
    assert all(not callable(value) for value in aggregate.values())


def test_adjudication_source_has_no_direct_fetch_database_or_model_transport_import() -> None:
    if not SOURCE_PACKAGE.is_dir():
        pytest.skip("adjudication package implementation is not present")

    violations: list[str] = []
    for path in sorted(SOURCE_PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            imported: Iterable[str] = ()
            if isinstance(node, ast.Import):
                imported = (alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported = (node.module,)
            for module_name in imported:
                root = module_name.split(".", maxsplit=1)[0]
                if root in FORBIDDEN_IMPORT_ROOTS:
                    line = getattr(node, "lineno", 0)
                    violations.append(f"{path.relative_to(REPO_ROOT)}:{line}: {module_name}")

    assert not violations, "adjudication acquired a forbidden capability:\n" + "\n".join(violations)


@pytest.mark.parametrize("field", ["subject_ref", "object_ref"])
@pytest.mark.parametrize("kind", ["mention", "placeholder"])
@pytest.mark.parametrize(
    "mention",
    [
        "Example Company Ltd",
        "Jane Example",
        "10 Example Street, Unit 2, Madrid, ES",
        "Bank account XXXXX9068",
        "+34 910 000 000",
        "LEI: 549300EXAMPLE",
        "Risk taxonomy: sanctions",
        "ISO 3166-1: ES",
        "Example Corporate Group",
    ],
)
def test_entailed_unresolved_entity_abstains_without_creating_a_fact(
    field: str, kind: str, mention: str
) -> None:
    proposals = [_proposal(1)]
    claim = _claim(proposals)
    claim[field] = {"kind": kind, "mention_text": mention}
    aggregate, judge, commit = _run(proposals, ["entailed"], authority_ranks=[1], claim=claim)
    assert aggregate["fact_projections"] == []
    assert aggregate["follow_up_tasks"] == []
    assert len(judge.calls) == len(commit.calls) == 1
    assert _decision(aggregate)["disposition"] == "abstain"
    assert "entity_resolution_required" in str(aggregate["decision_event"])
