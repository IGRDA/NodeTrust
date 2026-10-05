"""Automated evidence adjudication after the signed ClaimSet boundary."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Final, Protocol, cast
from uuid import UUID, uuid5

from nodetrust_resolution import bind_source_mentions

from .errors import AdjudicationError
from .policy import EvidencePolicy

_DECISION_NAMESPACE: Final = UUID("636d280e-0868-5af6-8a4b-a8e527255e6a")
_FACT_NAMESPACE: Final = UUID("3df35e77-5a61-5e32-8f7c-3015fef62c23")
_FOLLOW_UP_NAMESPACE: Final = UUID("db433d22-580e-54ba-831d-7cb9493587ae")
_OBSERVATION_NAMESPACE: Final = UUID("770c4183-2762-53ae-b4d9-11d141b631be")
_VERDICTS: Final = frozenset({"entailed", "not_entailed", "partially_entailed"})


class JudgePort(Protocol):
    provider: str
    model: str
    prompt_version: str

    def judge(
        self,
        *,
        claim: Mapping[str, object],
        proposal: Mapping[str, object],
    ) -> Mapping[str, object]: ...


class CommitPort(Protocol):
    def commit(self, aggregate: object) -> None: ...


@dataclass(frozen=True, slots=True)
class _PreparedProposal:
    evidence_id: str
    proposal: dict[str, object]
    independence_group: str
    authority_rank: int


class Adjudicator:
    """Judge evidence, apply the asymmetric evidence bars, and commit one aggregate."""

    def __init__(
        self,
        *,
        judge: JudgePort,
        commit_port: CommitPort,
        policy: EvidencePolicy,
    ) -> None:
        if not callable(getattr(judge, "judge", None)):
            raise TypeError("judge must implement the judge port")
        if not callable(getattr(commit_port, "commit", None)):
            raise TypeError("commit_port must implement the commit port")
        if not isinstance(policy, EvidencePolicy):
            raise TypeError("policy must be an EvidencePolicy")
        self._judge = judge
        self._commit_port = commit_port
        self._policy = policy

    def adjudicate(
        self,
        verified_claimset: Mapping[str, object] | object,
        *,
        evidence_contexts: Mapping[str, Mapping[str, object]],
        decided_at: str,
        existing_fact: Mapping[str, object] | None = None,
        change_signal: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        """Return and atomically submit the complete deterministic commit aggregate."""
        verified = _verified_record(verified_claimset)
        for flag in (
            "signature_verified",
            "payload_digest_verified",
            "semantic_digest_verified",
        ):
            if verified.get(flag) is not True:
                raise AdjudicationError("claimset-integrity-not-verified")

        payload = _mapping(verified.get("payload"), "claimset-payload-invalid")
        claims = _mapping_sequence(payload.get("claims"), "claimset-claims-invalid")
        if len(claims) != 1:
            raise AdjudicationError("claimset-must-contain-one-claim")
        claim = claims[0]
        claim_id = _nonblank(claim.get("claim_id"), "claim-id-invalid")
        run_id = _nonblank(claim.get("run_id", payload.get("run_id")), "run-id-invalid")
        extractor_provider = _nonblank(
            claim.get("extractor_provider"),
            "extractor-provider-invalid",
        )
        judge_provider = _nonblank(
            getattr(self._judge, "provider", None),
            "judge-provider-invalid",
        )
        if extractor_provider.casefold() == judge_provider.casefold():
            raise AdjudicationError("judge-provider-independence-violation")

        judge_model = _nonblank(getattr(self._judge, "model", None), "judge-model-invalid")
        judge_prompt = _nonblank(
            getattr(self._judge, "prompt_version", None),
            "judge-prompt-version-invalid",
        )
        timestamp = _nonblank(decided_at, "decided-at-invalid")
        config_hash = _nonblank(payload.get("producer_config_hash"), "config-hash-invalid")
        as_of = _nonblank(payload.get("as_of"), "as-of-invalid")

        prepared = _prepare_proposals(payload, claim, evidence_contexts)
        if not prepared:
            raise AdjudicationError("claim-has-no-evidence")

        judged: list[dict[str, object]] = []
        for item in prepared:
            response = self._judge.judge(
                claim=deepcopy(claim),
                proposal=deepcopy(item.proposal),
            )
            response_record = _mapping(response, "judge-response-invalid")
            verdict = _nonblank(response_record.get("verdict"), "judge-verdict-invalid")
            if verdict not in _VERDICTS:
                raise AdjudicationError("judge-verdict-invalid")
            judged_against = _nonblank(
                response_record.get("judged_against"),
                "judge-target-invalid",
            )
            judged.append(
                {
                    "evidence_id": item.evidence_id,
                    "document_version_id": _nonblank(
                        item.proposal.get("document_version_id"),
                        "document-version-id-invalid",
                    ),
                    "start_offset": _integer(
                        item.proposal.get("start_offset"),
                        "evidence-offset-invalid",
                        minimum=0,
                    ),
                    "end_offset": _integer(
                        item.proposal.get("end_offset"),
                        "evidence-offset-invalid",
                        minimum=1,
                    ),
                    "quoted_text": _nonblank(
                        item.proposal.get("quoted_text"),
                        "evidence-quote-invalid",
                    ),
                    "entailment": {
                        "verdict": verdict,
                        "judge_provider": judge_provider,
                        "judge_model": judge_model,
                        "judge_prompt_version": judge_prompt,
                        "judged_at": timestamp,
                        "judged_against": judged_against,
                    },
                    "independence_group": item.independence_group,
                    "source_authority_rank": item.authority_rank,
                }
            )

        operation = _operation(change_signal, existing_fact)
        decision_claim = claim
        entity_projections: list[dict[str, object]] = []
        if operation == "create" and self._policy.allow_source_scoped_candidates:
            binding = bind_source_mentions(claim, judged)
            if binding is not None:
                decision_claim, entity_projections = binding
        outcome = self._decide(
            operation=operation,
            claim=decision_claim,
            payload=payload,
            judged=judged,
            decided_at=timestamp,
            as_of=as_of,
            existing_fact=existing_fact,
            change_signal=change_signal,
        )
        decision = _decision_event(
            claim_id=claim_id,
            run_id=run_id,
            config_hash=config_hash,
            policy=self._policy,
            decided_at=timestamp,
            extractor_provider=extractor_provider,
            judge_provider=judge_provider,
            evidence_refs=[cast(str, item["evidence_id"]) for item in judged],
            independence_groups=[cast(str, item["independence_group"]) for item in judged],
            outcome=outcome,
        )
        aggregate: dict[str, object] = {
            "decision_event": decision,
            "judged_evidence": judged,
            "fact_projections": outcome.fact_projections,
            "follow_up_tasks": outcome.follow_up_tasks,
            "absence_observations": outcome.absence_observations,
        }
        if outcome.fact_projections and entity_projections:
            aggregate["entity_projections"] = entity_projections
        self._commit_port.commit(aggregate)
        return aggregate

    def _decide(
        self,
        *,
        operation: str,
        claim: Mapping[str, object],
        payload: Mapping[str, object],
        judged: Sequence[Mapping[str, object]],
        decided_at: str,
        as_of: str,
        existing_fact: Mapping[str, object] | None,
        change_signal: Mapping[str, object] | None,
    ) -> _Outcome:
        entailed = [item for item in judged if _verdict(item) == "entailed"]
        not_entailed = [item for item in judged if _verdict(item) == "not_entailed"]
        entailed_groups = {cast(str, item["independence_group"]) for item in entailed}
        negative_groups = {cast(str, item["independence_group"]) for item in not_entailed}
        authoritative = any(
            cast(int, item["source_authority_rank"]) <= self._policy.authoritative_source_rank_max
            for item in entailed
        )

        if operation == "absence_observation":
            task = self._follow_up_task(claim, payload, as_of, "positive retirement evidence")
            observation = _absence_observation(claim, judged, decided_at, change_signal)
            return _Outcome.follow_up(
                reason="positive_retirement_evidence_required",
                evidence_bar="retire:positive_evidence_only",
                tasks=[task],
                observations=[observation],
            )

        if operation == "positive_retirement":
            signal_evidence = None if change_signal is None else change_signal.get("evidence_id")
            positive = [
                item
                for item in entailed
                if item.get("evidence_id") == signal_evidence
                and cast(int, item["source_authority_rank"])
                <= self._policy.authoritative_source_rank_max
            ]
            if existing_fact is not None and positive:
                fact = _retired_fact(
                    existing_fact,
                    claim,
                    positive,
                    decided_at,
                    self._policy.policy_version,
                    change_signal,
                )
                return _Outcome.accept(
                    reason="positive_retirement_evidence",
                    evidence_bar="retire:positive_authoritative_evidence",
                    fact=fact,
                )
            task = self._follow_up_task(claim, payload, as_of, "positive retirement evidence")
            return _Outcome.follow_up(
                reason="positive_retirement_evidence_required",
                evidence_bar="retire:positive_evidence_only",
                tasks=[task],
            )

        if entailed_groups and negative_groups and entailed_groups != negative_groups:
            return _Outcome.abstain(
                reason="conflicting_independent_evidence",
                evidence_bar=f"{operation}:independence_aware",
            )

        if not entailed:
            return _Outcome.reject(
                reason="unsupported_by_cited_span",
                evidence_bar=f"{operation}:entailed_span_required",
            )

        if operation == "maintain" and existing_fact is not None:
            return _Outcome.accept_reference(
                reason="maintenance_reverified",
                evidence_bar="maintain:one_entailed_span",
                fact_id=_nonblank(existing_fact.get("fact_id"), "fact-id-invalid"),
            )

        if any(
            _mapping(claim.get(field), "entity-ref-invalid").get("kind")
            in {"mention", "placeholder"}
            for field in ("subject_ref", "object_ref")
        ):
            return _Outcome.abstain(
                reason="entity_resolution_required",
                evidence_bar="create:resolved_entities_required",
            )

        if (
            authoritative
            or len(entailed_groups) >= self._policy.minimum_creation_independence_groups
        ):
            fact = _created_fact(
                claim,
                entailed,
                decided_at,
                self._policy.policy_version,
            )
            return _Outcome.accept(
                reason="creation_evidence_bar_met",
                evidence_bar="create:authoritative_or_independently_corroborated",
                fact=fact,
            )

        task = self._follow_up_task(claim, payload, as_of, "independent corroborating evidence")
        return _Outcome.follow_up(
            reason="insufficient_independent_evidence",
            evidence_bar="create:authoritative_or_independently_corroborated",
            tasks=[task],
        )

    def _follow_up_task(
        self,
        claim: Mapping[str, object],
        payload: Mapping[str, object],
        as_of: str,
        target: str,
    ) -> dict[str, object]:
        claim_id = _nonblank(claim.get("claim_id"), "claim-id-invalid")
        run_id = _nonblank(claim.get("run_id", payload.get("run_id")), "run-id-invalid")
        predicate = _nonblank(claim.get("predicate"), "predicate-invalid")
        subject_id = _resolved_entity_id(claim.get("subject_ref"), "subject-ref-invalid")
        identity = _canonical(
            {
                "as_of": as_of,
                "claim_id": claim_id,
                "policy_version": self._policy.policy_version,
                "target": target,
            }
        )
        task_id = str(uuid5(_FOLLOW_UP_NAMESPACE, identity))
        seed = int(hashlib.sha256(identity.encode("utf-8")).hexdigest()[:15], 16)
        return {
            "task_id": task_id,
            "question": f"Find {target} for claim {claim_id}.",
            "entity_id": subject_id,
            "predicate_scope": [predicate],
            "as_of": as_of,
            "allowed_sources": list(self._policy.allowed_follow_up_sources),
            "freshness_target_days": None,
            "reason": "targeted_followup",
            "budget": self._policy.budget_record(),
            "run_id": run_id,
            "seed": seed,
        }


@dataclass(frozen=True, slots=True)
class _Outcome:
    disposition: str
    assessment: str
    reason: str
    evidence_bar: str
    fact_projections: list[dict[str, object]]
    follow_up_tasks: list[dict[str, object]]
    absence_observations: list[dict[str, object]]
    accepted_fact_refs: list[str]

    @classmethod
    def accept(cls, *, reason: str, evidence_bar: str, fact: dict[str, object]) -> _Outcome:
        return cls(
            "accept", "met", reason, evidence_bar, [fact], [], [], [cast(str, fact["fact_id"])]
        )

    @classmethod
    def accept_reference(cls, *, reason: str, evidence_bar: str, fact_id: str) -> _Outcome:
        return cls("accept", "met", reason, evidence_bar, [], [], [], [fact_id])

    @classmethod
    def reject(cls, *, reason: str, evidence_bar: str) -> _Outcome:
        return cls("reject", "not_met", reason, evidence_bar, [], [], [], [])

    @classmethod
    def abstain(cls, *, reason: str, evidence_bar: str) -> _Outcome:
        return cls("abstain", "indeterminate", reason, evidence_bar, [], [], [], [])

    @classmethod
    def follow_up(
        cls,
        *,
        reason: str,
        evidence_bar: str,
        tasks: list[dict[str, object]],
        observations: list[dict[str, object]] | None = None,
    ) -> _Outcome:
        return cls(
            "follow_up",
            "insufficient",
            reason,
            evidence_bar,
            [],
            tasks,
            [] if observations is None else observations,
            [],
        )


def _decision_event(
    *,
    claim_id: str,
    run_id: str,
    config_hash: str,
    policy: EvidencePolicy,
    decided_at: str,
    extractor_provider: str,
    judge_provider: str,
    evidence_refs: Sequence[str],
    independence_groups: Sequence[str],
    outcome: _Outcome,
) -> dict[str, object]:
    refs = sorted(set(evidence_refs))
    groups = sorted(set(independence_groups))
    identity = _canonical(
        {
            "claim_id": claim_id,
            "decided_at": decided_at,
            "disposition": outcome.disposition,
            "policy_version": policy.policy_version,
            "run_id": run_id,
        }
    )
    decision: dict[str, object] = {
        "decision_id": str(uuid5(_DECISION_NAMESPACE, identity)),
        "claim_id": claim_id,
        "run_id": run_id,
        "config_hash": config_hash,
        "policy_version": policy.policy_version,
        "decided_at": decided_at,
        "disposition": outcome.disposition,
        "reason_codes": [outcome.reason],
        "reason_detail": outcome.reason.replace("_", " "),
        "evidence_bar": outcome.evidence_bar,
        "evidence_assessment": {
            "result": outcome.assessment,
            "evidence_refs": refs,
            "independence_groups": groups,
        },
        "extractor_provider": extractor_provider,
        "judge_provider": judge_provider,
    }
    if outcome.disposition == "accept":
        decision["accepted_fact_refs"] = outcome.accepted_fact_refs
    elif outcome.disposition == "follow_up":
        decision["follow_up_research_task_refs"] = [
            cast(str, task["task_id"]) for task in outcome.follow_up_tasks
        ]
    return decision


def _prepare_proposals(
    payload: Mapping[str, object],
    claim: Mapping[str, object],
    contexts: Mapping[str, Mapping[str, object]],
) -> list[_PreparedProposal]:
    proposals = _mapping_sequence(payload.get("evidence"), "claimset-evidence-invalid")
    by_id: dict[str, dict[str, object]] = {}
    for proposal in proposals:
        evidence_id = _nonblank(proposal.get("evidence_id"), "evidence-id-invalid")
        if evidence_id in by_id:
            raise AdjudicationError("duplicate-evidence-id")
        by_id[evidence_id] = proposal
    raw_refs = _string_sequence(claim.get("evidence_ids"), "claim-evidence-refs-invalid")
    if not raw_refs or len(raw_refs) != len(set(raw_refs)):
        raise AdjudicationError("claim-evidence-refs-invalid")
    prepared: list[_PreparedProposal] = []
    for evidence_id in sorted(raw_refs):
        selected_proposal = by_id.get(evidence_id)
        if selected_proposal is None:
            raise AdjudicationError("claim-evidence-reference-missing")
        context = contexts.get(evidence_id)
        if context is None:
            raise AdjudicationError("evidence-context-missing")
        origin = _nonblank(context.get("origin_id"), "independence-group-invalid")
        rank = _integer(context.get("source_authority_rank"), "source-authority-rank-invalid", 1)
        prepared.append(_PreparedProposal(evidence_id, selected_proposal, origin, rank))
    return prepared


def _created_fact(
    claim: Mapping[str, object],
    entailed: Sequence[Mapping[str, object]],
    decided_at: str,
    policy_version: str,
) -> dict[str, object]:
    subject_id = _resolved_entity_id(claim.get("subject_ref"), "subject-ref-invalid")
    object_id = _resolved_entity_id(claim.get("object_ref"), "object-ref-invalid")
    predicate = _nonblank(claim.get("predicate"), "predicate-invalid")
    identity = _canonical(
        {"object_id": object_id, "predicate": predicate, "subject_id": subject_id}
    )
    evidence_ids = sorted(cast(str, item["evidence_id"]) for item in entailed)
    groups = sorted({cast(str, item["independence_group"]) for item in entailed})
    fact: dict[str, object] = {
        "fact_id": str(uuid5(_FACT_NAMESPACE, identity)),
        "version_no": 1,
        "subject_id": subject_id,
        "predicate": predicate,
        "object_id": object_id,
        "valid_from": claim.get("valid_from"),
        "valid_to": claim.get("valid_to"),
        "date_unknown_reason": claim.get("date_unknown_reason"),
        "recorded_from": decided_at,
        "recorded_to": None,
        "status": "accepted",
        "change_op": "create",
        "evidence_ids": evidence_ids,
        "independence_groups": groups,
        "confidence": min(1.0, 0.5 + 0.25 * len(groups)),
        "last_verified_at": decided_at,
        "retirement_evidence_id": None,
        "policy_version": policy_version,
        "extractor_version": _nonblank(claim.get("extractor_version"), "extractor-version-invalid"),
        "taxonomy_version": str(claim.get("taxonomy_version", "taxonomy-1.0.0")),
        "run_id": claim.get("run_id"),
    }
    qualifiers = claim.get("qualifiers")
    if isinstance(qualifiers, Mapping):
        fact["qualifiers"] = deepcopy(dict(qualifiers))
    return fact


def _retired_fact(
    existing: Mapping[str, object],
    claim: Mapping[str, object],
    positive: Sequence[Mapping[str, object]],
    decided_at: str,
    policy_version: str,
    signal: Mapping[str, object] | None,
) -> dict[str, object]:
    fact = deepcopy(dict(existing))
    current_version = _integer(fact.get("version_no"), "fact-version-invalid", 1)
    evidence_ids = sorted(cast(str, item["evidence_id"]) for item in positive)
    groups = sorted({cast(str, item["independence_group"]) for item in positive})
    signal_record = {} if signal is None else signal
    fact.update(
        {
            "version_no": current_version + 1,
            "valid_to": signal_record.get("valid_to", claim.get("valid_to")),
            "recorded_from": decided_at,
            "recorded_to": None,
            "status": "retired",
            "change_op": "retire",
            "evidence_ids": evidence_ids,
            "independence_groups": groups,
            "confidence": 1.0,
            "last_verified_at": decided_at,
            "retirement_evidence_id": evidence_ids[0],
            "policy_version": policy_version,
            "extractor_version": _nonblank(
                claim.get("extractor_version"), "extractor-version-invalid"
            ),
            "run_id": claim.get("run_id"),
        }
    )
    return fact


def _absence_observation(
    claim: Mapping[str, object],
    judged: Sequence[Mapping[str, object]],
    decided_at: str,
    signal: Mapping[str, object] | None,
) -> dict[str, object]:
    fact_id = _nonblank(None if signal is None else signal.get("fact_id"), "fact-id-invalid")
    identity = _canonical({"claim_id": claim.get("claim_id"), "fact_id": fact_id, "at": decided_at})
    return {
        "observation_id": str(uuid5(_OBSERVATION_NAMESPACE, identity)),
        "fact_id": fact_id,
        "claim_id": _nonblank(claim.get("claim_id"), "claim-id-invalid"),
        "observed_at": decided_at,
        "kind": "absence",
        "evidence_ids": sorted(cast(str, item["evidence_id"]) for item in judged),
    }


def _operation(
    signal: Mapping[str, object] | None,
    existing: Mapping[str, object] | None,
) -> str:
    if signal is None:
        return "maintain" if existing is not None else "create"
    kind = signal.get("kind")
    if kind not in {"create", "maintain", "positive_retirement", "absence_observation"}:
        raise AdjudicationError("change-signal-kind-invalid")
    return cast(str, kind)


def _verdict(item: Mapping[str, object]) -> str:
    entailment = _mapping(item.get("entailment"), "entailment-invalid")
    return _nonblank(entailment.get("verdict"), "judge-verdict-invalid")


def _verified_record(value: object) -> dict[str, object]:
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    required = (
        "payload",
        "signature_verified",
        "payload_digest_verified",
        "semantic_digest_verified",
    )
    if all(hasattr(value, field) for field in required):
        return {field: getattr(value, field) for field in required}
    raise AdjudicationError("verified-claimset-invalid")


def _mapping(value: object, code: str) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise AdjudicationError(code)
    return {str(key): item for key, item in value.items()}


def _mapping_sequence(value: object, code: str) -> list[dict[str, object]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise AdjudicationError(code)
    return [_mapping(item, code) for item in value]


def _string_sequence(value: object, code: str) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise AdjudicationError(code)
    return [_nonblank(item, code) for item in value]


def _nonblank(value: object, code: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AdjudicationError(code)
    return value


def _integer(value: object, code: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise AdjudicationError(code)
    return value


def _resolved_entity_id(value: object, code: str) -> str:
    record = _mapping(value, code)
    if record.get("kind") != "resolved":
        raise AdjudicationError(code)
    return _nonblank(record.get("entity_id"), code)


def _canonical(value: Mapping[str, object]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
