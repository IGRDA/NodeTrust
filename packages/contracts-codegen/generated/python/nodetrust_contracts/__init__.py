"""Generated from contracts/schema. Do not edit by hand."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, RootModel


class Alias(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    alias_id: UUID
    alias_type: Literal['legal_name', 'trade_name', 'former_name', 'abbreviation', 'transliteration', 'local_language']
    entity_id: UUID
    evidence_id: UUID
    language: str | None = Field(default=None)
    script: str
    text: str = Field(min_length=1)
    translit_key: str | None = Field(default=None)
    translit_ruleset_version: str | None = Field(default=None)
    valid_from: date | None = Field(default=None)
    valid_to: date | None = Field(default=None)

class BrainPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    summary: str = Field(min_length=1, max_length=2000)
    tasks: list[BrainPlanTasksItems] = Field(min_length=1, max_length=3)

class BrainPlanTasksItems(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    purpose: str = Field(min_length=1, max_length=1000)
    question: str = Field(min_length=1, max_length=4000)

class CitationChain(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    as_of: datetime
    assertion: CitationChainAssertion
    belief_as_of: datetime
    chain_digest: str
    citation_chain_id: UUID
    claim: CitationChainClaim
    decision: CitationChainDecision
    document_versions: list[CitationChainDocumentVersion] = Field(min_length=1, max_length=1024)
    evidence_spans: list[CitationChainEvidenceSpan] = Field(min_length=1, max_length=1024)
    fact: CitationChainFact
    run: CitationChainRun
    schema_version: Literal['1.0.0']
    sources: list[CitationChainSource] = Field(min_length=1, max_length=1024)

class CitationChainAssertion(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    assertion_id: UUID
    fact_id: UUID
    fact_version_no: int
    rendering: str
    text: str

class CitationChainClaim(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    claim_id: UUID
    evidence_ids: list[UUID]
    run_id: UUID
    semantic_digest: str

class CitationChainDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    claim_id: UUID
    decided_at: datetime
    decision_id: UUID
    disposition: Literal['accept']
    fact_id: UUID
    fact_version_no: int
    run_id: UUID

class CitationChainDocumentVersion(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    blob_ref: str = Field(pattern='^blob:sha256:[0-9a-f]{64}$')
    content_digest: str
    document_version_id: UUID
    fetched_at: datetime
    published_at: datetime | None
    published_at_unknown_reason: str | None
    source_id: UUID

class CitationChainEvidenceSpan(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    content_trust: Literal['untrusted_source_text']
    document_version_id: UUID
    end_offset: int = Field(ge=1, le=67108864)
    evidence_id: UUID
    offset_coordinate_system: Literal['unicode_code_point']
    offset_interval: Literal['half_open']
    quoted_text: str
    start_offset: int = Field(ge=0, le=67108864)
    verdict: Literal['entailed']

class CitationChainFact(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    date_unknown_reason: str | None
    decision_id: UUID
    evidence_ids: list[UUID]
    fact_id: UUID
    recorded_from: datetime
    recorded_to: datetime | None
    run_id: UUID
    valid_from: date | None
    valid_to: date | None
    version_no: int

class CitationChainRun(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    config_hash: str
    run_envelope_digest: str
    run_id: UUID
    state: Literal['completed']
    world_clock_as_of: datetime

class CitationChainSource(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    name: str
    producer_use: Literal['evidence']
    source_id: UUID
    source_key: str = Field(min_length=1, max_length=128, pattern='^(?!opensanctions$)(?!open-sanctions$)[a-z0-9]+(?:-[a-z0-9]+)*$')
    source_version: int

class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    claim_id: UUID
    date_unknown_reason: Literal[None, 'not_disclosed', 'source_ambiguous']
    evidence_ids: list[UUID] = Field(min_length=1)
    extractor_model: str = Field(min_length=1)
    extractor_provider: str = Field(min_length=1)
    extractor_version: str = Field(min_length=1)
    fact_or_inference: Literal['fact', 'inference'] | None = Field(default=None)
    object_ref: ClaimEntityRef
    predicate: str = Field(min_length=1)
    prompt_version: str | None = Field(default=None)
    qualifiers: FactQualifiers | None = Field(default=None)
    run_id: UUID
    semantic_digest: str = Field(pattern='^[0-9a-f]{64}$')
    subject_ref: ClaimEntityRef
    valid_from: date | None
    valid_to: date | None = Field(default=None)

class ClaimEntityRef(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    entity_id: UUID | None = Field(default=None)
    kind: Literal['resolved', 'mention', 'placeholder']
    mention_id: UUID | None = Field(default=None)
    mention_text: str | None = Field(default=None)
    script: str | None = Field(default=None)

class ClaimSet(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    envelope: ClaimSetEnvelope
    payload: ClaimSetPayload

class ClaimSetDocumentVersionReference(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    document_version_id: UUID

class ClaimSetEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    protected: ClaimSetProtected
    signature: str = Field(min_length=86, max_length=86, pattern='^[A-Za-z0-9_-]{85}[AQgw]$')

class ClaimSetPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    as_of: date
    claims: list[Claim] = Field(max_length=10000)
    claimset_id: UUID
    document_versions: list[ClaimSetDocumentVersionReference | DocumentVersion] = Field(max_length=10000)
    evidence: list[EvidenceSpanProposal] = Field(max_length=20000)
    producer_config_hash: str = Field(pattern='^[0-9a-f]{64}$')
    producer_id: str = Field(min_length=1, max_length=128, pattern='\\S')
    run_id: UUID
    source_records: list[ClaimSetSourceRecordLineage] | None = Field(default=None, max_length=1024)

class ClaimSetProtected(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    artifact_type: Literal['nodetrust.claimset']
    canonicalization: Literal['RFC8785']
    claimset_id: UUID
    digest_algorithm: Literal['sha-256']
    key_id: str = Field(min_length=1, max_length=128, pattern='\\S')
    payload_digest: str = Field(pattern='^sha256:[0-9a-f]{64}$')
    payload_size: int = Field(ge=2, le=16777216)
    recorded_from: datetime
    run_id: UUID
    schema_version: Literal[1]
    semantic_digest: str = Field(pattern='^[0-9a-f]{64}$')
    semantic_projection_version: Literal[1]
    signature_algorithm: Literal['Ed25519']

class ClaimSetSourceRecordLineage(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    source_id: UUID

class ConsoleDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    language: Literal['sql', 'cypher']
    model_id: str = Field(min_length=1)
    question: str = Field(min_length=1, max_length=10000)

class ConsoleQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    language: Literal['sql', 'cypher']
    limit: int = Field(ge=1, le=1000)
    query: str = Field(min_length=1, max_length=20000)

class ConsoleResult(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    columns: list[str]
    elapsed_ms: int | float
    rows: list[ConsoleResultRowsItems]
    store: str
    truncated: bool

class ConsoleResultRowsItems(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

class CountryRiskPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    created_at: datetime | None = Field(default=None)
    ratings: list[CountryRiskPolicyRatingsItems] = Field(max_length=249)
    revision: int = Field(ge=1)

class CountryRiskPolicyRatingsItems(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    country_code: str = Field(pattern='^[A-Z]{2}$')
    level: Literal['yellow', 'red', 'unrated']
    reason: str = Field(min_length=1, max_length=1000)

class DayPlanOrResult(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    actors: list[DayPlanOrResultActor] = Field(min_length=1, max_length=10000)
    budget: DayPlanOrResultBudget
    config_hash: str = Field(min_length=64, max_length=64, pattern='^[0-9a-f]{64}$')
    day_plan_id: UUID
    day_result_id: UUID | None = Field(default=None)
    document_type: Literal['DAY_PLAN', 'DAY_RESULT']
    plan_date: date
    run_id: UUID
    schema_version: Literal['1.0.0']
    semaphores: DayPlanOrResultSemaphores
    status: DayPlanOrResultStatus
    tasks: list[DayPlanOrResultTaskReference] = Field(min_length=1, max_length=10000)
    world_clock: WorldClock

class DayPlanOrResultActor(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    actor_id: UUID
    actor_type: Literal['entity']
    aggregate_id: UUID
    max_in_flight: Literal[1]

class DayPlanOrResultAllocatedBudget(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    cost_microusd: int
    model_requests: int
    source_requests: int
    tokens: int
    wall_seconds: int

class DayPlanOrResultBudget(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    allocated: DayPlanOrResultAllocatedBudget
    consumed: DayPlanOrResultUsedBudget
    remaining: DayPlanOrResultUsedBudget

class DayPlanOrResultNextOption(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    action: Literal['schedule_follow_up', 'resume_from_retained_inputs']
    detail: str = Field(min_length=1, max_length=8192, pattern='\\S')

class DayPlanOrResultReason(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    category: Literal['budget_exhausted', 'process_failure']
    detail: str = Field(min_length=1, max_length=8192, pattern='\\S')
    retryable: bool

class DayPlanOrResultRecoveryCheckpointReference(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    checkpoint_id: UUID
    verification_state: Literal['pending', 'verified']

class DayPlanOrResultSemaphores(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    global_research: int = Field(ge=1, le=10000)
    model_calls: int = Field(ge=1, le=10000)
    per_aggregate: Literal[1]
    per_source: list[DayPlanOrResultSourceSemaphore] = Field(min_length=1, max_length=10000)

class DayPlanOrResultSourceSemaphore(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    max_concurrency: int = Field(ge=1, le=10000)
    source_key: str

class DayPlanOrResultStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    next_options: list[DayPlanOrResultNextOption] = Field(max_length=32)
    reason: None | DayPlanOrResultReason
    recovery_checkpoint: None | DayPlanOrResultRecoveryCheckpointReference
    state: Literal['PLANNED', 'RUNNING', 'PARTIAL', 'INTERRUPTED', 'CHECKPOINTING', 'COMPLETED']

class DayPlanOrResultTaskReference(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    aggregate_id: UUID
    ordinal: int = Field(ge=0, le=9999)
    owner_actor_id: UUID
    task_id: UUID
    task_schema: Literal['https://nodetrust.local/schema/research_task.schema.json']
    task_type: Literal['research_task']

class DayPlanOrResultUsedBudget(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    cost_microusd: int
    model_requests: int
    source_requests: int
    tokens: int
    wall_seconds: int

class DecisionEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    accepted_fact_refs: list[UUID] | None = Field(default=None)
    claim_id: UUID
    config_hash: str = Field(pattern='^[0-9a-f]{64}$')
    decided_at: datetime
    decision_id: UUID
    disposition: Literal['accept', 'reject', 'abstain', 'follow_up']
    evidence_assessment: DecisionEventEvidenceAssessment
    evidence_bar: str = Field(min_length=1, pattern='\\S')
    extractor_provider: str = Field(min_length=1, pattern='\\S')
    follow_up_research_task_refs: list[UUID] | None = Field(default=None)
    judge_provider: str = Field(min_length=1, pattern='\\S')
    policy_version: str = Field(min_length=1, pattern='\\S')
    reason_codes: list[str] = Field(min_length=1)
    reason_detail: str = Field(min_length=1, pattern='\\S')
    run_id: UUID

class DecisionEventEvidenceAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    evidence_refs: list[UUID]
    independence_groups: list[str] = Field(min_length=1)
    result: Literal['met', 'not_met', 'indeterminate', 'insufficient']

class DeletionAudit(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    affected_fact_ids: list[UUID]
    audit_manifest_digest: str
    authority: DeletionAuditAuthority
    authority_validated_at: datetime
    clean_replacement_checkpoint: DeletionAuditCleanCheckpoint
    closed_beliefs: list[DeletionAuditClosedBelief]
    completed_at: datetime
    deletion_audit_id: UUID
    dependency_digest: str
    dependency_set: DeletionAuditDependencySet
    invalidated_checkpoints: list[UUID] = Field(min_length=1)
    operator_identity: str = Field(min_length=1, max_length=256)
    policy_version: str = Field(min_length=1, max_length=256)
    prohibited_content_absent: Literal[True]
    re_decisions: list[DeletionAuditReDecision]
    replacement_evidence_ids: list[UUID]
    requested_at: datetime
    schema_version: Literal['1.0.0']
    status: Literal['completed']

class DeletionAuditAuthority(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    class_: Literal['binding_licence', 'binding_law', 'binding_order'] = Field(alias='class')
    reference: str = Field(min_length=1, max_length=1024)
    scope_category: str = Field(min_length=1, max_length=256)

class DeletionAuditCleanCheckpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    checkpoint_id: UUID
    status: Literal['completed']
    verified_at: datetime

class DeletionAuditClosedBelief(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    closed_at: datetime
    fact_id: UUID
    reason: Literal['support_deleted']

class DeletionAuditDependencySet(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    cache_count: int = Field(ge=0)
    live_store_count: int = Field(ge=0)
    recording_count: int = Field(ge=0)
    recovery_copy_count: int = Field(ge=0)

class DeletionAuditReDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    decision_id: UUID
    fact_id: UUID
    outcome: Literal['replacement_supported', 'closed_unsupported']

class DocumentVersion(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    blob_ref: str = Field(min_length=76, max_length=76, pattern='^blob:sha256:[0-9a-f]{64}$')
    byte_size: int = Field(ge=1, le=1099511627776)
    charset: str | None = Field(min_length=1, max_length=128, pattern='\\S')
    content_digest: str = Field(min_length=71, max_length=71, pattern='^sha256:[0-9a-f]{64}$')
    document_id: UUID
    document_version_id: UUID
    fetched_at: datetime
    integrity: DocumentVersionIntegrity
    media_type: str = Field(max_length=255, pattern='^[^\\s/]+/[^\\s/]+$')
    parser_version: str = Field(min_length=1, max_length=128, pattern='\\S')
    published_at: datetime | None
    published_at_unknown_reason: str | None = Field(min_length=1, max_length=512, pattern='\\S')
    recorded_from: datetime
    recorded_to: datetime | None
    retrieval_context: DocumentVersionRetrievalContext
    source_id: UUID
    valid_from: date | None
    valid_from_unknown_reason: str | None = Field(min_length=1, max_length=512, pattern='\\S')
    valid_to: date | None

class DocumentVersionIntegrity(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    algorithm: Literal['sha-256']
    verified_at: datetime
    verified_content_digest: str = Field(min_length=71, max_length=71, pattern='^sha256:[0-9a-f]{64}$')
    verifier_id: str = Field(min_length=1, max_length=128, pattern='\\S')

class DocumentVersionRetrievalContext(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adapter_id: str = Field(min_length=1, max_length=128, pattern='\\S')
    adapter_version: str = Field(min_length=1, max_length=128, pattern='\\S')
    ingress_port: Literal['Source']
    locator: str = Field(min_length=1, max_length=4096, pattern='\\S')
    mode: Literal['live', 'replay', 'synthetic']
    request_digest: str = Field(min_length=71, max_length=71, pattern='^sha256:[0-9a-f]{64}$')
    request_id: UUID
    world_clock_as_of: datetime

class Entity(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    attribute_evidence: EntityAttributeEvidence | None = Field(default=None)
    attributes: EntityAttributes | None = Field(default=None)
    created_from: datetime
    created_to: datetime | None = Field(default=None)
    display_label: str | None = Field(default=None)
    identity_state: Literal['resolved', 'candidate', 'placeholder']
    internal_id: UUID
    merged_into: UUID | None = Field(default=None)
    placeholder_description: str | None = Field(default=None)
    type: Literal['Company', 'Person', 'Address', 'BankAccount', 'PhoneNumber', 'RegistrationId', 'RiskTopic', 'Jurisdiction', 'CompanyGroup']

class EntityAttributeEvidence(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, UUID] = Field(init=False)

class EntityAttributes(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    date_founded: date | None = Field(default=None)
    date_unknown_reason: str | None = Field(default=None)
    entity_form: str | None = Field(default=None)
    jurisdiction: str | None = Field(default=None)
    sector: str | None = Field(default=None)

class EntityIntelligence(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    coverage_notice: str
    entity_ref: UUID
    path_depth: Literal[2]
    policy_revision: int = Field(ge=1)
    signals: list[EntityIntelligenceSignalsItems]

class EntityIntelligenceSignalsItems(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    basis: str
    connection: Literal['direct', 'indirect']
    country_code: str = Field(pattern='^[A-Z]{2}$')
    evidence_ids: list[UUID] = Field(min_length=1)
    fact_ids: list[UUID]
    level: Literal['yellow', 'red', 'unrated']
    reason: str
    via_entity_ref: UUID

class EvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    judge: bool
    run_ids: list[str] = Field(min_length=1, max_length=20)
    suite: Literal['research', 'brain']

class EvidencePack(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adapter: Literal['langgraph', 'gpt-researcher', 'cli-harness']
    adapter_version: str | None = Field(default=None)
    budget_report: EvidencePackBudgetReport
    coverage: EvidencePackCoverage
    document_version_ids: list[UUID]
    evidence_span_ids: list[UUID] | None = Field(default=None)
    leads_followed: list[EvidencePackLeadsFollowedItems] | None = Field(default=None)
    leads_rejected: list[EvidencePackLeadsRejectedItems] | None = Field(default=None)
    task_id: UUID
    trace_id: str

class EvidencePackBudgetReport(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    cost_usd: int | float | None = Field(default=None)
    recovered_from_failures: int | None = Field(default=None)
    redundant_fetches: int | None = Field(default=None)
    tokens_in: int | None = Field(default=None)
    tokens_out: int | None = Field(default=None)
    tool_calls: int | None = Field(default=None)
    wall_seconds: int | float | None = Field(default=None)

class EvidencePackCoverage(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    budget_exhausted: bool | None = Field(default=None)
    open_questions: list[str]
    sources_checked: list[str]
    sources_failed: list[str]

class EvidencePackLeadsFollowedItems(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    source: str | None = Field(default=None)
    url: str | None = Field(default=None)
    yielded_evidence: bool | None = Field(default=None)

class EvidencePackLeadsRejectedItems(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    reason: Literal['published_after_as_of', 'robots_disallowed', 'paywalled', 'irrelevant', 'duplicate', 'rate_limited', 'undated_replay'] | None = Field(default=None)
    url: str | None = Field(default=None)

class EvidenceSpan(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    derives_from_evidence_id: UUID | None = Field(default=None)
    document_version_id: UUID
    end_offset: int = Field(ge=0)
    entailment: EvidenceSpanEntailment
    evidence_id: UUID
    independence_group: str | None = Field(default=None)
    original_language: str | None = Field(default=None, min_length=1, pattern='\\S')
    original_script: str | None = Field(default=None, min_length=1, pattern='\\S')
    quoted_text: str = Field(min_length=1, pattern='\\S')
    source_authority_rank: int | None = Field(default=None)
    start_offset: int = Field(ge=0)
    translated_text: str | None = Field(default=None, min_length=1, pattern='\\S')
    translation_provenance: EvidenceSpanTranslationProvenance | None = Field(default=None)

class EvidenceSpanEntailment(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    judge_model: str = Field(min_length=1, pattern='\\S')
    judge_prompt_version: str = Field(min_length=1, pattern='\\S')
    judge_provider: str = Field(min_length=1, pattern='\\S')
    judged_against: Literal['original', 'translation']
    judged_at: datetime
    unsupported_qualifiers: list[str] | None = Field(default=None)
    verdict: Literal['entailed', 'partially_entailed', 'not_entailed']

class EvidenceSpanProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    document_version_id: UUID
    end_offset: int = Field(ge=0)
    evidence_id: UUID
    extractor_model: str = Field(min_length=1, max_length=256, pattern='\\S')
    extractor_provider: str = Field(min_length=1, max_length=128, pattern='\\S')
    extractor_version: str = Field(min_length=1, max_length=128, pattern='\\S')
    fetched_at: datetime
    offset_coordinate_system: Literal['unicode_code_point']
    offset_interval: Literal['half_open']
    prompt_version: str | None = Field(min_length=1, max_length=128, pattern='\\S')
    published_at: datetime | None
    published_at_unknown_reason: str | None = Field(min_length=1, max_length=512, pattern='\\S')
    quoted_text: str = Field(min_length=1, pattern='\\S')
    retrieval_context: DocumentVersionRetrievalContext
    source_id: UUID
    start_offset: int = Field(ge=0)

class EvidenceSpanTranslationProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    at: datetime
    translator: str = Field(min_length=1, pattern='\\S')
    version: str = Field(min_length=1, pattern='\\S')

class ExposureResult(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    aggregation: Literal['sum_over_paths', 'max_single_path'] | None = Field(default=None)
    as_of: date
    computed_from: Literal['postgres_cte', 'neo4j']
    derivation_path: list[ExposureResultDerivationPathItems] = Field(min_length=1)
    entity_id: UUID
    lower: int | float = Field(ge=0, le=100)
    policy_version: str | None = Field(default=None)
    topic: str
    unknown_segments: list[ExposureResultUnknownSegmentsItems] | None = Field(default=None)
    upper: int | float = Field(ge=0, le=100)
    verdict: Literal['exposed', 'clear', 'indeterminate'] | None = Field(default=None)

class ExposureResultDerivationPathItems(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    evidence_ids: list[UUID] | None = Field(default=None)
    fact_id: UUID
    from_entity_id: UUID
    percentage: int | float | None = Field(default=None)
    predicate: str
    to_entity_id: UUID

class ExposureResultUnknownSegmentsItems(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    from_entity_id: UUID
    reason: Literal['not_disclosed', 'source_ambiguous', 'not_yet_researched']
    to_entity_id: UUID

class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    change_op: Literal['create', 'retire', 'supersede'] | None = Field(default=None)
    confidence: int | float | None = Field(default=None, ge=0, le=1)
    date_unknown_reason: Literal['not_disclosed', 'source_ambiguous', 'not_yet_researched', None] | None = Field(default=None)
    evidence_ids: list[UUID] = Field(min_length=1)
    extractor_version: str
    fact_id: UUID
    independence_groups: list[str] | None = Field(default=None)
    last_verified_at: datetime | None = Field(default=None)
    object_id: UUID
    policy_version: str
    predicate: str
    qualifiers: FactQualifiers | None = Field(default=None)
    recorded_from: datetime
    recorded_to: datetime | None = Field(default=None)
    retirement_evidence_id: UUID | None = Field(default=None)
    run_id: UUID | None = Field(default=None)
    status: Literal['accepted', 'retired', 'superseded']
    subject_id: UUID
    taxonomy_version: str
    valid_from: date | None
    valid_to: date | None = Field(default=None)
    version_no: int = Field(ge=1)

class FactQualifiers(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    amount: int | float | None = Field(default=None, ge=0)
    amount_unknown_reason: str | None = Field(default=None, min_length=1)
    authority: str | None = Field(default=None, min_length=1)
    case_reference: str | None = Field(default=None, min_length=1)
    country_basis: Literal['incorporation', 'headquarters', 'residence', 'nationality', 'operations', None] | None = Field(default=None, min_length=1)
    country_code: str | None = Field(default=None, min_length=1, pattern='^[A-Z]{2}$')
    currency: str | None = Field(default=None, pattern='^[A-Z]{3}$')
    enforcement_status: Literal['alleged', 'pending', 'decided', 'settled', 'appealed', 'reversed', 'lifted', None] | None = Field(default=None)
    instrument: str | None = Field(default=None)
    interim: bool | None = Field(default=None)
    legal_basis: str | None = Field(default=None, min_length=1)
    measure: str | None = Field(default=None, min_length=1)
    percentage: int | float | None = Field(default=None, ge=0, le=100)
    percentage_unknown_reason: str | None = Field(default=None)
    program: str | None = Field(default=None, min_length=1)
    role_scope: Literal['group', 'entity', 'division', 'regional', None] | None = Field(default=None)
    role_title: str | None = Field(default=None)
    transaction_reference: str | None = Field(default=None, min_length=1)
    transaction_status: Literal['rumored', 'announced', 'signed', 'approved', 'completed', 'terminated', None] | None = Field(default=None)
    voting_rights: int | float | None = Field(default=None, ge=0, le=100)

class ImprovementProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    acceptance_scenario: str
    change_key: str
    created_at: datetime
    diagnostic_model: ImprovementProposalDiagnosticModel
    document_type: Literal['improvement_proposal']
    evidence_references: list[str] = Field(min_length=1, max_length=1000)
    expected_benefit: str
    owner_package: str = Field(max_length=256, pattern='^(packages|apps)/[a-z0-9][a-z0-9-]*$')
    proposal_id: UUID
    run_id: UUID
    schema_version: Literal['1.0.0']
    state: Literal['proposed', 'accepted_for_review', 'rejected', 'expired']

class ImprovementProposalDiagnosticModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    model: str
    provider: str
    version: str

class KnowledgeProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    blockers: list[str]
    decision: str
    findings: list[KnowledgeProposalFindingsItems]
    ingestion_run_id: str | None
    proposal_hash: str
    rollback_plan: str
    run_id: str
    status: Literal['proposed', 'approved', 'queued', 'ingesting', 'committed', 'dismissed', 'cancelled', 'failed', 'preparing', 'prepared', 'confirming', 'undoing', 'undone', 'cancelling']
    transaction: KnowledgeProposalTransaction | None = Field(default=None)

class KnowledgeProposalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    action: Literal['prepare', 'approve', 'dismiss', 'confirm', 'cancel', 'undo']
    batch_hash: str | None = Field(default=None, pattern='^[0-9a-f]{64}$')
    proposal_hash: str = Field(min_length=64, max_length=64)

class KnowledgeProposalFindingsItems(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    document_version_id: str
    fetched_at: str
    ingestion_eligible: bool
    published_at: str | None
    quote: str
    statement: str
    url: str

class KnowledgeProposalTransaction(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    batch_hash: str
    changes: list[KnowledgeProposalTransactionChangesItems]
    decisions: list[KnowledgeProposalTransactionDecisionsItems]
    error: str | None = Field(default=None)
    expires_at: str
    follow_up_count: int
    graph_status: Literal['pending', 'synced', 'not_applicable']
    status: str

class KnowledgeProposalTransactionChangesItems(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    change_op: str | None = Field(default=None)
    fact_id: str
    object_id: str
    predicate: str
    subject_id: str
    version_no: int

class KnowledgeProposalTransactionDecisionsItems(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

class M1ArtifactAssemblyBundle(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    evidence_artifacts: list[M1ArtifactAssemblyBundleEvidenceArtifact] = Field(min_length=1, max_length=10000)
    observed_status: M1ArtifactAssemblyBundleObservedStatus
    public_evaluation_records: list[RunMetrics] = Field(min_length=1, max_length=10000)
    public_run_records: list[M1ArtifactAssemblyBundlePublicRunRecord] = Field(min_length=1, max_length=10000)
    run_envelope: RunEnvelope
    schema_version: Literal['1.0.0']

class M1ArtifactAssemblyBundleDataset(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    dataset_id: str = Field(min_length=1, max_length=256)
    dataset_version: str = Field(min_length=1, max_length=256)

class M1ArtifactAssemblyBundleEvaluationScope(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    quadrant: Literal['①', '②', '③', '④']
    tier: Literal['T0', 'T1', 'T2', 'T3']

class M1ArtifactAssemblyBundleEvidenceArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    artifact_id: UUID
    content_base64: str = Field(min_length=4, max_length=22369624, pattern='^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$')
    digest: str
    digest_algorithm: Literal['sha256']
    evidence_id: str = Field(min_length=1, max_length=512)
    relative_path: str
    size_bytes: int = Field(ge=1, le=16777216)

class M1ArtifactAssemblyBundleEvidenceReference(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    artifact_id: UUID
    digest: str
    digest_algorithm: Literal['sha256']
    evidence_id: str = Field(min_length=1, max_length=512)
    relative_path: str
    size_bytes: int = Field(ge=1, le=16777216)

class M1ArtifactAssemblyBundleFact(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    evidence_refs: list[M1ArtifactAssemblyBundleEvidenceReference] = Field(min_length=1, max_length=100)
    fact_id: UUID
    object_id: UUID
    percentage: int | float = Field(ge=0, le=100)
    predicate: str = Field(min_length=1, max_length=128)
    subject_id: UUID

class M1ArtifactAssemblyBundleObservedStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    config_hash: str
    dataset: M1ArtifactAssemblyBundleDataset
    evaluation_scope: list[M1ArtifactAssemblyBundleEvaluationScope] = Field(min_length=1, max_length=16)
    run_envelope_digest: str
    run_id: UUID
    schema_version: Literal['1.0.0']
    semantic_digest: str
    state: Literal['completed']

class M1ArtifactAssemblyBundlePublicRunRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    config_hash: str
    dataset: M1ArtifactAssemblyBundleDataset
    evaluation_scope: list[M1ArtifactAssemblyBundleEvaluationScope] = Field(min_length=1, max_length=16)
    facts: list[M1ArtifactAssemblyBundleFact] = Field(min_length=1, max_length=10000)
    record_type: Literal['profile']
    run_id: UUID
    schema_version: Literal['1.0.0']
    semantic_digest: str

class Mention(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    candidate_entity_kind: Literal['Company', 'Person', 'Address', 'BankAccount', 'PhoneNumber', 'RegistrationId', 'RiskTopic', 'Jurisdiction', 'CompanyGroup']
    detector: MentionDetector
    document_version_id: UUID
    end_offset: int = Field(ge=0, le=9223372036854775807)
    language: str = Field(pattern='^[a-z]{2,3}(?:-(?:[A-Z][a-z]{3}|[A-Z]{2}|[0-9]{3}|[a-z0-9]{5,8}|[0-9][a-z0-9]{3}))*$')
    mention_id: UUID
    offset_coordinate_system: Literal['unicode_code_point']
    offset_interval: Literal['half_open']
    run_id: UUID
    script: str = Field(pattern='^[A-Z][a-z]{3}$')
    start_offset: int = Field(ge=0, le=9223372036854775807)
    surface_text: str = Field(min_length=1, max_length=1024, pattern='\\S')

class MentionDetector(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    name: str = Field(min_length=1, max_length=128, pattern='\\S')
    version: str = Field(min_length=1, max_length=128, pattern='\\S')

class ModelAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    fallback_policy: Literal['forbid']
    model: str
    parameters: ModelAssignmentModelParameters
    prompt: ModelAssignmentPromptIdentity
    provider: str
    role: Literal['adjudicator', 'extractor', 'judge', 'planner', 'researcher', 'resolver']
    schema_: ModelAssignmentSchemaIdentity = Field(alias='schema')
    version: str

class ModelAssignmentModelParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    max_output_tokens: int
    seed: int
    temperature: int | float = Field(ge=0, le=2)
    top_p: int | float = Field(ge=0, le=1)

class ModelAssignmentPromptIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    path: str = Field(min_length=1, max_length=1024, pattern='\\S')
    sha256: str
    version: str

class ModelAssignmentSchemaIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    id: str
    sha256: str
    version: str

class OutboxEventFactAggregate(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    aggregate_id: UUID
    aggregate_type: Literal['fact']
    fact_id: UUID
    fact_version: int

class OutboxEventFactProjection(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    fact_id: UUID
    fact_version: int
    kind: Literal['fact_projection']
    relationship: OutboxEventRelationshipProjection

class OutboxEventFactVersionReference(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    fact_id: UUID
    fact_version: int
    kind: Literal['fact_version_reference']

class OutboxEventOutboxEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    aggregate: OutboxEventFactAggregate
    event_id: UUID
    event_type: Literal['CREATE', 'RETIRE', 'SUPERSEDE']
    idempotency_key: str
    kind: Literal['outbox_event']
    payload_digest: str
    payload_size_bytes: int = Field(ge=1, le=16777216)
    position: int
    projection: OutboxEventFactVersionReference | OutboxEventFactProjection
    projection_version: str
    recorded_at: datetime
    run_id: UUID
    schema_version: str
    semantic_artifact_digest: str
    semantic_claim_key: str
    source_authority: Literal['postgresql']
    transaction_id: UUID

class OutboxEventProjectionCheckpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    consumer_id: str
    kind: Literal['projection_checkpoint']
    last_applied_at: datetime | None
    last_applied_event_id: UUID | None
    last_applied_payload_digest: str | None
    last_applied_position: int
    projection_id: str
    projection_version: str
    rebuild_from_position: Literal[0]
    schema_version: str
    source_authority: Literal['postgresql']

class OutboxEventRelationshipProjection(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    object_id: UUID
    predicate: str = Field(min_length=1, max_length=128, pattern='\\S')
    state: Literal['ACCEPTED', 'RETIRED', 'SUPERSEDED']
    subject_id: UUID

class PredicateDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    authority_ranking: list[str] = Field(min_length=1)
    category: Literal['Parents', 'Ownership, Control & Organizational Structure', 'Leadership & Management', 'Facilitation & Support', 'Business Associates', 'Financial Relationships', 'Contact Information', 'Activities', 'Transactions']
    creation_bar: Literal['corroborated', 'single_authoritative']
    direction_verb: str = Field(min_length=1, pattern='\\S')
    display_label: str = Field(min_length=1, pattern='\\S')
    object_types: list[str] = Field(min_length=1)
    optional_qualifiers: list[str] | None = Field(default=None)
    predicate_id: str = Field(pattern='^[A-Z][A-Z_]*[A-Z]$')
    propagates_exposure: Literal['by_percentage', 'fully', 'not_at_all'] | None = Field(default=None)
    required_qualifiers: list[str] | None = Field(default=None)
    retirement_bar: Literal['positive_evidence_only']
    subject_types: list[str] = Field(min_length=1)
    symmetric: bool
    taxonomy_version: str
    temporal: PredicateDefinitionTemporal | None = Field(default=None)

class PredicateDefinitionTemporal(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    valid_from_required: bool | None = Field(default=None)
    valid_to_nullable: bool | None = Field(default=None)

class QueryAsk(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    abstention_reason: str | None = Field(default=None)
    as_of: datetime | None = Field(default=None)
    assertions: list[QueryAskAssertion] | None = Field(default=None)
    citations: list[CitationChain] | None = Field(default=None)
    document_type: Literal['ASK_REQUEST', 'ASK_RESULT'] | None = Field(default=None)
    follow_up: list[str] | None = Field(default=None)
    missing_knowledge: list[str] | None = Field(default=None)
    outcome: Literal['answered', 'abstain'] | None = Field(default=None)
    question: str | None = Field(default=None, min_length=1)
    schema_version: Literal['1.0.0'] | None = Field(default=None)
    scope: list[str] | None = Field(default=None)

class QueryAskAssertion(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    citations: list[CitationChain] = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)
    fact_ids: list[str] = Field(min_length=1)
    text: str = Field(min_length=1)

class QueryAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    as_of: datetime
    document_type: Literal['ASK_REQUEST']
    question: str = Field(min_length=1)
    schema_version: Literal['1.0.0']
    scope: list[str]

class QueryAskResult(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    abstention_reason: str | None
    assertions: list[QueryAskAssertion]
    citations: list[CitationChain] | None = Field(default=None)
    document_type: Literal['ASK_RESULT']
    follow_up: list[str]
    missing_knowledge: list[str]
    outcome: Literal['answered', 'abstain']
    schema_version: Literal['1.0.0']

class QueryDeltaChangeBase(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    cause: Literal['new_evidence', 're_evaluation', 'policy_change', 'correction']
    change_id: str
    change_type: Literal['created', 'retired', 'superseded']
    citations: list[QueryDeltaCitation] = Field(min_length=1, max_length=10000)
    detected_at: datetime
    effective_at: date | None
    effective_at_unknown_reason: None | str
    evidence_added: list[str] = Field(max_length=10000)
    extractor_version: str
    fact_after: QueryDeltaFactReference | None
    fact_before: QueryDeltaFactReference | None
    policy_version: str

class QueryDeltaCitation(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    evidence_id: str
    fact_id: str

class QueryDeltaCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    checked_source_ids: list[str] = Field(max_length=10000)
    overdue_source_ids: list[str] = Field(max_length=10000)
    unresolved: list[QueryDeltaUnresolvedCoverage] = Field(max_length=10000)

class QueryDeltaFactReference(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    fact_id: str
    version_no: int = Field(ge=1, le=2147483647)

class QueryDeltaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    from_: datetime = Field(alias='from')
    kind: Literal['delta_request']
    scope: QueryDeltaScope
    temporal_view: Literal['world', 'belief']
    to: datetime

class QueryDeltaResult(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    changes: list[QueryDeltaChangeBase] = Field(max_length=10000)
    coverage: QueryDeltaCoverage
    from_: datetime = Field(alias='from')
    kind: Literal['delta_result']
    outcome: Literal['changes', 'no_supported_change']
    scope: QueryDeltaScope
    temporal_view: Literal['world', 'belief']
    to: datetime
    unknowns: list[QueryDeltaUnknown] = Field(max_length=10000)

class QueryDeltaScope(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    entity_refs: list[str] = Field(min_length=1, max_length=10000)
    jurisdictions: list[str] = Field(max_length=256)
    predicate_ids: list[str] = Field(max_length=10000)

class QueryDeltaUnknown(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    path: str = Field(min_length=1, max_length=2048, pattern='^/')
    reason: str = Field(min_length=1, max_length=4096, pattern='\\S')

class QueryDeltaUnresolvedCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    reason: str = Field(min_length=1, max_length=4096, pattern='\\S')
    subject_ref: str

class QueryEntityProperties(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    as_of: datetime | None = Field(default=None)
    citations: list[QueryEntityPropertiesCitation] | None = Field(default=None, max_length=200)
    connection_groups: list[QueryEntityPropertiesConnectionGroup] | None = Field(default=None, max_length=9)
    designations: list[QueryEntityPropertiesDesignation] | None = Field(default=None, max_length=200)
    document_type: Literal['ENTITY_PROPERTIES_REQUEST', 'ENTITY_PROPERTIES_RESULT']
    entity: QueryEntityPropertiesEntityHeader | None = Field(default=None)
    entity_ref: UUID | None = Field(default=None)
    history: list[QueryEntityPropertiesHistoryEntry] | None = Field(default=None, max_length=500)
    properties: list[QueryEntityPropertiesProperty] | None = Field(default=None, max_length=500)
    schema_version: Literal['1.0.0']
    unresolved_candidates: list[QueryEntityPropertiesUnresolvedCandidate] | None = Field(default=None, max_length=200)

class QueryEntityPropertiesCitation(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    document_version_ref: UUID
    evidence_ids: list[UUID] = Field(min_length=1)
    locator: str | None = Field(default=None)
    retrieved_at: datetime
    source_name: str
    source_ref: UUID

class QueryEntityPropertiesConnection(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    carries_share: bool | None = Field(default=None)
    direction: Literal['outbound', 'inbound']
    evidence_ids: list[UUID] = Field(min_length=1)
    fact_id: UUID
    neighbour_designation_status: Literal['none', 'designated', 'unresolved_candidate'] | None = Field(default=None)
    neighbour_label: str
    neighbour_ref: UUID
    neighbour_type: Literal['Company', 'Person', 'Address', 'BankAccount', 'PhoneNumber', 'RegistrationId', 'RiskTopic', 'Jurisdiction', 'CompanyGroup']
    percentage: int | float | None = Field(default=None, ge=0, le=100)
    percentage_unknown_reason: str | None = Field(default=None)
    predicate: str
    predicate_label: str
    qualifiers: FactQualifiers | None = Field(default=None)
    role_title: str | None = Field(default=None)
    valid_from: date | None = Field(default=None)
    valid_to: date | None = Field(default=None)
    version_no: int = Field(ge=1)

class QueryEntityPropertiesConnectionGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    category: Literal['Parents', 'Ownership, Control & Organizational Structure', 'Leadership & Management', 'Facilitation & Support', 'Business Associates', 'Financial Relationships', 'Contact Information', 'Activities', 'Transactions']
    connections: list[QueryEntityPropertiesConnection] = Field(min_length=1, max_length=500)
    count: int = Field(ge=1)

class QueryEntityPropertiesDesignation(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    authority: str
    authority_label: str
    basis: Literal['identifier_confirmed', 'analyst_asserted']
    delisted_on: date | None = Field(default=None)
    evidence_id: UUID
    identifier: str | None = Field(default=None)
    listed_on: date | None = Field(default=None)
    programme: str | None = Field(default=None)

class QueryEntityPropertiesEntityHeader(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    designation_status: Literal['none', 'designated', 'unresolved_candidate']
    entity_ref: UUID
    entity_type: Literal['Company', 'Person', 'Address', 'BankAccount', 'PhoneNumber', 'RegistrationId', 'RiskTopic', 'Jurisdiction', 'CompanyGroup']
    identity_state: str
    jurisdiction: str | None = Field(default=None)
    label: str
    label_evidence_id: UUID

class QueryEntityPropertiesHistoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    change_cause: str | None = Field(default=None)
    evidence_ids: list[UUID] = Field(min_length=1)
    fact_id: UUID
    predicate: str
    predicate_label: str
    recorded_from: datetime
    recorded_to: datetime | None = Field(default=None)
    status: Literal['accepted', 'retired', 'superseded']
    version_no: int = Field(ge=1)

class QueryEntityPropertiesProperty(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    detail: str | None = Field(default=None)
    evidence_id: UUID
    group: Literal['names', 'addresses', 'identifiers', 'status', 'dates', 'roles']
    key: str
    label: str
    valid_from: date | None = Field(default=None)
    valid_to: date | None = Field(default=None)
    value: str

class QueryEntityPropertiesUnresolvedCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    authority: str
    evidence_id: UUID
    label: str
    programme: str | None = Field(default=None)
    reason: str

class QueryNeighborhood(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    as_of: datetime | None = Field(default=None)
    depth: int | None = Field(default=None, ge=1, le=2)
    document_type: Literal['NEIGHBORHOOD_REQUEST', 'NEIGHBORHOOD_RESULT']
    edges: list[QueryNeighborhoodEdge] | None = Field(default=None, max_length=1000)
    entity_ref: UUID | None = Field(default=None)
    nodes: list[QueryNeighborhoodNode] | None = Field(default=None, max_length=200)
    schema_version: Literal['1.1.0']
    temporal_view: Literal['world', 'belief'] | None = Field(default=None)
    truncated: bool | None = Field(default=None)

class QueryNeighborhoodEdge(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    carries_share: bool | None = Field(default=None)
    direction_verb: str = Field(min_length=1, pattern='\\S')
    evidence_ids: list[UUID] = Field(min_length=1)
    fact_id: UUID
    from_entity_ref: UUID
    percentage: int | float | None = Field(default=None, ge=0, le=100)
    percentage_unknown_reason: str | None = Field(default=None)
    predicate: str
    predicate_category: Literal['Parents', 'Ownership, Control & Organizational Structure', 'Leadership & Management', 'Facilitation & Support', 'Business Associates', 'Financial Relationships', 'Contact Information', 'Activities', 'Transactions']
    predicate_label: str = Field(min_length=1, pattern='\\S')
    qualifiers: FactQualifiers | None = Field(default=None)
    status: Literal['accepted']
    to_entity_ref: UUID
    valid_from: date | None
    valid_to: date | None
    version_no: int = Field(ge=1)

class QueryNeighborhoodNode(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    designation_status: Literal['none', 'designated', 'unresolved_candidate']
    distance: int = Field(ge=0, le=2)
    entity_ref: UUID
    entity_type: Literal['Company', 'Person', 'Address', 'BankAccount', 'PhoneNumber', 'RegistrationId', 'RiskTopic', 'Jurisdiction', 'CompanyGroup']
    identity_state: str
    jurisdiction: str | None = Field(default=None)
    label: str
    label_evidence_id: UUID

class QueryPath(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    ambiguities: list[str] | None = Field(default=None)
    as_of: datetime | None = Field(default=None)
    cycle: QueryPathCycle | None = Field(default=None)
    document_type: Literal['PATH_REQUEST', 'PATH_RESULT'] | None = Field(default=None)
    exposure_derivation: QueryPathExposureDerivation | None = Field(default=None)
    ordered_hops: list[QueryPathHop] | None = Field(default=None)
    outcome: Literal['determinate', 'ambiguous', 'cycle_detected'] | None = Field(default=None)
    schema_version: Literal['1.0.0'] | None = Field(default=None)
    source_entity_ref: UUID | None = Field(default=None)
    target_entity_ref: UUID | None = Field(default=None)
    temporal_view: Literal['world', 'belief'] | None = Field(default=None)
    weakest_hop: int | None = Field(default=None, ge=0)

    @classmethod
    def path_outcomes(cls) -> tuple[str, ...]:
        return ('determinate', 'ambiguous', 'cycle_detected')

class QueryPathCycle(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

class QueryPathExposureDerivation(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    contributing_hop_refs: list[int]
    lower: int | float = Field(ge=0, le=1)
    reason: str | None = Field(default=None)
    status: Literal['determinate', 'indeterminate']
    upper: int | float = Field(ge=0, le=1)

class QueryPathHop(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    citation_chain: CitationChain
    direction: str
    predicate: str
    valid_from: datetime | None
    valid_to: datetime | None

class QueryPathRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    as_of: datetime
    document_type: Literal['PATH_REQUEST']
    schema_version: Literal['1.0.0']
    source_entity_ref: UUID
    target_entity_ref: UUID
    temporal_view: Literal['world', 'belief']

class QueryPathResult(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    ambiguities: list[str]
    cycle: QueryPathResultCycle | None
    document_type: Literal['PATH_RESULT']
    exposure_derivation: QueryPathExposureDerivation
    ordered_hops: list[QueryPathHop]
    outcome: Literal['determinate', 'ambiguous', 'cycle_detected']
    schema_version: Literal['1.0.0']
    weakest_hop: int | None = Field(ge=0)

class QueryPathResultCycle(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

class QueryProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    accepted_facts: list[QueryProfileAcceptedFact] | None = Field(default=None, max_length=10000)
    as_of: datetime
    coverage: QueryProfileCoverage | None = Field(default=None)
    document_type: Literal['PROFILE_REQUEST', 'PROFILE_RESULT']
    entity_ref: UUID
    exposure: QueryProfileExposureSummary | None = Field(default=None)
    schema_version: Literal['1.0.0']
    unknowns: list[QueryProfileExplicitUnknown] | None = Field(default=None, max_length=10000)

class QueryProfileAcceptedFact(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    citation_chain_refs: list[UUID] = Field(min_length=1, max_length=1024)
    fact: Fact

class QueryProfileCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    sources_checked: list[UUID] = Field(max_length=10000)
    sources_overdue: list[UUID] = Field(max_length=10000)
    unresolved: list[str] = Field(max_length=10000)

class QueryProfileExplicitUnknown(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    field: str
    reason: str
    value: None

class QueryProfileExposureSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    derivation_path: list[UUID]
    lower: int | float = Field(ge=0, le=1)
    status: Literal['determinate', 'indeterminate']
    unknown_segments: list[str]
    upper: int | float = Field(ge=0, le=1)

class QueryScreen(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    as_of: datetime | None = Field(default=None)
    document_type: Literal['SCREEN_REQUEST', 'SCREEN_RESULT'] | None = Field(default=None)
    entity_refs: list[str] | None = Field(default=None)
    rows: list[QueryScreenRow] | None = Field(default=None)
    schema_version: Literal['1.0.0'] | None = Field(default=None)
    topics: list[str] | None = Field(default=None)

class QueryScreenCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    sources_checked: list[str]
    unresolved: list[str]

class QueryScreenExposure(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    lower: int | float = Field(ge=0, le=1)
    status: Literal['determinate', 'indeterminate']
    upper: int | float = Field(ge=0, le=1)

class QueryScreenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    as_of: datetime
    document_type: Literal['SCREEN_REQUEST']
    entity_refs: list[str] = Field(min_length=1)
    schema_version: Literal['1.0.0']
    topics: list[str]

class QueryScreenResult(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    document_type: Literal['SCREEN_RESULT']
    rows: list[QueryScreenRow]
    schema_version: Literal['1.0.0']

class QueryScreenRow(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    citations: list[CitationChain]
    coverage: QueryScreenCoverage
    duplicate_of: int | None = Field(ge=0)
    exposure: QueryScreenExposure
    input: str
    normalized_input: str | None
    outcome: Literal['resolved', 'unresolved', 'duplicate', 'malformed']
    priority: int | None = Field(ge=1)

class QuerySearch(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    as_of: datetime | None = Field(default=None)
    document_type: Literal['SEARCH_REQUEST', 'SEARCH_RESULT']
    kind_counts: QuerySearchKindCounts | None = Field(default=None)
    limit: int | None = Field(default=None, ge=1, le=100)
    matches: list[QuerySearchSearchMatch] | None = Field(default=None, max_length=100)
    outcome: Literal['matched', 'no_match'] | None = Field(default=None)
    query: str | None = Field(default=None)
    schema_version: Literal['1.1.0']

class QuerySearchKindCounts(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, int] = Field(init=False)

class QuerySearchSearchMatch(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    alias_type: Literal['legal_name', 'trade_name', 'former_name', 'abbreviation', 'transliteration', 'local_language']
    designation_status: Literal['none', 'designated', 'unresolved_candidate']
    entity_ref: UUID
    entity_type: Literal['Company', 'Person', 'Address', 'BankAccount', 'PhoneNumber', 'RegistrationId', 'RiskTopic', 'Jurisdiction', 'CompanyGroup']
    evidence_id: UUID
    identity_state: str
    jurisdiction: str | None = Field(default=None)
    label: str
    language: str | None = Field(default=None)
    lei: str | None = Field(default=None)
    score: int | float
    script: str
    valid_from: date | None = Field(default=None)
    valid_to: date | None = Field(default=None)

class RecoveryCheckpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    archive: RecoveryCheckpointArchive
    artifact_root: RecoveryCheckpointArtifactRoot
    checkpoint_id: UUID
    cloud_publication: RecoveryCheckpointCloudPublication
    compatibility_verification: RecoveryCheckpointCompatibilityVerification
    config_hash: str
    copy_verification: RecoveryCheckpointCopyVerification
    created_at: datetime
    database_schema_version: str
    deletion_control: RecoveryCheckpointDeletionControl
    failure_domain: RecoveryCheckpointFailureDomain
    invalidation: None | RecoveryCheckpointInvalidation
    migration: RecoveryCheckpointMigration
    outbox_high_water_mark: int = Field(ge=0, le=9223372036854775807)
    publication: RecoveryCheckpointPublication
    recovery_manifest_artifact_id: UUID
    restorable: bool
    restore_verification: RecoveryCheckpointRestoreVerification
    run_envelope_schema_version: str
    run_id: UUID
    schema_version: str
    source_snapshot: RecoveryCheckpointSourceSnapshot
    status: Literal['verified', 'invalidated']
    verification: RecoveryCheckpointVerification
    world_clock: RecoveryCheckpointWorldClock

class RecoveryCheckpointArchive(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    archive_id: UUID
    created_at: datetime
    digest: str
    digest_algorithm: Literal['sha256']
    format: Literal['postgresql_custom']
    included_outbox_high_water_mark: int = Field(ge=0, le=9223372036854775807)
    included_run_id: UUID
    included_run_state: Literal['checkpointing']
    media_type: Literal['application/x-postgresql-custom-dump']
    postgresql_version: str = Field(max_length=32, pattern='^[0-9]+\\.[0-9]+(?:\\.[0-9]+)?$')
    size_bytes: int

class RecoveryCheckpointArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    artifact_id: UUID
    artifact_type: Literal['run_config', 'world_clock', 'source_snapshot', 'document', 'evidence', 'claimset', 'response_recording', 'trace_summary', 'semantic_artifact', 'deletion_manifest', 'deletion_catalog']
    digest: str
    digest_algorithm: Literal['sha256']
    sequence: int = Field(ge=0, le=99999)
    size_bytes: int

class RecoveryCheckpointArtifactRoot(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    artifact_count: int = Field(ge=1, le=100000)
    artifact_root_id: UUID
    artifacts: list[RecoveryCheckpointArtifact] = Field(min_length=1, max_length=100000)
    closed_at: datetime
    digest_algorithm: Literal['sha256']
    required_artifact_ids: list[UUID] = Field(min_length=1, max_length=100000)
    root_digest: str
    storage_semantics: Literal['immutable_content_addressed']
    total_size_bytes: int

class RecoveryCheckpointCloudPublication(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    content_objects: list[RecoveryCheckpointCloudPublicationContentObjectsItems] = Field(min_length=1, max_length=100000)
    manifest_generation: int = Field(ge=1)
    manifest_object_name: str = Field(min_length=1, max_length=1024, pattern='^checkpoints/[^/]+/manifest\\.json$')
    manifest_published_last: Literal[True]

class RecoveryCheckpointCloudPublicationContentObjectsItems(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    generation: int = Field(ge=1)
    object_name: str = Field(min_length=1, max_length=1024, pattern='^checkpoints/[^/]+/content/.+$')
    read_back_verified: Literal[True]
    sha256: str
    size_bytes: int = Field(ge=1)

class RecoveryCheckpointCompatibilityVerification(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    contract_schema_compatible: Literal[True]
    database_schema_compatible: Literal[True]
    migration_set_compatible: Literal[True]
    postgresql_version_compatible: Literal[True]
    run_config_compatible: Literal[True]
    status: Literal['verified']
    verified_at: datetime

class RecoveryCheckpointCopyProof(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    expected_digest: str
    expected_size_bytes: int
    object_id: UUID
    read_back_digest: str
    read_back_size_bytes: int
    result: Literal['match']

class RecoveryCheckpointCopyVerification(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    archive: RecoveryCheckpointCopyProof
    artifact_root: RecoveryCheckpointCopyProof
    artifacts: list[RecoveryCheckpointCopyProof] = Field(min_length=1, max_length=100000)
    copy_completed_at: datetime
    copy_started_at: datetime
    read_back_verified_at: datetime
    status: Literal['verified']

class RecoveryCheckpointDeletionControl(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    catalog_schema_version: str
    deletion_catalog_digest: str
    deletion_catalog_id: UUID
    deletion_manifest_digest: str
    deletion_manifest_id: UUID

class RecoveryCheckpointEncryptionClaim(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    encryption_id: str = Field(min_length=1, max_length=256, pattern='\\S')
    scheme: Literal['apfs_encrypted', 'luks2', 'bitlocker', 'filevault']
    status: Literal['verified']

class RecoveryCheckpointFailureDomain(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    covered_failures: list[Literal['process_or_container_failure', 'postgresql_or_colima_volume_loss', 'primary_host_disk_loss']] = Field(min_length=3, max_length=3)
    gcs_target: RecoveryCheckpointFailureDomainGcsTarget
    kind: Literal['gcs_primary_recovery']

class RecoveryCheckpointFailureDomainGcsTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    bucket_name: str = Field(min_length=3, max_length=222, pattern='^[a-z0-9][a-z0-9._-]*[a-z0-9]$')
    encryption_scheme: Literal['google_managed']
    location: Literal['EU']
    project_id: str = Field(min_length=1, max_length=128, pattern='^[a-z][a-z0-9-]{4,62}$')
    public_access_prevention: Literal[True]
    uniform_bucket_level_access: Literal[True]
    versioning_enabled: Literal[True]

class RecoveryCheckpointGraphRebuild(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    semantic_equality_verified: Literal[True]
    start_event_id: Literal[0]
    through_event_id: int = Field(ge=0, le=9223372036854775807)

class RecoveryCheckpointInvalidation(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    authority_reference: str | None = Field(default=None)
    category: Literal['governed_deletion', 'artifact_integrity_failed', 'archive_integrity_failed', 'compatibility_failed', 'recovery_medium_failed']
    code: str = Field(max_length=128, pattern='^[A-Z][A-Z0-9_]{0,127}$')
    deletion_manifest_id: UUID | None = Field(default=None)
    detail: str
    invalidated_at: datetime
    next_options: list[RecoveryCheckpointNextOption] = Field(min_length=1, max_length=32)

class RecoveryCheckpointMigration(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    digest: str
    digest_algorithm: Literal['sha256']
    head_revision: str
    migration_set_id: str

class RecoveryCheckpointNextOption(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    action: Literal['publish_clean_checkpoint', 'inspect_artifact', 'repair_checkpoint', 'remediate_compatibility', 'replace_recovery_medium']
    description: str
    requires_authorization: bool

class RecoveryCheckpointPreflight(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    capacity_sufficient: Literal[True]
    checked_at: datetime
    encryption_verified: Literal[True]
    physical_store_identity_verified: Literal[True]
    status: Literal['verified']

class RecoveryCheckpointPublication(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    content_directory_synced_at: datetime
    content_publication_sequence: int = Field(ge=1, le=9223372036854775807)
    manifest_closed_at: datetime
    manifest_digest: str
    manifest_digest_algorithm: Literal['sha256']
    manifest_directory_synced_at: datetime
    manifest_publication_sequence: int = Field(ge=1, le=9223372036854775807)
    manifest_published_at: datetime
    manifest_published_last: Literal[True]
    manifest_staged_at: datetime
    method: Literal['conditional_create']
    status: Literal['published']

class RecoveryCheckpointRecoveryStore(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    encryption: RecoveryCheckpointEncryptionClaim
    identity_basis: Literal['os_physical_store_id', 'hardware_device_id']
    medium_kind: Literal['external_local_medium']
    physical_store_id: str = Field(min_length=1, max_length=256, pattern='\\S')

class RecoveryCheckpointRestoreVerification(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    archive_restore_verified: Literal[True]
    artifact_restore_verified: Literal[True]
    deletion_catalog_verified: Literal[True]
    fact_evidence_digests_verified: Literal[True]
    graph_rebuild: RecoveryCheckpointGraphRebuild
    outbox_position_verified: Literal[True]
    status: Literal['verified']
    verified_at: datetime

class RecoveryCheckpointSourceSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    digest: str
    digest_algorithm: Literal['sha256']
    source_snapshot_id: str = Field(min_length=1, max_length=256, pattern='\\S')

class RecoveryCheckpointStoreIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    identity_basis: Literal['os_physical_store_id', 'hardware_device_id']
    medium_kind: Literal['internal_disk']
    physical_store_id: str = Field(min_length=1, max_length=256, pattern='\\S')

class RecoveryCheckpointVerification(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    archive_verified: Literal[True]
    artifact_manifest_verified: Literal[True]
    compatibility_verified: Literal[True]
    read_back_verified: Literal[True]
    restore_verified: Literal[True]
    second_medium_verified: Literal[True]
    status: Literal['verified']
    verified_at: datetime

class RecoveryCheckpointWorldClock(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    as_of: datetime
    digest: str
    digest_algorithm: Literal['sha256']
    mode: Literal['live', 'replay', 'synthetic']
    world_clock_id: UUID

class ResearchGapPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    queries: list[str] = Field(max_length=4)
    source_urls: list[str] = Field(max_length=8)

class ResearchGapReport(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    answer: str
    findings: list[ResearchGapReportFindingsItems]
    follow_up_queries: list[str]
    open_questions: list[str]

class ResearchGapReportFindingsItems(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    named_parties: list[str] = Field(min_length=1, max_length=6)
    quote: str
    statement: str
    url: str

class ResearchReport(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    answer: str
    findings: list[ResearchReportFindingsItems]
    follow_up_queries: list[str]
    open_questions: list[str]

class ResearchReportFindingsItems(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    quote: str
    statement: str
    url: str

class ResearchRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    conversation_id: str | None
    coordinator_model_id: str | None = Field(default=None)
    idempotency_key: str = Field(min_length=1, max_length=100)
    judge_model_id: str
    max_cost_usd: int | float | None = Field(ge=0)
    max_documents: int = Field(ge=1, le=150)
    max_seconds: int = Field(ge=10, le=3600)
    max_tasks: int | None = Field(default=None, ge=1, le=3)
    model_id: str
    output_mode: Literal['preview', 'ingest']
    parent_run_id: str | None
    question: str = Field(min_length=1, max_length=10000)
    research_focus: list[Literal['identity', 'roles', 'ownership', 'transactions', 'business', 'sanctions', 'enforcement', 'country']] | None = Field(default=None)
    researcher_instructions: str | None = Field(default=None, max_length=4000)
    source_constraints: ResearchRunRequestSourceConstraints | None = Field(default=None)
    source_mode: Literal['urls', 'urls_web', 'web']
    strategy: Literal['focused', 'deep']
    target_entity_ref: UUID | None = Field(default=None)
    target_entity_type: Literal['Company', 'Person', 'Any'] | None = Field(default=None)
    urls: list[str] = Field(max_length=80)
    workflow: Literal['research', 'brain'] | None = Field(default=None)

class ResearchRunRequestSourceConstraints(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, ResearchRunRequestSourceConstraintsAdditionalProperties] = Field(init=False)

class ResearchRunRequestSourceConstraintsAdditionalProperties(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    expected_sha256: str | None = Field(default=None)
    published_at: str | None = Field(default=None)

class ResearchTask(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    allowed_sources: list[str] = Field(min_length=1)
    as_of: date
    budget: ResearchTaskBudget
    entity_id: UUID | None = Field(default=None)
    freshness_target_days: int | None = Field(default=None)
    predicate_scope: list[str] | None = Field(default=None)
    question: str = Field(min_length=20)
    reason: Literal['overdue', 'detected_change', 'gap', 'contradiction', 'identity_ambiguity', 'targeted_followup'] | None = Field(default=None)
    run_id: UUID
    seed: int | None = Field(default=None)
    task_id: UUID

class ResearchTaskBudget(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    max_cost_usd: int | float = Field(ge=0)
    max_tokens_in: int = Field(ge=1)
    max_tokens_out: int = Field(ge=1)
    max_tool_calls: int = Field(ge=1)
    max_wall_seconds: int = Field(ge=1)

class ResolutionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    abstain_reason: str | None = Field(default=None)
    decided_at: datetime
    decider_version: str
    decision_id: UUID
    evidence_ids: list[UUID] | None = Field(default=None)
    left_ref: str
    method: Literal['strong_identifier', 'contextual', 'manual', 'probabilistic']
    outcome: Literal['merge', 'distinct', 'abstain']
    promotes_placeholder: bool | None = Field(default=None)
    reversible_snapshot: ResolutionDecisionReversibleSnapshot | None = Field(default=None)
    right_ref: str
    signals: ResolutionDecisionSignals | None = Field(default=None)

class ResolutionDecisionReversibleSnapshot(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

class ResolutionDecisionSignals(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    address_match: bool | None = Field(default=None)
    incorporation_date_match: bool | None = Field(default=None)
    jurisdiction_match: bool | None = Field(default=None)
    name_similarity: int | float | None = Field(default=None)
    officer_overlap: int | None = Field(default=None)
    shared_domain: bool | None = Field(default=None)
    shared_strong_identifier: str | None = Field(default=None)
    temporal_plausible: bool | None = Field(default=None)

class ReviewCase(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    candidate_refs: list[str] = Field(min_length=1)
    case_type: Literal['ambiguous_identity', 'conflicting_claim', 'absence_observation']
    created_at: datetime
    evidence_ids: list[str] = Field(min_length=1)
    reason: str = Field(min_length=1)
    resolution_ref: str | None = Field(default=None, pattern='^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
    review_case_id: str = Field(pattern='^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
    run_id: str = Field(pattern='^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
    schema_version: Literal['1.0.0']
    status: Literal['open', 'resolved']
    subject_refs: list[str] = Field(min_length=1)

class RichnessReport(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    config_hash: str
    dataset_version: str
    document_type: Literal['richness_report']
    generated_at: datetime
    metrics: list[RichnessReportRichnessMetric] = Field(min_length=1, max_length=10000)
    ratchet_comparison: None | RichnessReportRatchetComparison
    report_id: UUID
    schema_version: Literal['1.0.0']
    snapshot_id: str
    violations: list[RichnessReportInvariantViolation] = Field(max_length=10000)

class RichnessReportInvariantViolation(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    count: int = Field(ge=0)
    invariant_id: str = Field(pattern='^INV-[0-9]{3}$')
    references: list[str] = Field(max_length=10000)

class RichnessReportRatchetChange(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    direction: Literal['higher', 'lower', 'equal', 'not_comparable']
    metric_name: str

class RichnessReportRatchetComparison(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    changes: list[RichnessReportRatchetChange] = Field(min_length=1, max_length=10000)
    prior_report_id: UUID

class RichnessReportRichnessMetric(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    dimensions: RichnessReportRichnessMetricDimensions
    name: str
    quadrant: Literal['②']
    tier: Literal['T0']
    unit: str
    value: int | float

class RichnessReportRichnessMetricDimensions(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, str] = Field(init=False)

class RubricVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    evidence_sequences: list[int]
    explanation: str
    score: int | None = Field(ge=0, le=4)
    unable_to_grade: bool

class RunActivity(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    at: str
    data: RunActivityData
    kind: str
    message: str
    role: str
    run_id: str
    sequence: int = Field(ge=1)

class RunActivityData(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

class RunConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adjudication_policy: RunConfigAdjudicationPolicy
    budgets: RunConfigBudgets
    canonicalization_version: str = Field(pattern='^RFC8785-(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$')
    config_hash: str = Field(pattern='^[0-9a-f]{64}$')
    extraction_policy: RunConfigExtractionPolicy
    model_assignments: list[ModelAssignment] = Field(min_length=6, max_length=6)
    orchestration: RunConfigOrchestration
    recording: RunConfigRecording
    resolution_policy: RunConfigResolutionPolicy
    schema_version: str = Field(pattern='^(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$')
    scope: RunConfigScope
    semaphores: RunConfigSemaphores
    software: RunConfigSoftware
    source_policy: RunConfigSourcePolicy
    storage: RunConfigStorage
    world_clock: WorldClock

class RunConfigAdjudicationPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    acceptance_threshold_bps: int
    adapter: str
    adapter_version: str
    evidence_bar_version: str
    minimum_independence_groups: int
    policy_version: str

class RunConfigBudgets(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    max_cost_microusd: int
    max_model_requests: int
    max_run_seconds: int
    max_source_requests: int
    max_task_seconds: int
    max_tokens: int

class RunConfigClaimsetKeyManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    keys: list[RunConfigClaimsetPublicKey] = Field(min_length=1, max_length=256)
    manifest_version: Literal['1.0.0']

class RunConfigClaimsetPublicKey(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    key_id: str = Field(min_length=1, max_length=128, pattern='\\S')
    public_key: str = Field(min_length=43, max_length=43, pattern='^[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$')
    state: Literal['active', 'retired', 'revoked']
    valid_from: datetime
    valid_to: datetime | None

class RunConfigExtractionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adapter: str
    adapter_version: str
    max_claims_per_document: int
    policy_version: str
    predicate_registry_version: str

class RunConfigOrchestration(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adapter: str
    adapter_version: str
    claimset_key_manifest: RunConfigClaimsetKeyManifest
    concurrency_mode: Literal['deterministic', 'concurrent']
    research_adapter: str
    research_adapter_version: str
    retry: RunConfigRetry

class RunConfigRecording(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    capture_responses: bool
    format_version: str
    mode: Literal['capture', 'replay']
    network_policy: Literal['allowlisted', 'deny']
    on_miss: Literal['capture', 'incomplete']
    recording_set_digest: str

class RunConfigResolutionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    abstain_below_bps: int
    adapter: str
    adapter_version: str
    merge_threshold_bps: int
    policy_version: str

class RunConfigRetry(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    backoff_ms: int
    jitter: Literal['none', 'seeded']
    max_attempts: int

class RunConfigScope(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    dataset_version: str
    feature_ids: list[str] = Field(min_length=1, max_length=1024)
    query_classes: list[Literal['ASK', 'DELTA', 'PATH', 'PROFILE', 'SCREEN']] = Field(min_length=1, max_length=5)
    target_set_digest: str

class RunConfigSemaphores(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    global_research: int
    model_calls: int
    per_source: list[RunConfigSourceSemaphore] = Field(min_length=1, max_length=256)

class RunConfigSoftware(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    code_commit: str = Field(pattern='^[0-9a-f]{40}$')
    dependency_lock_digest: str

class RunConfigSourceAdapter(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adapter: str
    enabled: bool
    version: str

class RunConfigSourcePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adapters: list[RunConfigSourceAdapter] = Field(min_length=1, max_length=256)
    denied_adapters: list[str] = Field(max_length=256)
    policy_version: str
    snapshot_digest: str

class RunConfigSourceSemaphore(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adapter: str
    max_concurrency: int
    requests_per_minute: int

class RunConfigStorage(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adapter: str
    adapter_version: str
    mailbox_format_version: str
    migration_version: str
    projection_version: str

class RunEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    artifacts: list[RunEnvelopeArtifactReference] = Field(max_length=10000)
    attempt_number: int = Field(ge=1, le=2147483647)
    budget: RunEnvelopeBudget
    code_commit: str = Field(min_length=40, max_length=40, pattern='^[0-9a-f]{40}$')
    config_hash: str
    coverage: RunEnvelopeCoverage
    execution: RunEnvelopeExecutionOneOf1 | RunEnvelopeExecutionOneOf2 | RunEnvelopeExecutionOneOf3 | RunEnvelopeExecutionOneOf4
    finished_at: None | datetime
    predecessor_run_id: None | UUID
    recorded_from: datetime
    recorded_to: None | datetime
    recording_sets: RunEnvelopeRecordingSets
    run_id: UUID
    schema_version: str
    semantic_projection: None | RunEnvelopeSemanticProjection
    source_snapshot: RunEnvelopeSourceSnapshot
    started_at: None | datetime
    state: RunEnvelopeRunStateOneOf1 | RunEnvelopeRunStateOneOf2 | RunEnvelopeRunStateOneOf3 | RunEnvelopeRunStateOneOf4 | RunEnvelopeRunStateOneOf5 | RunEnvelopeRunStateOneOf6 | RunEnvelopeRunStateOneOf7
    telemetry: RunEnvelopeAttemptTelemetry

class RunEnvelopeArtifactReference(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    artifact_id: UUID
    artifact_type: Literal['semantic_artifact', 'recovery_manifest', 'claimset', 'coverage', 'score_report', 'graph_snapshot', 'trace_summary', 'recording_set', 'run_config', 'document', 'evidence']
    digest: str
    digest_algorithm: Literal['sha256']
    size_bytes: int = Field(ge=0, le=1099511627776)

class RunEnvelopeAttemptTelemetry(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    measured_cost_usd: int | float = Field(ge=0)
    measured_latency_ms: int = Field(ge=0, le=9007199254740991)
    provider_request_ids: list[str] = Field(max_length=10000)
    trace_id: str = Field(min_length=32, max_length=32, pattern='^[0-9a-f]{32}$')

class RunEnvelopeBudget(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    exhausted_dimensions: list[Literal['tokens_in', 'tokens_out', 'cost_usd', 'tool_calls', 'wall_seconds', 'peak_fetches_per_source']] = Field(max_length=6)
    limits: RunEnvelopeBudgetLimits
    status: Literal['within_budget', 'exhausted']
    usage: RunEnvelopeBudgetUsage

class RunEnvelopeBudgetLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    max_cost_usd: int | float = Field(gt=0)
    max_fetches_per_source: int = Field(ge=1)
    max_tokens_in: int = Field(ge=1)
    max_tokens_out: int = Field(ge=1)
    max_tool_calls: int = Field(ge=1)
    max_wall_seconds: int | float = Field(gt=0)

class RunEnvelopeBudgetUsage(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    cost_usd: int | float = Field(ge=0)
    peak_fetches_per_source: int = Field(ge=0)
    tokens_in: int = Field(ge=0)
    tokens_out: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    wall_seconds: int | float = Field(ge=0)

class RunEnvelopeCheckpointVerification(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    artifact_digests_verified: Literal[True]
    checkpoint_id: UUID
    closed_manifest_verified: Literal[True]
    cloud_read_back_verified: Literal[True]
    failure_domain: Literal['gcs_primary_recovery']
    manifest_published_last: Literal[True]
    object_generations_verified: Literal[True]
    postgres_archive_verified: Literal[True]
    recovery_manifest_artifact_id: UUID
    target_verified: Literal[True]
    transaction_high_water_durable: Literal[True]
    verified_at: datetime

class RunEnvelopeCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    checked: int = Field(ge=0, le=100000000)
    failed: int = Field(ge=0, le=100000000)
    open_questions: list[str] = Field(max_length=10000)
    scope_total: int = Field(ge=1, le=100000000)
    status: Literal['not_started', 'in_progress', 'partial', 'incomplete', 'complete']
    unresolved: int = Field(ge=0, le=100000000)

class RunEnvelopeCoverageImpact(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    failed: int = Field(ge=0, le=100000000)
    unresolved: int = Field(ge=0, le=100000000)

class RunEnvelopeExecutionOneOf1(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    mode: Literal['live']

class RunEnvelopeExecutionOneOf2(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    mode: Literal['synthetic']

class RunEnvelopeExecutionOneOf3(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    capture_of: RunEnvelopeExecutionOneOf3CaptureOf
    mode: Literal['capture']

class RunEnvelopeExecutionOneOf3CaptureOf(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    request_set_digest: str
    request_set_id: str = Field(min_length=1, max_length=256, pattern='\\S')

class RunEnvelopeExecutionOneOf4(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    exact_recording_lookup: Literal[True]
    live_fallback: Literal[False]
    mode: Literal['replay']
    network_egress: Literal['denied']
    replay_of: UUID

class RunEnvelopeFailure(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    category: Literal['recording_miss', 'budget_exhausted', 'artifact_integrity_failed', 'source_refused', 'model_failed', 'policy_rejected', 'commit_failed', 'projection_failed', 'checkpoint_failed', 'configuration_invalid', 'capability_denied']
    code: str = Field(max_length=128, pattern='^[A-Z][A-Z0-9_]{0,127}$')
    coverage_impact: RunEnvelopeCoverageImpact
    detail: str
    missing_request_hash: str | None = Field(default=None)
    next_options: list[RunEnvelopeNextOption] = Field(min_length=1, max_length=32)
    retryable: bool
    stage: Literal['planning', 'research', 'source', 'extraction', 'resolution', 'adjudication', 'commit', 'projection', 'checkpoint', 'replay', 'recovery']

class RunEnvelopeIsCheckpointing(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    state: RunEnvelopeIsCheckpointingState

class RunEnvelopeIsCheckpointingState(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    state: Literal['checkpointing']

class RunEnvelopeIsCompleted(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    state: RunEnvelopeIsCompletedState

class RunEnvelopeIsCompletedState(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    state: Literal['completed']

class RunEnvelopeIsIncompleteOrFailed(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    state: RunEnvelopeIsIncompleteOrFailedState

class RunEnvelopeIsIncompleteOrFailedState(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    state: Literal['incomplete', 'failed']

class RunEnvelopeIsPartial(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    state: RunEnvelopeIsPartialState

class RunEnvelopeIsPartialState(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    state: Literal['partial']

class RunEnvelopeIsPlanned(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    state: RunEnvelopeIsPlannedState

class RunEnvelopeIsPlannedState(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    state: Literal['planned']

class RunEnvelopeIsRunning(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    state: RunEnvelopeIsRunningState

class RunEnvelopeIsRunningState(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)
    state: Literal['running']

class RunEnvelopeNextOption(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    action: Literal['authorized_capture', 'resume_next_run', 'inspect_artifact', 'retry', 'change_config', 'repair_checkpoint', 'investigate_source', 'reduce_scope', 'abort']
    description: str
    requires_authorization: bool

class RunEnvelopeRecordingSet(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    digest: str
    digest_algorithm: Literal['sha256']
    recording_count: int = Field(ge=0, le=100000000)
    recording_set_id: str = Field(min_length=1, max_length=256, pattern='\\S')

class RunEnvelopeRecordingSets(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    model: RunEnvelopeRecordingSet
    source: RunEnvelopeRecordingSet

class RunEnvelopeRunStateOneOf1(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    state: Literal['planned']

class RunEnvelopeRunStateOneOf2(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    state: Literal['running']

class RunEnvelopeRunStateOneOf3(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    failures: list[RunEnvelopeFailure]
    state: Literal['partial']

class RunEnvelopeRunStateOneOf4(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    failures: list[RunEnvelopeFailure]
    state: Literal['incomplete']

class RunEnvelopeRunStateOneOf5(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    failures: list[RunEnvelopeFailure]
    state: Literal['failed']

class RunEnvelopeRunStateOneOf6(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    checkpoint_id: UUID
    state: Literal['checkpointing']
    verification_state: Literal['pending']

class RunEnvelopeRunStateOneOf7(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    checkpoint_verification: RunEnvelopeCheckpointVerification
    state: Literal['completed']

class RunEnvelopeSemanticProjection(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    artifact_id: UUID
    canonicalization: Literal['RFC8785']
    digest_algorithm: Literal['sha256']
    projection_version: str
    semantic_digest: str

class RunEnvelopeSourceSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    digest: str
    digest_algorithm: Literal['sha256']
    snapshot_id: str = Field(min_length=1, max_length=256, pattern='\\S')

class RunMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    config_hash: str = Field(pattern='^[0-9a-f]{64}$')
    dataset: RunMetricsDatasetIdentity
    evaluation_completed_at: datetime
    evaluation_started_at: datetime
    metrics: list[RunMetricsMetric] = Field(min_length=1)
    run_id: UUID
    schema_version: str

class RunMetricsBooleanValue(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    kind: Literal['boolean']
    value: bool

class RunMetricsDatasetIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    dataset_id: str
    dataset_version: str

class RunMetricsMetric(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    artifact_refs: list[str]
    direction: Literal['higher_is_better', 'lower_is_better', 'target', 'descriptive']
    evidence_refs: list[str]
    metric_name: str = Field(pattern='^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$')
    metric_version: str
    quadrant: Literal['①', '②', '③', '④']
    sample_count: int = Field(ge=0)
    tier: Literal['T0', 'T1', 'T2', 'T3']
    unit: str
    value: RunMetricsNumberValue | RunMetricsSeriesValue | RunMetricsBooleanValue | RunMetricsTextValue | RunMetricsUnavailableValue

class RunMetricsNumberValue(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    kind: Literal['number']
    value: int | float

class RunMetricsSeriesPoint(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    period: date
    value: int | float

class RunMetricsSeriesValue(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    kind: Literal['series']
    points: list[RunMetricsSeriesPoint] = Field(min_length=1)

class RunMetricsTextValue(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    kind: Literal['text']
    value: str

class RunMetricsUnavailableValue(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    kind: Literal['unavailable']
    reason: str

class RuntimeBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    binding_id: str
    config_hash: str
    document_type: Literal['runtime_binding']
    fallback_policy: Literal['forbid']
    model: str
    model_version: str
    provider: str
    role: Literal['planner', 'extractor', 'judge', 'self_review']
    schema_version: Literal['1.0.0']
    transport: RuntimeBindingRuntimeTransport

class RuntimeBindingModelExecutionFailure(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    detail: str
    kind: Literal['unavailable', 'unauthenticated', 'quota', 'timeout', 'malformed', 'tool_event', 'provider_error', 'policy_violation']

class RuntimeBindingModelExecutionOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    binding_id: str
    document_type: Literal['model_execution_outcome']
    failure: RuntimeBindingModelExecutionFailure | None = Field(default=None)
    finished_at: datetime
    request_id: UUID
    role: Literal['planner', 'extractor', 'judge', 'self_review']
    run_id: UUID
    schema_version: Literal['1.0.0']
    started_at: datetime
    success: RuntimeBindingModelExecutionSuccess | None = Field(default=None)

class RuntimeBindingModelExecutionSuccess(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    provider_request_id: None | str
    response: RuntimeBindingModelExecutionSuccessResponse
    usage: None | RuntimeBindingModelUsage
    usage_unknown_reason: None | str

class RuntimeBindingModelExecutionSuccessResponse(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

class RuntimeBindingModelUsage(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)

class RuntimeBindingRuntimeTransport(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    executable: None | str
    executable_version: None | str
    kind: Literal['litellm', 'codex_cli', 'claude_cli']
    max_output_bytes: int = Field(ge=1, le=10485760)
    request_limit: int = Field(ge=1, le=100)
    structured_output_mode: Literal['response_schema', 'output_schema', 'json_schema']
    timeout_seconds: int = Field(ge=1, le=3600)
    token_limit: int = Field(ge=1, le=1000000)
    tool_policy: Literal['forbid']

class SimScenario(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    entities: list[SimScenarioFictionalEntity] = Field(min_length=1, max_length=256)
    expected_label_source: SimScenarioExpectedLabelSource
    injections: list[SimScenarioInjection] = Field(min_length=1, max_length=1024)
    scenario_digest: str
    scenario_id: UUID
    scenario_version: str
    schema_version: Literal['1.0.0']
    simulated_date: date
    source_snapshot: SimScenarioSourceSnapshot
    world_clock: WorldClock

class SimScenarioExpectedLabelSource(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    access_scope: Literal['evaluator_only']
    artifact_id: UUID
    kind: Literal['synthetic_oracle']
    schema_version: Literal['1.0.0']
    sha256: str

class SimScenarioFictionalEntity(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    entity_id: UUID
    fictional: Literal[True]
    fixture_ref: str
    fixture_sha256: str

class SimScenarioInjection(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    affected_entity_ids: list[UUID] = Field(min_length=1, max_length=256)
    document_version_ids: list[UUID]
    fixture_sha256: str
    injection_id: UUID
    kind: Literal['contradiction', 'ownership_threshold_crossing', 'retraction', 'name_change', 'near_name_collision', 'source_dark', 'syndicated_content', 'announced_not_completed']
    occurs_at: datetime
    sequence: int = Field(ge=0, le=9223372036854775807)

class SimScenarioSourceSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    document_version_ids: list[UUID]
    generated_at: datetime
    schema_version: Literal['1.0.0']
    sha256: str
    snapshot_id: UUID
    snapshot_version: str
    source_ids: list[UUID] = Field(min_length=1, max_length=256)

class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adapter: SourceAdapter | None
    coverage: SourceCoverage
    eligibility: SourceEligibility
    independence: SourceIndependence
    kind: Literal['registry', 'filing_system', 'government_list', 'exchange', 'company_publication', 'news', 'website', 'search', 'reference_aggregator']
    legal: SourceLegal
    name: str = Field(min_length=1, max_length=512, pattern='\\S')
    predicate_authority: list[SourcePredicateAuthorityItems] = Field(min_length=0, max_length=256)
    source_id: UUID
    source_key: str = Field(min_length=1, max_length=128, pattern='^[a-z0-9]+(?:-[a-z0-9]+)*$')
    source_version: int = Field(ge=1, le=2147483647)
    status: SourceStatus
    validity: SourceValidity

class SourceAdapter(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adapter_id: str = Field(min_length=1, max_length=128, pattern='^[a-z0-9]+(?:-[a-z0-9]+)*$')
    adapter_version: str = Field(min_length=1, max_length=128, pattern='^(?:0|[1-9][0-9]*)\\.(?:0|[1-9][0-9]*)\\.(?:0|[1-9][0-9]*)(?:-[0-9A-Za-z.-]+)?(?:\\+[0-9A-Za-z.-]+)?$')
    transport: Literal['rest', 'html', 'rss', 'bulk_download', 'file', 'search']

class SourceApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    confirmed: Literal[True]
    domain: str = Field(min_length=1, max_length=253, pattern='\\S')
    expires_at: datetime | None
    original_publication_confirmed: Literal[True]
    permission_basis: str = Field(min_length=1, max_length=2000, pattern='\\S')
    predicates: list[str] = Field(min_length=1, max_length=256)
    publisher_domain: str = Field(min_length=1, max_length=253)
    retention: Literal['project_lifetime']
    reviewer: str = Field(min_length=1, max_length=200, pattern='\\S')
    terms_url: str = Field(min_length=1, max_length=2048, pattern='\\S')

class SourceCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    jurisdiction_scope: Literal['global', 'explicit', 'unknown']
    jurisdiction_unknown_reason: str | None
    jurisdictions: list[Literal['AD', 'AE', 'AF', 'AG', 'AI', 'AL', 'AM', 'AO', 'AQ', 'AR', 'AS', 'AT', 'AU', 'AW', 'AX', 'AZ', 'BA', 'BB', 'BD', 'BE', 'BF', 'BG', 'BH', 'BI', 'BJ', 'BL', 'BM', 'BN', 'BO', 'BQ', 'BR', 'BS', 'BT', 'BV', 'BW', 'BY', 'BZ', 'CA', 'CC', 'CD', 'CF', 'CG', 'CH', 'CI', 'CK', 'CL', 'CM', 'CN', 'CO', 'CR', 'CU', 'CV', 'CW', 'CX', 'CY', 'CZ', 'DE', 'DJ', 'DK', 'DM', 'DO', 'DZ', 'EC', 'EE', 'EG', 'EH', 'ER', 'ES', 'ET', 'FI', 'FJ', 'FK', 'FM', 'FO', 'FR', 'GA', 'GB', 'GD', 'GE', 'GF', 'GG', 'GH', 'GI', 'GL', 'GM', 'GN', 'GP', 'GQ', 'GR', 'GS', 'GT', 'GU', 'GW', 'GY', 'HK', 'HM', 'HN', 'HR', 'HT', 'HU', 'ID', 'IE', 'IL', 'IM', 'IN', 'IO', 'IQ', 'IR', 'IS', 'IT', 'JE', 'JM', 'JO', 'JP', 'KE', 'KG', 'KH', 'KI', 'KM', 'KN', 'KP', 'KR', 'KW', 'KY', 'KZ', 'LA', 'LB', 'LC', 'LI', 'LK', 'LR', 'LS', 'LT', 'LU', 'LV', 'LY', 'MA', 'MC', 'MD', 'ME', 'MF', 'MG', 'MH', 'MK', 'ML', 'MM', 'MN', 'MO', 'MP', 'MQ', 'MR', 'MS', 'MT', 'MU', 'MV', 'MW', 'MX', 'MY', 'MZ', 'NA', 'NC', 'NE', 'NF', 'NG', 'NI', 'NL', 'NO', 'NP', 'NR', 'NU', 'NZ', 'OM', 'PA', 'PE', 'PF', 'PG', 'PH', 'PK', 'PL', 'PM', 'PN', 'PR', 'PS', 'PT', 'PW', 'PY', 'QA', 'RE', 'RO', 'RS', 'RU', 'RW', 'SA', 'SB', 'SC', 'SD', 'SE', 'SG', 'SH', 'SI', 'SJ', 'SK', 'SL', 'SM', 'SN', 'SO', 'SR', 'SS', 'ST', 'SV', 'SX', 'SY', 'SZ', 'TC', 'TD', 'TF', 'TG', 'TH', 'TJ', 'TK', 'TL', 'TM', 'TN', 'TO', 'TR', 'TT', 'TV', 'TW', 'TZ', 'UA', 'UG', 'UM', 'US', 'UY', 'UZ', 'VA', 'VC', 'VE', 'VG', 'VI', 'VN', 'VU', 'WF', 'WS', 'YE', 'YT', 'ZA', 'ZM', 'ZW']] = Field(min_length=0, max_length=249)
    language_unknown_reason: str | None
    languages: list[str] = Field(min_length=0, max_length=256)

class SourceEligibility(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    policy_version: str = Field(min_length=1, max_length=128, pattern='\\S')
    producer_use: Literal['evidence', 'lead_only', 'forbidden']
    reason: str = Field(min_length=1, max_length=512, pattern='\\S')
    source_class: Literal['primary', 'corroborating', 'discovery', 'reference']

class SourceIndependence(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    assessment_method: Literal['declared', 'attribution', 'content_similarity', 'unknown']
    derivation: Literal['origin', 'mirror', 'syndicated', 'aggregated', 'unknown']
    derived_from_source_ids: list[UUID] = Field(min_length=0, max_length=256)
    independence_group: str | None
    origin_source_ids: list[UUID] = Field(min_length=0, max_length=256)
    policy_version: str = Field(min_length=1, max_length=128, pattern='\\S')
    source_family: str | None
    state: Literal['known', 'unknown']
    unknown_reason: str | None

class SourceLegal(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    access: SourceLegalAccess
    licence: SourceLegalLicence
    robots: SourceLegalRobots
    terms: SourceLegalTerms

class SourceLegalAccess(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    classification: Literal['public']
    content_login_required: Literal[False]
    terms_url: str = Field(max_length=2048, pattern='^https?://')

class SourceLegalLicence(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    attribution_required: bool | None
    identifier: str | None
    name: str | None
    redistribution: Literal['permitted', 'citation_only', 'metadata_only', 'restricted', 'unknown']
    retention: Literal['project_lifetime', 'evidence_spans_only', 'metadata_only', 'restricted', 'unknown']
    state: Literal['known', 'unknown']
    terms_url: str | None
    unknown_reason: str | None

class SourceLegalRobots(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    checked_at: datetime | None
    state: Literal['respected', 'not_applicable', 'disallowed', 'unknown']
    unknown_reason: str | None
    user_agent: str | None

class SourceLegalTerms(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    reviewed_at: datetime | None
    status: Literal['accepted', 'restricted', 'rejected', 'unknown']
    unknown_reason: str | None
    url: str | None
    version: str | None

class SourcePolicyEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    domain: str = Field(min_length=1, max_length=253, pattern='\\S')
    origin: Literal['built_in', 'configured', 'custom']
    policy_id: str = Field(min_length=1, max_length=100, pattern='\\S')
    request: SourceApprovalRequest | None
    reviewed_at: str | None
    revocation_reason: str | None
    revoked_at: str | None
    revoked_by: str | None
    source_id: str
    status: Literal['active', 'revoked', 'expired', 'restricted']
    terms_url: str | None

class SourcePredicateAuthorityItems(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    authority: Literal['authoritative', 'corroborating']
    predicate: str = Field(min_length=1, max_length=64, pattern='^[A-Z][A-Z0-9_]{0,63}$')

class SourceRevocationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    reason: str = Field(min_length=1, max_length=1000, pattern='\\S')
    reviewer: str = Field(min_length=1, max_length=200, pattern='\\S')

class SourceStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    reason: str | None
    state: Literal['active', 'ineligible', 'suspended', 'retired']

class SourceValidity(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    valid_from: datetime | None
    valid_from_unknown_reason: str | None
    valid_to: datetime | None
    valid_to_state: Literal['open', 'known', 'unknown']
    valid_to_unknown_reason: str | None

class TraceSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adapter: str
    agent: Literal['producer', 'committer']
    config_hash: str
    duration_ms: int
    ended_at: datetime
    entity_id: UUID
    error: TraceSummaryError | None
    measurements: list[TraceSummaryMeasurement]
    outcome: Literal['success', 'partial', 'failed']
    prompt_version: str
    references: TraceSummaryReferences
    role: Literal['adjudicator', 'extractor', 'judge', 'planner', 'researcher', 'resolver']
    root_span_id: str
    run_id: UUID
    schema_version: str
    sim_date: date
    spans: list[TraceSummarySpanSummary] = Field(min_length=1)
    started_at: datetime
    tool_name: str | None
    trace_id: str
    usage: list[TraceSummaryModelUsage]

class TraceSummaryError(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    category: Literal['artifact_integrity_failed', 'budget_exhausted', 'capability_denied', 'checkpoint_failed', 'commit_failed', 'configuration_invalid', 'model_failed', 'policy_rejected', 'projection_failed', 'recording_miss', 'source_refused']
    code: str = Field(max_length=128, pattern='^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$')
    retryable: bool
    stage: Literal['adjudication', 'checkpoint', 'commit', 'extraction', 'planning', 'projection', 'recovery', 'replay', 'research', 'resolution', 'source']

class TraceSummaryMeasurement(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    measurement_name: str
    measurement_version: str
    quadrant: Literal['①', '②', '③', '④']
    sample_count: int
    tier: Literal['T0', 'T1', 'T2', 'T3']
    unit: str
    value: int | float

class TraceSummaryModelUsage(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    calls: int
    cost_usd: int | float
    latency_ms: int
    model: str
    model_version: str
    provider: str
    tokens_in: int
    tokens_out: int

class TraceSummaryReferences(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    artifact_ids: list[UUID]
    evidence_ids: list[UUID]
    source_ids: list[UUID]

class TraceSummarySpanSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    adapter: str
    agent: Literal['producer', 'committer']
    config_hash: str
    cost_usd: int | float
    duration_ms: int
    ended_at: datetime
    entity_id: UUID
    error: TraceSummaryError | None
    latency_ms: int
    model: str | None
    model_version: str | None
    operation: str
    outcome: Literal['success', 'partial', 'failed']
    parent_span_id: str | None
    prompt_version: str | None
    provider: str | None
    role: Literal['adjudicator', 'extractor', 'judge', 'planner', 'researcher', 'resolver']
    run_id: UUID
    sequence: int
    sim_date: date
    span_id: str
    started_at: datetime
    tokens_in: int
    tokens_out: int
    tool_name: str | None
    trace_id: str

class WatchTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    cadence_days: int = Field(ge=1, le=90)
    consecutive_empty: int = Field(ge=0)
    consecutive_failures: int = Field(ge=0)
    next_check_at: datetime | None
    predicate_scope: list[str] = Field(min_length=1)
    priority: WatchTargetPriority
    recorded_from: datetime
    recorded_to: datetime | None
    source_policy: WatchTargetSourcePolicy
    status: WatchTargetStatusOneOf1 | WatchTargetStatusOneOf2 | WatchTargetStatusOneOf3 | WatchTargetStatusOneOf4
    target: WatchTargetTargetOneOf1 | WatchTargetTargetOneOf2 | WatchTargetTargetOneOf3
    valid_from: datetime | None
    valid_from_unknown_reason: str | None = Field(min_length=1, pattern='\\S')
    valid_to: datetime | None
    verification: WatchTargetVerificationOneOf1 | WatchTargetVerificationOneOf2 | WatchTargetVerificationOneOf3
    watch_target_id: UUID
    yield_score: int | float = Field(ge=0)

class WatchTargetPriority(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    rank: int = Field(ge=0)
    reason: str = Field(min_length=1, pattern='\\S')

class WatchTargetSourcePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    hash_algorithm: Literal['sha256']
    policy_hash: str = Field(pattern='^[0-9a-f]{64}$')
    policy_id: str = Field(min_length=1, pattern='\\S')

class WatchTargetStatusOneOf1(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    state: Literal['active']

class WatchTargetStatusOneOf2(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    demoted_at: datetime
    reason: str = Field(min_length=1, pattern='\\S')
    state: Literal['demoted']

class WatchTargetStatusOneOf3(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    backoff_until: datetime
    quarantined_at: datetime
    reason: str = Field(min_length=1, pattern='\\S')
    state: Literal['quarantined']

class WatchTargetStatusOneOf4(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    reason: Literal['operator_deactivated', 'portfolio_removed', 'source_decommissioned', 'superseded', 'target_deceased', 'target_dissolved', 'watch_scope_completed']
    state: Literal['ended']

class WatchTargetTargetOneOf1(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    kind: Literal['company']
    party_id: UUID

class WatchTargetTargetOneOf2(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    kind: Literal['person']
    party_id: UUID

class WatchTargetTargetOneOf3(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    kind: Literal['portfolio']
    portfolio_id: UUID

class WatchTargetVerificationOneOf1(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    reason: Literal['not_yet_checked']
    state: Literal['never_checked']

class WatchTargetVerificationOneOf2(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    last_verified_at: datetime
    state: Literal['verified']

class WatchTargetVerificationOneOf3(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    reason: str = Field(min_length=1, pattern='\\S')
    state: Literal['unknown']

class WorkbenchRun(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    config_hash: str
    created_at: str
    error: str | None
    execution_config: WorkbenchRunExecutionConfig | None = Field(default=None)
    request: ResearchRunRequest
    result: WorkbenchRunResult | None
    run_id: str
    status: Literal['queued', 'running', 'completed', 'partial', 'failed', 'cancelled']
    updated_at: str

class WorkbenchRunExecutionConfig(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

class WorkbenchRunResult(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, regex_engine="python-re")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)

class WorldClock(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    as_of: datetime
    mode: Literal['live', 'replay', 'synthetic']
    provenance: WorldClockProvenance
    schema_version: Literal['1.0.0']
    seed: int = Field(ge=0, le=9223372036854775807)

class WorldClockProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, regex_engine="python-re")
    kind: Literal['injected', 'recording', 'scenario']
    reference: str = Field(min_length=1, max_length=512, pattern='\\S')
    version: str = Field(min_length=1, max_length=128, pattern='\\S')

class OutboxEvent(RootModel[OutboxEventOutboxEvent | OutboxEventProjectionCheckpoint]):
    pass

class QueryDelta(RootModel[QueryDeltaRequest | QueryDeltaResult]):
    pass

Alias.model_rebuild()
BrainPlan.model_rebuild()
BrainPlanTasksItems.model_rebuild()
CitationChain.model_rebuild()
CitationChainAssertion.model_rebuild()
CitationChainClaim.model_rebuild()
CitationChainDecision.model_rebuild()
CitationChainDocumentVersion.model_rebuild()
CitationChainEvidenceSpan.model_rebuild()
CitationChainFact.model_rebuild()
CitationChainRun.model_rebuild()
CitationChainSource.model_rebuild()
Claim.model_rebuild()
ClaimEntityRef.model_rebuild()
ClaimSet.model_rebuild()
ClaimSetDocumentVersionReference.model_rebuild()
ClaimSetEnvelope.model_rebuild()
ClaimSetPayload.model_rebuild()
ClaimSetProtected.model_rebuild()
ClaimSetSourceRecordLineage.model_rebuild()
ConsoleDraftRequest.model_rebuild()
ConsoleQuery.model_rebuild()
ConsoleResult.model_rebuild()
ConsoleResultRowsItems.model_rebuild()
CountryRiskPolicy.model_rebuild()
CountryRiskPolicyRatingsItems.model_rebuild()
DayPlanOrResult.model_rebuild()
DayPlanOrResultActor.model_rebuild()
DayPlanOrResultAllocatedBudget.model_rebuild()
DayPlanOrResultBudget.model_rebuild()
DayPlanOrResultNextOption.model_rebuild()
DayPlanOrResultReason.model_rebuild()
DayPlanOrResultRecoveryCheckpointReference.model_rebuild()
DayPlanOrResultSemaphores.model_rebuild()
DayPlanOrResultSourceSemaphore.model_rebuild()
DayPlanOrResultStatus.model_rebuild()
DayPlanOrResultTaskReference.model_rebuild()
DayPlanOrResultUsedBudget.model_rebuild()
DecisionEvent.model_rebuild()
DecisionEventEvidenceAssessment.model_rebuild()
DeletionAudit.model_rebuild()
DeletionAuditAuthority.model_rebuild()
DeletionAuditCleanCheckpoint.model_rebuild()
DeletionAuditClosedBelief.model_rebuild()
DeletionAuditDependencySet.model_rebuild()
DeletionAuditReDecision.model_rebuild()
DocumentVersion.model_rebuild()
DocumentVersionIntegrity.model_rebuild()
DocumentVersionRetrievalContext.model_rebuild()
Entity.model_rebuild()
EntityAttributeEvidence.model_rebuild()
EntityAttributes.model_rebuild()
EntityIntelligence.model_rebuild()
EntityIntelligenceSignalsItems.model_rebuild()
EvaluationRequest.model_rebuild()
EvidencePack.model_rebuild()
EvidencePackBudgetReport.model_rebuild()
EvidencePackCoverage.model_rebuild()
EvidencePackLeadsFollowedItems.model_rebuild()
EvidencePackLeadsRejectedItems.model_rebuild()
EvidenceSpan.model_rebuild()
EvidenceSpanEntailment.model_rebuild()
EvidenceSpanProposal.model_rebuild()
EvidenceSpanTranslationProvenance.model_rebuild()
ExposureResult.model_rebuild()
ExposureResultDerivationPathItems.model_rebuild()
ExposureResultUnknownSegmentsItems.model_rebuild()
Fact.model_rebuild()
FactQualifiers.model_rebuild()
ImprovementProposal.model_rebuild()
ImprovementProposalDiagnosticModel.model_rebuild()
KnowledgeProposal.model_rebuild()
KnowledgeProposalDecision.model_rebuild()
KnowledgeProposalFindingsItems.model_rebuild()
KnowledgeProposalTransaction.model_rebuild()
KnowledgeProposalTransactionChangesItems.model_rebuild()
KnowledgeProposalTransactionDecisionsItems.model_rebuild()
M1ArtifactAssemblyBundle.model_rebuild()
M1ArtifactAssemblyBundleDataset.model_rebuild()
M1ArtifactAssemblyBundleEvaluationScope.model_rebuild()
M1ArtifactAssemblyBundleEvidenceArtifact.model_rebuild()
M1ArtifactAssemblyBundleEvidenceReference.model_rebuild()
M1ArtifactAssemblyBundleFact.model_rebuild()
M1ArtifactAssemblyBundleObservedStatus.model_rebuild()
M1ArtifactAssemblyBundlePublicRunRecord.model_rebuild()
Mention.model_rebuild()
MentionDetector.model_rebuild()
ModelAssignment.model_rebuild()
ModelAssignmentModelParameters.model_rebuild()
ModelAssignmentPromptIdentity.model_rebuild()
ModelAssignmentSchemaIdentity.model_rebuild()
OutboxEventFactAggregate.model_rebuild()
OutboxEventFactProjection.model_rebuild()
OutboxEventFactVersionReference.model_rebuild()
OutboxEventOutboxEvent.model_rebuild()
OutboxEventProjectionCheckpoint.model_rebuild()
OutboxEventRelationshipProjection.model_rebuild()
PredicateDefinition.model_rebuild()
PredicateDefinitionTemporal.model_rebuild()
QueryAsk.model_rebuild()
QueryAskAssertion.model_rebuild()
QueryAskRequest.model_rebuild()
QueryAskResult.model_rebuild()
QueryDeltaChangeBase.model_rebuild()
QueryDeltaCitation.model_rebuild()
QueryDeltaCoverage.model_rebuild()
QueryDeltaFactReference.model_rebuild()
QueryDeltaRequest.model_rebuild()
QueryDeltaResult.model_rebuild()
QueryDeltaScope.model_rebuild()
QueryDeltaUnknown.model_rebuild()
QueryDeltaUnresolvedCoverage.model_rebuild()
QueryEntityProperties.model_rebuild()
QueryEntityPropertiesCitation.model_rebuild()
QueryEntityPropertiesConnection.model_rebuild()
QueryEntityPropertiesConnectionGroup.model_rebuild()
QueryEntityPropertiesDesignation.model_rebuild()
QueryEntityPropertiesEntityHeader.model_rebuild()
QueryEntityPropertiesHistoryEntry.model_rebuild()
QueryEntityPropertiesProperty.model_rebuild()
QueryEntityPropertiesUnresolvedCandidate.model_rebuild()
QueryNeighborhood.model_rebuild()
QueryNeighborhoodEdge.model_rebuild()
QueryNeighborhoodNode.model_rebuild()
QueryPath.model_rebuild()
QueryPathCycle.model_rebuild()
QueryPathExposureDerivation.model_rebuild()
QueryPathHop.model_rebuild()
QueryPathRequest.model_rebuild()
QueryPathResult.model_rebuild()
QueryPathResultCycle.model_rebuild()
QueryProfile.model_rebuild()
QueryProfileAcceptedFact.model_rebuild()
QueryProfileCoverage.model_rebuild()
QueryProfileExplicitUnknown.model_rebuild()
QueryProfileExposureSummary.model_rebuild()
QueryScreen.model_rebuild()
QueryScreenCoverage.model_rebuild()
QueryScreenExposure.model_rebuild()
QueryScreenRequest.model_rebuild()
QueryScreenResult.model_rebuild()
QueryScreenRow.model_rebuild()
QuerySearch.model_rebuild()
QuerySearchKindCounts.model_rebuild()
QuerySearchSearchMatch.model_rebuild()
RecoveryCheckpoint.model_rebuild()
RecoveryCheckpointArchive.model_rebuild()
RecoveryCheckpointArtifact.model_rebuild()
RecoveryCheckpointArtifactRoot.model_rebuild()
RecoveryCheckpointCloudPublication.model_rebuild()
RecoveryCheckpointCloudPublicationContentObjectsItems.model_rebuild()
RecoveryCheckpointCompatibilityVerification.model_rebuild()
RecoveryCheckpointCopyProof.model_rebuild()
RecoveryCheckpointCopyVerification.model_rebuild()
RecoveryCheckpointDeletionControl.model_rebuild()
RecoveryCheckpointEncryptionClaim.model_rebuild()
RecoveryCheckpointFailureDomain.model_rebuild()
RecoveryCheckpointFailureDomainGcsTarget.model_rebuild()
RecoveryCheckpointGraphRebuild.model_rebuild()
RecoveryCheckpointInvalidation.model_rebuild()
RecoveryCheckpointMigration.model_rebuild()
RecoveryCheckpointNextOption.model_rebuild()
RecoveryCheckpointPreflight.model_rebuild()
RecoveryCheckpointPublication.model_rebuild()
RecoveryCheckpointRecoveryStore.model_rebuild()
RecoveryCheckpointRestoreVerification.model_rebuild()
RecoveryCheckpointSourceSnapshot.model_rebuild()
RecoveryCheckpointStoreIdentity.model_rebuild()
RecoveryCheckpointVerification.model_rebuild()
RecoveryCheckpointWorldClock.model_rebuild()
ResearchGapPlan.model_rebuild()
ResearchGapReport.model_rebuild()
ResearchGapReportFindingsItems.model_rebuild()
ResearchReport.model_rebuild()
ResearchReportFindingsItems.model_rebuild()
ResearchRunRequest.model_rebuild()
ResearchRunRequestSourceConstraints.model_rebuild()
ResearchRunRequestSourceConstraintsAdditionalProperties.model_rebuild()
ResearchTask.model_rebuild()
ResearchTaskBudget.model_rebuild()
ResolutionDecision.model_rebuild()
ResolutionDecisionReversibleSnapshot.model_rebuild()
ResolutionDecisionSignals.model_rebuild()
ReviewCase.model_rebuild()
RichnessReport.model_rebuild()
RichnessReportInvariantViolation.model_rebuild()
RichnessReportRatchetChange.model_rebuild()
RichnessReportRatchetComparison.model_rebuild()
RichnessReportRichnessMetric.model_rebuild()
RichnessReportRichnessMetricDimensions.model_rebuild()
RubricVerdict.model_rebuild()
RunActivity.model_rebuild()
RunActivityData.model_rebuild()
RunConfig.model_rebuild()
RunConfigAdjudicationPolicy.model_rebuild()
RunConfigBudgets.model_rebuild()
RunConfigClaimsetKeyManifest.model_rebuild()
RunConfigClaimsetPublicKey.model_rebuild()
RunConfigExtractionPolicy.model_rebuild()
RunConfigOrchestration.model_rebuild()
RunConfigRecording.model_rebuild()
RunConfigResolutionPolicy.model_rebuild()
RunConfigRetry.model_rebuild()
RunConfigScope.model_rebuild()
RunConfigSemaphores.model_rebuild()
RunConfigSoftware.model_rebuild()
RunConfigSourceAdapter.model_rebuild()
RunConfigSourcePolicy.model_rebuild()
RunConfigSourceSemaphore.model_rebuild()
RunConfigStorage.model_rebuild()
RunEnvelope.model_rebuild()
RunEnvelopeArtifactReference.model_rebuild()
RunEnvelopeAttemptTelemetry.model_rebuild()
RunEnvelopeBudget.model_rebuild()
RunEnvelopeBudgetLimits.model_rebuild()
RunEnvelopeBudgetUsage.model_rebuild()
RunEnvelopeCheckpointVerification.model_rebuild()
RunEnvelopeCoverage.model_rebuild()
RunEnvelopeCoverageImpact.model_rebuild()
RunEnvelopeExecutionOneOf1.model_rebuild()
RunEnvelopeExecutionOneOf2.model_rebuild()
RunEnvelopeExecutionOneOf3.model_rebuild()
RunEnvelopeExecutionOneOf3CaptureOf.model_rebuild()
RunEnvelopeExecutionOneOf4.model_rebuild()
RunEnvelopeFailure.model_rebuild()
RunEnvelopeIsCheckpointing.model_rebuild()
RunEnvelopeIsCheckpointingState.model_rebuild()
RunEnvelopeIsCompleted.model_rebuild()
RunEnvelopeIsCompletedState.model_rebuild()
RunEnvelopeIsIncompleteOrFailed.model_rebuild()
RunEnvelopeIsIncompleteOrFailedState.model_rebuild()
RunEnvelopeIsPartial.model_rebuild()
RunEnvelopeIsPartialState.model_rebuild()
RunEnvelopeIsPlanned.model_rebuild()
RunEnvelopeIsPlannedState.model_rebuild()
RunEnvelopeIsRunning.model_rebuild()
RunEnvelopeIsRunningState.model_rebuild()
RunEnvelopeNextOption.model_rebuild()
RunEnvelopeRecordingSet.model_rebuild()
RunEnvelopeRecordingSets.model_rebuild()
RunEnvelopeRunStateOneOf1.model_rebuild()
RunEnvelopeRunStateOneOf2.model_rebuild()
RunEnvelopeRunStateOneOf3.model_rebuild()
RunEnvelopeRunStateOneOf4.model_rebuild()
RunEnvelopeRunStateOneOf5.model_rebuild()
RunEnvelopeRunStateOneOf6.model_rebuild()
RunEnvelopeRunStateOneOf7.model_rebuild()
RunEnvelopeSemanticProjection.model_rebuild()
RunEnvelopeSourceSnapshot.model_rebuild()
RunMetrics.model_rebuild()
RunMetricsBooleanValue.model_rebuild()
RunMetricsDatasetIdentity.model_rebuild()
RunMetricsMetric.model_rebuild()
RunMetricsNumberValue.model_rebuild()
RunMetricsSeriesPoint.model_rebuild()
RunMetricsSeriesValue.model_rebuild()
RunMetricsTextValue.model_rebuild()
RunMetricsUnavailableValue.model_rebuild()
RuntimeBinding.model_rebuild()
RuntimeBindingModelExecutionFailure.model_rebuild()
RuntimeBindingModelExecutionOutcome.model_rebuild()
RuntimeBindingModelExecutionSuccess.model_rebuild()
RuntimeBindingModelExecutionSuccessResponse.model_rebuild()
RuntimeBindingModelUsage.model_rebuild()
RuntimeBindingRuntimeTransport.model_rebuild()
SimScenario.model_rebuild()
SimScenarioExpectedLabelSource.model_rebuild()
SimScenarioFictionalEntity.model_rebuild()
SimScenarioInjection.model_rebuild()
SimScenarioSourceSnapshot.model_rebuild()
Source.model_rebuild()
SourceAdapter.model_rebuild()
SourceApprovalRequest.model_rebuild()
SourceCoverage.model_rebuild()
SourceEligibility.model_rebuild()
SourceIndependence.model_rebuild()
SourceLegal.model_rebuild()
SourceLegalAccess.model_rebuild()
SourceLegalLicence.model_rebuild()
SourceLegalRobots.model_rebuild()
SourceLegalTerms.model_rebuild()
SourcePolicyEntry.model_rebuild()
SourcePredicateAuthorityItems.model_rebuild()
SourceRevocationRequest.model_rebuild()
SourceStatus.model_rebuild()
SourceValidity.model_rebuild()
TraceSummary.model_rebuild()
TraceSummaryError.model_rebuild()
TraceSummaryMeasurement.model_rebuild()
TraceSummaryModelUsage.model_rebuild()
TraceSummaryReferences.model_rebuild()
TraceSummarySpanSummary.model_rebuild()
WatchTarget.model_rebuild()
WatchTargetPriority.model_rebuild()
WatchTargetSourcePolicy.model_rebuild()
WatchTargetStatusOneOf1.model_rebuild()
WatchTargetStatusOneOf2.model_rebuild()
WatchTargetStatusOneOf3.model_rebuild()
WatchTargetStatusOneOf4.model_rebuild()
WatchTargetTargetOneOf1.model_rebuild()
WatchTargetTargetOneOf2.model_rebuild()
WatchTargetTargetOneOf3.model_rebuild()
WatchTargetVerificationOneOf1.model_rebuild()
WatchTargetVerificationOneOf2.model_rebuild()
WatchTargetVerificationOneOf3.model_rebuild()
WorkbenchRun.model_rebuild()
WorkbenchRunExecutionConfig.model_rebuild()
WorkbenchRunResult.model_rebuild()
WorldClock.model_rebuild()
WorldClockProvenance.model_rebuild()
OutboxEvent.model_rebuild()
QueryDelta.model_rebuild()

__all__ = (
    'Alias',
    'BrainPlan',
    'CitationChain',
    'Claim',
    'ClaimSet',
    'ConsoleDraftRequest',
    'ConsoleQuery',
    'ConsoleResult',
    'CountryRiskPolicy',
    'DayPlanOrResult',
    'DecisionEvent',
    'DeletionAudit',
    'DocumentVersion',
    'Entity',
    'EntityIntelligence',
    'EvaluationRequest',
    'EvidencePack',
    'EvidenceSpan',
    'EvidenceSpanProposal',
    'ExposureResult',
    'Fact',
    'ImprovementProposal',
    'KnowledgeProposal',
    'KnowledgeProposalDecision',
    'M1ArtifactAssemblyBundle',
    'Mention',
    'ModelAssignment',
    'OutboxEvent',
    'PredicateDefinition',
    'QueryAsk',
    'QueryDelta',
    'QueryEntityProperties',
    'QueryNeighborhood',
    'QueryPath',
    'QueryProfile',
    'QueryScreen',
    'QuerySearch',
    'RecoveryCheckpoint',
    'ResearchGapPlan',
    'ResearchGapReport',
    'ResearchReport',
    'ResearchRunRequest',
    'ResearchTask',
    'ResolutionDecision',
    'ReviewCase',
    'RichnessReport',
    'RubricVerdict',
    'RunActivity',
    'RunConfig',
    'RunEnvelope',
    'RunMetrics',
    'RuntimeBinding',
    'SimScenario',
    'Source',
    'SourceApprovalRequest',
    'SourcePolicyEntry',
    'SourceRevocationRequest',
    'TraceSummary',
    'WatchTarget',
    'WorkbenchRun',
    'WorldClock',
)
