// Generated from contracts/schema. Do not edit by hand.

export type JsonValue =
  | null
  | boolean
  | number
  | string
  | ReadonlyArray<JsonValue>
  | { readonly [key: string]: JsonValue };

export interface Alias {
  readonly alias_id: string;
  readonly alias_type: "legal_name" | "trade_name" | "former_name" | "abbreviation" | "transliteration" | "local_language";
  readonly entity_id: string;
  readonly evidence_id: string;
  readonly language?: string | null;
  readonly script: string;
  readonly text: string;
  readonly translit_key?: string | null;
  readonly translit_ruleset_version?: string | null;
  readonly valid_from?: string | null;
  readonly valid_to?: string | null;
}

export interface BrainPlan {
  readonly summary: string;
  readonly tasks: ReadonlyArray<BrainPlanTasksItems>;
}

export interface BrainPlanTasksItems {
  readonly purpose: string;
  readonly question: string;
}

export interface CitationChain {
  readonly as_of: string;
  readonly assertion: CitationChainAssertion;
  readonly belief_as_of: string;
  readonly chain_digest: string;
  readonly citation_chain_id: string;
  readonly claim: CitationChainClaim;
  readonly decision: CitationChainDecision;
  readonly document_versions: ReadonlyArray<CitationChainDocumentVersion>;
  readonly evidence_spans: ReadonlyArray<CitationChainEvidenceSpan>;
  readonly fact: CitationChainFact;
  readonly run: CitationChainRun;
  readonly schema_version: "1.0.0";
  readonly sources: ReadonlyArray<CitationChainSource>;
}

export interface CitationChainAssertion {
  readonly assertion_id: string;
  readonly fact_id: string;
  readonly fact_version_no: number;
  readonly rendering: string;
  readonly text: string;
}

export interface CitationChainClaim {
  readonly claim_id: string;
  readonly evidence_ids: ReadonlyArray<string>;
  readonly run_id: string;
  readonly semantic_digest: string;
}

export interface CitationChainDecision {
  readonly claim_id: string;
  readonly decided_at: string;
  readonly decision_id: string;
  readonly disposition: "accept";
  readonly fact_id: string;
  readonly fact_version_no: number;
  readonly run_id: string;
}

export interface CitationChainDocumentVersion {
  readonly blob_ref: string;
  readonly content_digest: string;
  readonly document_version_id: string;
  readonly fetched_at: string;
  readonly published_at: string | null;
  readonly published_at_unknown_reason: string | null;
  readonly source_id: string;
}

export interface CitationChainEvidenceSpan {
  readonly content_trust: "untrusted_source_text";
  readonly document_version_id: string;
  readonly end_offset: number;
  readonly evidence_id: string;
  readonly offset_coordinate_system: "unicode_code_point";
  readonly offset_interval: "half_open";
  readonly quoted_text: string;
  readonly start_offset: number;
  readonly verdict: "entailed";
}

export interface CitationChainFact {
  readonly date_unknown_reason: string | null;
  readonly decision_id: string;
  readonly evidence_ids: ReadonlyArray<string>;
  readonly fact_id: string;
  readonly recorded_from: string;
  readonly recorded_to: string | null;
  readonly run_id: string;
  readonly valid_from: string | null;
  readonly valid_to: string | null;
  readonly version_no: number;
}

export interface CitationChainRun {
  readonly config_hash: string;
  readonly run_envelope_digest: string;
  readonly run_id: string;
  readonly state: "completed";
  readonly world_clock_as_of: string;
}

export interface CitationChainSource {
  readonly name: string;
  readonly producer_use: "evidence";
  readonly source_id: string;
  readonly source_key: string;
  readonly source_version: number;
}

export interface Claim {
  readonly claim_id: string;
  readonly date_unknown_reason: null | "not_disclosed" | "source_ambiguous";
  readonly evidence_ids: ReadonlyArray<string>;
  readonly extractor_model: string;
  readonly extractor_provider: string;
  readonly extractor_version: string;
  readonly fact_or_inference?: "fact" | "inference";
  readonly object_ref: ClaimEntityRef;
  readonly predicate: string;
  readonly prompt_version?: string | null;
  readonly qualifiers?: FactQualifiers;
  readonly run_id: string;
  readonly semantic_digest: string;
  readonly subject_ref: ClaimEntityRef;
  readonly valid_from: string | null;
  readonly valid_to?: string | null;
}

export interface ClaimEntityRef {
  readonly entity_id?: string | null;
  readonly kind: "resolved" | "mention" | "placeholder";
  readonly mention_id?: string | null;
  readonly mention_text?: string | null;
  readonly script?: string | null;
}

export interface ClaimSet {
  readonly envelope: ClaimSetEnvelope;
  readonly payload: ClaimSetPayload;
}

export interface ClaimSetDocumentVersionReference {
  readonly document_version_id: string;
}

export interface ClaimSetEnvelope {
  readonly protected: ClaimSetProtected;
  readonly signature: string;
}

export interface ClaimSetPayload {
  readonly as_of: string;
  readonly claims: ReadonlyArray<Claim>;
  readonly claimset_id: string;
  readonly document_versions: ReadonlyArray<ClaimSetDocumentVersionReference | DocumentVersion>;
  readonly evidence: ReadonlyArray<EvidenceSpanProposal>;
  readonly producer_config_hash: string;
  readonly producer_id: string;
  readonly run_id: string;
  readonly source_records?: ReadonlyArray<ClaimSetSourceRecordLineage>;
}

export interface ClaimSetProtected {
  readonly artifact_type: "nodetrust.claimset";
  readonly canonicalization: "RFC8785";
  readonly claimset_id: string;
  readonly digest_algorithm: "sha-256";
  readonly key_id: string;
  readonly payload_digest: string;
  readonly payload_size: number;
  readonly recorded_from: string;
  readonly run_id: string;
  readonly schema_version: 1;
  readonly semantic_digest: string;
  readonly semantic_projection_version: 1;
  readonly signature_algorithm: "Ed25519";
}

export interface ClaimSetSourceRecordLineage {
  readonly source_id: string;
  readonly [key: string]: JsonValue;
}

export interface ConsoleDraftRequest {
  readonly language: "sql" | "cypher";
  readonly model_id: string;
  readonly question: string;
}

export interface ConsoleQuery {
  readonly language: "sql" | "cypher";
  readonly limit: number;
  readonly query: string;
}

export interface ConsoleResult {
  readonly columns: ReadonlyArray<string>;
  readonly elapsed_ms: number;
  readonly rows: ReadonlyArray<ConsoleResultRowsItems>;
  readonly store: string;
  readonly truncated: boolean;
}

export interface ConsoleResultRowsItems {
  readonly [key: string]: JsonValue;
}

export interface CountryRiskPolicy {
  readonly created_at?: string | null;
  readonly ratings: ReadonlyArray<CountryRiskPolicyRatingsItems>;
  readonly revision: number;
}

export interface CountryRiskPolicyRatingsItems {
  readonly country_code: string;
  readonly level: "yellow" | "red" | "unrated";
  readonly reason: string;
}

export interface DayPlanOrResult {
  readonly actors: ReadonlyArray<DayPlanOrResultActor>;
  readonly budget: DayPlanOrResultBudget;
  readonly config_hash: string;
  readonly day_plan_id: string;
  readonly day_result_id?: string;
  readonly document_type: "DAY_PLAN" | "DAY_RESULT";
  readonly plan_date: string;
  readonly run_id: string;
  readonly schema_version: "1.0.0";
  readonly semaphores: DayPlanOrResultSemaphores;
  readonly status: DayPlanOrResultStatus;
  readonly tasks: ReadonlyArray<DayPlanOrResultTaskReference>;
  readonly world_clock: WorldClock;
}

export interface DayPlanOrResultActor {
  readonly actor_id: string;
  readonly actor_type: "entity";
  readonly aggregate_id: string;
  readonly max_in_flight: 1;
}

export interface DayPlanOrResultAllocatedBudget {
  readonly cost_microusd: number;
  readonly model_requests: number;
  readonly source_requests: number;
  readonly tokens: number;
  readonly wall_seconds: number;
}

export interface DayPlanOrResultBudget {
  readonly allocated: DayPlanOrResultAllocatedBudget;
  readonly consumed: DayPlanOrResultUsedBudget;
  readonly remaining: DayPlanOrResultUsedBudget;
}

export interface DayPlanOrResultNextOption {
  readonly action: "schedule_follow_up" | "resume_from_retained_inputs";
  readonly detail: string;
}

export interface DayPlanOrResultReason {
  readonly category: "budget_exhausted" | "process_failure";
  readonly detail: string;
  readonly retryable: boolean;
}

export interface DayPlanOrResultRecoveryCheckpointReference {
  readonly checkpoint_id: string;
  readonly verification_state: "pending" | "verified";
}

export interface DayPlanOrResultSemaphores {
  readonly global_research: number;
  readonly model_calls: number;
  readonly per_aggregate: 1;
  readonly per_source: ReadonlyArray<DayPlanOrResultSourceSemaphore>;
}

export interface DayPlanOrResultSourceSemaphore {
  readonly max_concurrency: number;
  readonly source_key: string;
}

export interface DayPlanOrResultStatus {
  readonly next_options: ReadonlyArray<DayPlanOrResultNextOption>;
  readonly reason: null | DayPlanOrResultReason;
  readonly recovery_checkpoint: null | DayPlanOrResultRecoveryCheckpointReference;
  readonly state: "PLANNED" | "RUNNING" | "PARTIAL" | "INTERRUPTED" | "CHECKPOINTING" | "COMPLETED";
}

export interface DayPlanOrResultTaskReference {
  readonly aggregate_id: string;
  readonly ordinal: number;
  readonly owner_actor_id: string;
  readonly task_id: string;
  readonly task_schema: "https://nodetrust.local/schema/research_task.schema.json";
  readonly task_type: "research_task";
}

export interface DayPlanOrResultUsedBudget {
  readonly cost_microusd: number;
  readonly model_requests: number;
  readonly source_requests: number;
  readonly tokens: number;
  readonly wall_seconds: number;
}

export interface DecisionEvent {
  readonly accepted_fact_refs?: ReadonlyArray<string>;
  readonly claim_id: string;
  readonly config_hash: string;
  readonly decided_at: string;
  readonly decision_id: string;
  readonly disposition: "accept" | "reject" | "abstain" | "follow_up";
  readonly evidence_assessment: DecisionEventEvidenceAssessment;
  readonly evidence_bar: string;
  readonly extractor_provider: string;
  readonly follow_up_research_task_refs?: ReadonlyArray<string>;
  readonly judge_provider: string;
  readonly policy_version: string;
  readonly reason_codes: ReadonlyArray<string>;
  readonly reason_detail: string;
  readonly run_id: string;
}

export interface DecisionEventEvidenceAssessment {
  readonly evidence_refs: ReadonlyArray<string>;
  readonly independence_groups: ReadonlyArray<string>;
  readonly result: "met" | "not_met" | "indeterminate" | "insufficient";
}

export interface DeletionAudit {
  readonly affected_fact_ids: ReadonlyArray<string>;
  readonly audit_manifest_digest: string;
  readonly authority: DeletionAuditAuthority;
  readonly authority_validated_at: string;
  readonly clean_replacement_checkpoint: DeletionAuditCleanCheckpoint;
  readonly closed_beliefs: ReadonlyArray<DeletionAuditClosedBelief>;
  readonly completed_at: string;
  readonly deletion_audit_id: string;
  readonly dependency_digest: string;
  readonly dependency_set: DeletionAuditDependencySet;
  readonly invalidated_checkpoints: ReadonlyArray<string>;
  readonly operator_identity: string;
  readonly policy_version: string;
  readonly prohibited_content_absent: true;
  readonly re_decisions: ReadonlyArray<DeletionAuditReDecision>;
  readonly replacement_evidence_ids: ReadonlyArray<string>;
  readonly requested_at: string;
  readonly schema_version: "1.0.0";
  readonly status: "completed";
}

export interface DeletionAuditAuthority {
  readonly class: "binding_licence" | "binding_law" | "binding_order";
  readonly reference: string;
  readonly scope_category: string;
}

export interface DeletionAuditCleanCheckpoint {
  readonly checkpoint_id: string;
  readonly status: "completed";
  readonly verified_at: string;
}

export interface DeletionAuditClosedBelief {
  readonly closed_at: string;
  readonly fact_id: string;
  readonly reason: "support_deleted";
}

export interface DeletionAuditDependencySet {
  readonly cache_count: number;
  readonly live_store_count: number;
  readonly recording_count: number;
  readonly recovery_copy_count: number;
}

export interface DeletionAuditReDecision {
  readonly decision_id: string;
  readonly fact_id: string;
  readonly outcome: "replacement_supported" | "closed_unsupported";
}

export interface DocumentVersion {
  readonly blob_ref: string;
  readonly byte_size: number;
  readonly charset: string | null;
  readonly content_digest: string;
  readonly document_id: string;
  readonly document_version_id: string;
  readonly fetched_at: string;
  readonly integrity: DocumentVersionIntegrity;
  readonly media_type: string;
  readonly parser_version: string;
  readonly published_at: string | null;
  readonly published_at_unknown_reason: string | null;
  readonly recorded_from: string;
  readonly recorded_to: string | null;
  readonly retrieval_context: DocumentVersionRetrievalContext;
  readonly source_id: string;
  readonly valid_from: string | null;
  readonly valid_from_unknown_reason: string | null;
  readonly valid_to: string | null;
}

export interface DocumentVersionIntegrity {
  readonly algorithm: "sha-256";
  readonly verified_at: string;
  readonly verified_content_digest: string;
  readonly verifier_id: string;
}

export interface DocumentVersionRetrievalContext {
  readonly adapter_id: string;
  readonly adapter_version: string;
  readonly ingress_port: "Source";
  readonly locator: string;
  readonly mode: "live" | "replay" | "synthetic";
  readonly request_digest: string;
  readonly request_id: string;
  readonly world_clock_as_of: string;
}

export interface Entity {
  readonly attribute_evidence?: EntityAttributeEvidence;
  readonly attributes?: EntityAttributes;
  readonly created_from: string;
  readonly created_to?: string | null;
  readonly display_label?: string | null;
  readonly identity_state: "resolved" | "candidate" | "placeholder";
  readonly internal_id: string;
  readonly merged_into?: string | null;
  readonly placeholder_description?: string | null;
  readonly type: "Company" | "Person" | "Address" | "BankAccount" | "PhoneNumber" | "RegistrationId" | "RiskTopic" | "Jurisdiction" | "CompanyGroup";
}

export interface EntityAttributeEvidence {
  readonly [key: string]: string;
}

export interface EntityAttributes {
  readonly date_founded?: string | null;
  readonly date_unknown_reason?: string | null;
  readonly entity_form?: string | null;
  readonly jurisdiction?: string | null;
  readonly sector?: string | null;
}

export interface EntityIntelligence {
  readonly coverage_notice: string;
  readonly entity_ref: string;
  readonly path_depth: 2;
  readonly policy_revision: number;
  readonly signals: ReadonlyArray<EntityIntelligenceSignalsItems>;
}

export interface EntityIntelligenceSignalsItems {
  readonly basis: string;
  readonly connection: "direct" | "indirect";
  readonly country_code: string;
  readonly evidence_ids: ReadonlyArray<string>;
  readonly fact_ids: ReadonlyArray<string>;
  readonly level: "yellow" | "red" | "unrated";
  readonly reason: string;
  readonly via_entity_ref: string;
}

export interface EvaluationRequest {
  readonly judge: boolean;
  readonly run_ids: ReadonlyArray<string>;
  readonly suite: "research" | "brain";
}

export interface EvidencePack {
  readonly adapter: "langgraph" | "gpt-researcher" | "cli-harness";
  readonly adapter_version?: string;
  readonly budget_report: EvidencePackBudgetReport;
  readonly coverage: EvidencePackCoverage;
  readonly document_version_ids: ReadonlyArray<string>;
  readonly evidence_span_ids?: ReadonlyArray<string>;
  readonly leads_followed?: ReadonlyArray<EvidencePackLeadsFollowedItems>;
  readonly leads_rejected?: ReadonlyArray<EvidencePackLeadsRejectedItems>;
  readonly task_id: string;
  readonly trace_id: string;
}

export interface EvidencePackBudgetReport {
  readonly cost_usd?: number;
  readonly recovered_from_failures?: number;
  readonly redundant_fetches?: number;
  readonly tokens_in?: number;
  readonly tokens_out?: number;
  readonly tool_calls?: number;
  readonly wall_seconds?: number;
  readonly [key: string]: JsonValue;
}

export interface EvidencePackCoverage {
  readonly budget_exhausted?: boolean;
  readonly open_questions: ReadonlyArray<string>;
  readonly sources_checked: ReadonlyArray<string>;
  readonly sources_failed: ReadonlyArray<string>;
  readonly [key: string]: JsonValue;
}

export interface EvidencePackLeadsFollowedItems {
  readonly source?: string;
  readonly url?: string;
  readonly yielded_evidence?: boolean;
  readonly [key: string]: JsonValue;
}

export interface EvidencePackLeadsRejectedItems {
  readonly reason?: "published_after_as_of" | "robots_disallowed" | "paywalled" | "irrelevant" | "duplicate" | "rate_limited" | "undated_replay";
  readonly url?: string;
  readonly [key: string]: JsonValue;
}

export interface EvidenceSpan {
  readonly derives_from_evidence_id?: string | null;
  readonly document_version_id: string;
  readonly end_offset: number;
  readonly entailment: EvidenceSpanEntailment;
  readonly evidence_id: string;
  readonly independence_group?: string | null;
  readonly original_language?: string | null;
  readonly original_script?: string | null;
  readonly quoted_text: string;
  readonly source_authority_rank?: number | null;
  readonly start_offset: number;
  readonly translated_text?: string | null;
  readonly translation_provenance?: EvidenceSpanTranslationProvenance | null;
}

export interface EvidenceSpanEntailment {
  readonly judge_model: string;
  readonly judge_prompt_version: string;
  readonly judge_provider: string;
  readonly judged_against: "original" | "translation";
  readonly judged_at: string;
  readonly unsupported_qualifiers?: ReadonlyArray<string>;
  readonly verdict: "entailed" | "partially_entailed" | "not_entailed";
}

export interface EvidenceSpanProposal {
  readonly document_version_id: string;
  readonly end_offset: number;
  readonly evidence_id: string;
  readonly extractor_model: string;
  readonly extractor_provider: string;
  readonly extractor_version: string;
  readonly fetched_at: string;
  readonly offset_coordinate_system: "unicode_code_point";
  readonly offset_interval: "half_open";
  readonly prompt_version: string | null;
  readonly published_at: string | null;
  readonly published_at_unknown_reason: string | null;
  readonly quoted_text: string;
  readonly retrieval_context: DocumentVersionRetrievalContext;
  readonly source_id: string;
  readonly start_offset: number;
}

export interface EvidenceSpanTranslationProvenance {
  readonly at: string;
  readonly translator: string;
  readonly version: string;
}

export interface ExposureResult {
  readonly aggregation?: "sum_over_paths" | "max_single_path";
  readonly as_of: string;
  readonly computed_from: "postgres_cte" | "neo4j";
  readonly derivation_path: ReadonlyArray<ExposureResultDerivationPathItems>;
  readonly entity_id: string;
  readonly lower: number;
  readonly policy_version?: string | null;
  readonly topic: string;
  readonly unknown_segments?: ReadonlyArray<ExposureResultUnknownSegmentsItems>;
  readonly upper: number;
  readonly verdict?: "exposed" | "clear" | "indeterminate";
}

export interface ExposureResultDerivationPathItems {
  readonly evidence_ids?: ReadonlyArray<string>;
  readonly fact_id: string;
  readonly from_entity_id: string;
  readonly percentage?: number | null;
  readonly predicate: string;
  readonly to_entity_id: string;
  readonly [key: string]: JsonValue;
}

export interface ExposureResultUnknownSegmentsItems {
  readonly from_entity_id: string;
  readonly reason: "not_disclosed" | "source_ambiguous" | "not_yet_researched";
  readonly to_entity_id: string;
  readonly [key: string]: JsonValue;
}

export interface Fact {
  readonly change_op?: "create" | "retire" | "supersede";
  readonly confidence?: number | null;
  readonly date_unknown_reason?: "not_disclosed" | "source_ambiguous" | "not_yet_researched" | null;
  readonly evidence_ids: ReadonlyArray<string>;
  readonly extractor_version: string;
  readonly fact_id: string;
  readonly independence_groups?: ReadonlyArray<string>;
  readonly last_verified_at?: string | null;
  readonly object_id: string;
  readonly policy_version: string;
  readonly predicate: string;
  readonly qualifiers?: FactQualifiers;
  readonly recorded_from: string;
  readonly recorded_to?: string | null;
  readonly retirement_evidence_id?: string | null;
  readonly run_id?: string | null;
  readonly status: "accepted" | "retired" | "superseded";
  readonly subject_id: string;
  readonly taxonomy_version: string;
  readonly valid_from: string | null;
  readonly valid_to?: string | null;
  readonly version_no: number;
}

export interface FactQualifiers {
  readonly amount?: number | null;
  readonly amount_unknown_reason?: string | null;
  readonly authority?: string | null;
  readonly case_reference?: string | null;
  readonly country_basis?: "incorporation" | "headquarters" | "residence" | "nationality" | "operations" | null;
  readonly country_code?: string | null;
  readonly currency?: string | null;
  readonly enforcement_status?: "alleged" | "pending" | "decided" | "settled" | "appealed" | "reversed" | "lifted" | null;
  readonly instrument?: string | null;
  readonly interim?: boolean | null;
  readonly legal_basis?: string | null;
  readonly measure?: string | null;
  readonly percentage?: number | null;
  readonly percentage_unknown_reason?: string | null;
  readonly program?: string | null;
  readonly role_scope?: "group" | "entity" | "division" | "regional" | null;
  readonly role_title?: string | null;
  readonly transaction_reference?: string | null;
  readonly transaction_status?: "rumored" | "announced" | "signed" | "approved" | "completed" | "terminated" | null;
  readonly voting_rights?: number | null;
  readonly [key: string]: JsonValue;
}

export interface ImprovementProposal {
  readonly acceptance_scenario: string;
  readonly change_key: string;
  readonly created_at: string;
  readonly diagnostic_model: ImprovementProposalDiagnosticModel;
  readonly document_type: "improvement_proposal";
  readonly evidence_references: ReadonlyArray<string>;
  readonly expected_benefit: string;
  readonly owner_package: string;
  readonly proposal_id: string;
  readonly run_id: string;
  readonly schema_version: "1.0.0";
  readonly state: "proposed" | "accepted_for_review" | "rejected" | "expired";
}

export interface ImprovementProposalDiagnosticModel {
  readonly model: string;
  readonly provider: string;
  readonly version: string;
}

export interface KnowledgeProposal {
  readonly blockers: ReadonlyArray<string>;
  readonly decision: string;
  readonly findings: ReadonlyArray<KnowledgeProposalFindingsItems>;
  readonly ingestion_run_id: string | null;
  readonly proposal_hash: string;
  readonly rollback_plan: string;
  readonly run_id: string;
  readonly status: "proposed" | "approved" | "queued" | "ingesting" | "committed" | "dismissed" | "cancelled" | "failed" | "preparing" | "prepared" | "confirming" | "undoing" | "undone" | "cancelling";
  readonly transaction?: KnowledgeProposalTransaction | null;
}

export interface KnowledgeProposalDecision {
  readonly action: "prepare" | "approve" | "dismiss" | "confirm" | "cancel" | "undo";
  readonly batch_hash?: string | null;
  readonly proposal_hash: string;
}

export interface KnowledgeProposalFindingsItems {
  readonly document_version_id: string;
  readonly fetched_at: string;
  readonly ingestion_eligible: boolean;
  readonly published_at: string | null;
  readonly quote: string;
  readonly statement: string;
  readonly url: string;
}

export interface KnowledgeProposalTransaction {
  readonly batch_hash: string;
  readonly changes: ReadonlyArray<KnowledgeProposalTransactionChangesItems>;
  readonly decisions: ReadonlyArray<KnowledgeProposalTransactionDecisionsItems>;
  readonly error?: string | null;
  readonly expires_at: string;
  readonly follow_up_count: number;
  readonly graph_status: "pending" | "synced" | "not_applicable";
  readonly status: string;
}

export interface KnowledgeProposalTransactionChangesItems {
  readonly change_op?: string;
  readonly fact_id: string;
  readonly object_id: string;
  readonly predicate: string;
  readonly subject_id: string;
  readonly version_no: number;
  readonly [key: string]: JsonValue;
}

export interface KnowledgeProposalTransactionDecisionsItems {
  readonly [key: string]: JsonValue;
}

export interface M1ArtifactAssemblyBundle {
  readonly evidence_artifacts: ReadonlyArray<M1ArtifactAssemblyBundleEvidenceArtifact>;
  readonly observed_status: M1ArtifactAssemblyBundleObservedStatus;
  readonly public_evaluation_records: ReadonlyArray<RunMetrics>;
  readonly public_run_records: ReadonlyArray<M1ArtifactAssemblyBundlePublicRunRecord>;
  readonly run_envelope: RunEnvelope;
  readonly schema_version: "1.0.0";
}

export interface M1ArtifactAssemblyBundleDataset {
  readonly dataset_id: string;
  readonly dataset_version: string;
}

export interface M1ArtifactAssemblyBundleEvaluationScope {
  readonly quadrant: "\u2460" | "\u2461" | "\u2462" | "\u2463";
  readonly tier: "T0" | "T1" | "T2" | "T3";
}

export interface M1ArtifactAssemblyBundleEvidenceArtifact {
  readonly artifact_id: string;
  readonly content_base64: string;
  readonly digest: string;
  readonly digest_algorithm: "sha256";
  readonly evidence_id: string;
  readonly relative_path: string;
  readonly size_bytes: number;
}

export interface M1ArtifactAssemblyBundleEvidenceReference {
  readonly artifact_id: string;
  readonly digest: string;
  readonly digest_algorithm: "sha256";
  readonly evidence_id: string;
  readonly relative_path: string;
  readonly size_bytes: number;
}

export interface M1ArtifactAssemblyBundleFact {
  readonly evidence_refs: ReadonlyArray<M1ArtifactAssemblyBundleEvidenceReference>;
  readonly fact_id: string;
  readonly object_id: string;
  readonly percentage: number;
  readonly predicate: string;
  readonly subject_id: string;
}

export interface M1ArtifactAssemblyBundleObservedStatus {
  readonly config_hash: string;
  readonly dataset: M1ArtifactAssemblyBundleDataset;
  readonly evaluation_scope: ReadonlyArray<M1ArtifactAssemblyBundleEvaluationScope>;
  readonly run_envelope_digest: string;
  readonly run_id: string;
  readonly schema_version: "1.0.0";
  readonly semantic_digest: string;
  readonly state: "completed";
}

export interface M1ArtifactAssemblyBundlePublicRunRecord {
  readonly config_hash: string;
  readonly dataset: M1ArtifactAssemblyBundleDataset;
  readonly evaluation_scope: ReadonlyArray<M1ArtifactAssemblyBundleEvaluationScope>;
  readonly facts: ReadonlyArray<M1ArtifactAssemblyBundleFact>;
  readonly record_type: "profile";
  readonly run_id: string;
  readonly schema_version: "1.0.0";
  readonly semantic_digest: string;
}

export interface Mention {
  readonly candidate_entity_kind: "Company" | "Person" | "Address" | "BankAccount" | "PhoneNumber" | "RegistrationId" | "RiskTopic" | "Jurisdiction" | "CompanyGroup";
  readonly detector: MentionDetector;
  readonly document_version_id: string;
  readonly end_offset: number;
  readonly language: string;
  readonly mention_id: string;
  readonly offset_coordinate_system: "unicode_code_point";
  readonly offset_interval: "half_open";
  readonly run_id: string;
  readonly script: string;
  readonly start_offset: number;
  readonly surface_text: string;
}

export interface MentionDetector {
  readonly name: string;
  readonly version: string;
}

export interface ModelAssignment {
  readonly fallback_policy: "forbid";
  readonly model: string;
  readonly parameters: ModelAssignmentModelParameters;
  readonly prompt: ModelAssignmentPromptIdentity;
  readonly provider: string;
  readonly role: "adjudicator" | "extractor" | "judge" | "planner" | "researcher" | "resolver";
  readonly schema: ModelAssignmentSchemaIdentity;
  readonly version: string;
}

export interface ModelAssignmentModelParameters {
  readonly max_output_tokens: number;
  readonly seed: number;
  readonly temperature: number;
  readonly top_p: number;
}

export interface ModelAssignmentPromptIdentity {
  readonly path: string;
  readonly sha256: string;
  readonly version: string;
}

export interface ModelAssignmentSchemaIdentity {
  readonly id: string;
  readonly sha256: string;
  readonly version: string;
}

export type OutboxEvent = OutboxEventOutboxEvent | OutboxEventProjectionCheckpoint;

export interface OutboxEventFactAggregate {
  readonly aggregate_id: string;
  readonly aggregate_type: "fact";
  readonly fact_id: string;
  readonly fact_version: number;
}

export interface OutboxEventFactProjection {
  readonly fact_id: string;
  readonly fact_version: number;
  readonly kind: "fact_projection";
  readonly relationship: OutboxEventRelationshipProjection;
}

export interface OutboxEventFactVersionReference {
  readonly fact_id: string;
  readonly fact_version: number;
  readonly kind: "fact_version_reference";
}

export interface OutboxEventOutboxEvent {
  readonly aggregate: OutboxEventFactAggregate;
  readonly event_id: string;
  readonly event_type: "CREATE" | "RETIRE" | "SUPERSEDE";
  readonly idempotency_key: string;
  readonly kind: "outbox_event";
  readonly payload_digest: string;
  readonly payload_size_bytes: number;
  readonly position: number;
  readonly projection: OutboxEventFactVersionReference | OutboxEventFactProjection;
  readonly projection_version: string;
  readonly recorded_at: string;
  readonly run_id: string;
  readonly schema_version: string;
  readonly semantic_artifact_digest: string;
  readonly semantic_claim_key: string;
  readonly source_authority: "postgresql";
  readonly transaction_id: string;
}

export interface OutboxEventProjectionCheckpoint {
  readonly consumer_id: string;
  readonly kind: "projection_checkpoint";
  readonly last_applied_at: string | null;
  readonly last_applied_event_id: string | null;
  readonly last_applied_payload_digest: string | null;
  readonly last_applied_position: number;
  readonly projection_id: string;
  readonly projection_version: string;
  readonly rebuild_from_position: 0;
  readonly schema_version: string;
  readonly source_authority: "postgresql";
}

export interface OutboxEventRelationshipProjection {
  readonly object_id: string;
  readonly predicate: string;
  readonly state: "ACCEPTED" | "RETIRED" | "SUPERSEDED";
  readonly subject_id: string;
}

export interface PredicateDefinition {
  readonly authority_ranking: ReadonlyArray<string>;
  readonly category: "Parents" | "Ownership, Control & Organizational Structure" | "Leadership & Management" | "Facilitation & Support" | "Business Associates" | "Financial Relationships" | "Contact Information" | "Activities" | "Transactions";
  readonly creation_bar: "corroborated" | "single_authoritative";
  readonly direction_verb: string;
  readonly display_label: string;
  readonly object_types: ReadonlyArray<string>;
  readonly optional_qualifiers?: ReadonlyArray<string>;
  readonly predicate_id: string;
  readonly propagates_exposure?: "by_percentage" | "fully" | "not_at_all";
  readonly required_qualifiers?: ReadonlyArray<string>;
  readonly retirement_bar: "positive_evidence_only";
  readonly subject_types: ReadonlyArray<string>;
  readonly symmetric: boolean;
  readonly taxonomy_version: string;
  readonly temporal?: PredicateDefinitionTemporal;
}

export interface PredicateDefinitionTemporal {
  readonly valid_from_required?: boolean;
  readonly valid_to_nullable?: boolean;
}

export interface QueryAsk {
  readonly abstention_reason?: string | null;
  readonly as_of?: string;
  readonly assertions?: ReadonlyArray<QueryAskAssertion>;
  readonly citations?: ReadonlyArray<CitationChain>;
  readonly document_type?: "ASK_REQUEST" | "ASK_RESULT";
  readonly follow_up?: ReadonlyArray<string>;
  readonly missing_knowledge?: ReadonlyArray<string>;
  readonly outcome?: "answered" | "abstain";
  readonly question?: string;
  readonly schema_version?: "1.0.0";
  readonly scope?: ReadonlyArray<string>;
}

export interface QueryAskAssertion {
  readonly citations: ReadonlyArray<CitationChain>;
  readonly evidence_ids: ReadonlyArray<string>;
  readonly fact_ids: ReadonlyArray<string>;
  readonly text: string;
}

export interface QueryAskRequest {
  readonly as_of: string;
  readonly document_type: "ASK_REQUEST";
  readonly question: string;
  readonly schema_version: "1.0.0";
  readonly scope: ReadonlyArray<string>;
}

export interface QueryAskResult {
  readonly abstention_reason: string | null;
  readonly assertions: ReadonlyArray<QueryAskAssertion>;
  readonly citations?: ReadonlyArray<CitationChain>;
  readonly document_type: "ASK_RESULT";
  readonly follow_up: ReadonlyArray<string>;
  readonly missing_knowledge: ReadonlyArray<string>;
  readonly outcome: "answered" | "abstain";
  readonly schema_version: "1.0.0";
}

export type QueryDelta = QueryDeltaRequest | QueryDeltaResult;

export interface QueryDeltaChangeBase {
  readonly cause: "new_evidence" | "re_evaluation" | "policy_change" | "correction";
  readonly change_id: string;
  readonly change_type: "created" | "retired" | "superseded";
  readonly citations: ReadonlyArray<QueryDeltaCitation>;
  readonly detected_at: string;
  readonly effective_at: string | null;
  readonly effective_at_unknown_reason: null | string;
  readonly evidence_added: ReadonlyArray<string>;
  readonly extractor_version: string;
  readonly fact_after: QueryDeltaFactReference | null;
  readonly fact_before: QueryDeltaFactReference | null;
  readonly policy_version: string;
}

export interface QueryDeltaCitation {
  readonly evidence_id: string;
  readonly fact_id: string;
}

export interface QueryDeltaCoverage {
  readonly checked_source_ids: ReadonlyArray<string>;
  readonly overdue_source_ids: ReadonlyArray<string>;
  readonly unresolved: ReadonlyArray<QueryDeltaUnresolvedCoverage>;
}

export interface QueryDeltaFactReference {
  readonly fact_id: string;
  readonly version_no: number;
}

export interface QueryDeltaRequest {
  readonly from: string;
  readonly kind: "delta_request";
  readonly scope: QueryDeltaScope;
  readonly temporal_view: "world" | "belief";
  readonly to: string;
}

export interface QueryDeltaResult {
  readonly changes: ReadonlyArray<QueryDeltaChangeBase>;
  readonly coverage: QueryDeltaCoverage;
  readonly from: string;
  readonly kind: "delta_result";
  readonly outcome: "changes" | "no_supported_change";
  readonly scope: QueryDeltaScope;
  readonly temporal_view: "world" | "belief";
  readonly to: string;
  readonly unknowns: ReadonlyArray<QueryDeltaUnknown>;
}

export interface QueryDeltaScope {
  readonly entity_refs: ReadonlyArray<string>;
  readonly jurisdictions: ReadonlyArray<string>;
  readonly predicate_ids: ReadonlyArray<string>;
}

export interface QueryDeltaUnknown {
  readonly path: string;
  readonly reason: string;
}

export interface QueryDeltaUnresolvedCoverage {
  readonly reason: string;
  readonly subject_ref: string;
}

export interface QueryEntityProperties {
  readonly as_of?: string;
  readonly citations?: ReadonlyArray<QueryEntityPropertiesCitation>;
  readonly connection_groups?: ReadonlyArray<QueryEntityPropertiesConnectionGroup>;
  readonly designations?: ReadonlyArray<QueryEntityPropertiesDesignation>;
  readonly document_type: "ENTITY_PROPERTIES_REQUEST" | "ENTITY_PROPERTIES_RESULT";
  readonly entity?: QueryEntityPropertiesEntityHeader;
  readonly entity_ref?: string;
  readonly history?: ReadonlyArray<QueryEntityPropertiesHistoryEntry>;
  readonly properties?: ReadonlyArray<QueryEntityPropertiesProperty>;
  readonly schema_version: "1.0.0";
  readonly unresolved_candidates?: ReadonlyArray<QueryEntityPropertiesUnresolvedCandidate>;
}

export interface QueryEntityPropertiesCitation {
  readonly document_version_ref: string;
  readonly evidence_ids: ReadonlyArray<string>;
  readonly locator?: string | null;
  readonly retrieved_at: string;
  readonly source_name: string;
  readonly source_ref: string;
}

export interface QueryEntityPropertiesConnection {
  readonly carries_share?: boolean;
  readonly direction: "outbound" | "inbound";
  readonly evidence_ids: ReadonlyArray<string>;
  readonly fact_id: string;
  readonly neighbour_designation_status?: "none" | "designated" | "unresolved_candidate";
  readonly neighbour_label: string;
  readonly neighbour_ref: string;
  readonly neighbour_type: "Company" | "Person" | "Address" | "BankAccount" | "PhoneNumber" | "RegistrationId" | "RiskTopic" | "Jurisdiction" | "CompanyGroup";
  readonly percentage?: number;
  readonly percentage_unknown_reason?: string;
  readonly predicate: string;
  readonly predicate_label: string;
  readonly qualifiers?: FactQualifiers;
  readonly role_title?: string | null;
  readonly valid_from?: string | null;
  readonly valid_to?: string | null;
  readonly version_no: number;
}

export interface QueryEntityPropertiesConnectionGroup {
  readonly category: "Parents" | "Ownership, Control & Organizational Structure" | "Leadership & Management" | "Facilitation & Support" | "Business Associates" | "Financial Relationships" | "Contact Information" | "Activities" | "Transactions";
  readonly connections: ReadonlyArray<QueryEntityPropertiesConnection>;
  readonly count: number;
}

export interface QueryEntityPropertiesDesignation {
  readonly authority: string;
  readonly authority_label: string;
  readonly basis: "identifier_confirmed" | "analyst_asserted";
  readonly delisted_on?: string | null;
  readonly evidence_id: string;
  readonly identifier?: string | null;
  readonly listed_on?: string | null;
  readonly programme?: string | null;
}

export interface QueryEntityPropertiesEntityHeader {
  readonly designation_status: "none" | "designated" | "unresolved_candidate";
  readonly entity_ref: string;
  readonly entity_type: "Company" | "Person" | "Address" | "BankAccount" | "PhoneNumber" | "RegistrationId" | "RiskTopic" | "Jurisdiction" | "CompanyGroup";
  readonly identity_state: string;
  readonly jurisdiction?: string | null;
  readonly label: string;
  readonly label_evidence_id: string;
}

export interface QueryEntityPropertiesHistoryEntry {
  readonly change_cause?: string | null;
  readonly evidence_ids: ReadonlyArray<string>;
  readonly fact_id: string;
  readonly predicate: string;
  readonly predicate_label: string;
  readonly recorded_from: string;
  readonly recorded_to?: string | null;
  readonly status: "accepted" | "retired" | "superseded";
  readonly version_no: number;
}

export interface QueryEntityPropertiesProperty {
  readonly detail?: string | null;
  readonly evidence_id: string;
  readonly group: "names" | "addresses" | "identifiers" | "status" | "dates" | "roles";
  readonly key: string;
  readonly label: string;
  readonly valid_from?: string | null;
  readonly valid_to?: string | null;
  readonly value: string;
}

export interface QueryEntityPropertiesUnresolvedCandidate {
  readonly authority: string;
  readonly evidence_id: string;
  readonly label: string;
  readonly programme?: string | null;
  readonly reason: string;
}

export interface QueryNeighborhood {
  readonly as_of?: string;
  readonly depth?: number;
  readonly document_type: "NEIGHBORHOOD_REQUEST" | "NEIGHBORHOOD_RESULT";
  readonly edges?: ReadonlyArray<QueryNeighborhoodEdge>;
  readonly entity_ref?: string;
  readonly nodes?: ReadonlyArray<QueryNeighborhoodNode>;
  readonly schema_version: "1.1.0";
  readonly temporal_view?: "world" | "belief";
  readonly truncated?: boolean;
}

export interface QueryNeighborhoodEdge {
  readonly carries_share?: boolean;
  readonly direction_verb: string;
  readonly evidence_ids: ReadonlyArray<string>;
  readonly fact_id: string;
  readonly from_entity_ref: string;
  readonly percentage?: number;
  readonly percentage_unknown_reason?: string;
  readonly predicate: string;
  readonly predicate_category: "Parents" | "Ownership, Control & Organizational Structure" | "Leadership & Management" | "Facilitation & Support" | "Business Associates" | "Financial Relationships" | "Contact Information" | "Activities" | "Transactions";
  readonly predicate_label: string;
  readonly qualifiers?: FactQualifiers;
  readonly status: "accepted";
  readonly to_entity_ref: string;
  readonly valid_from: string | null;
  readonly valid_to: string | null;
  readonly version_no: number;
}

export interface QueryNeighborhoodNode {
  readonly designation_status: "none" | "designated" | "unresolved_candidate";
  readonly distance: number;
  readonly entity_ref: string;
  readonly entity_type: "Company" | "Person" | "Address" | "BankAccount" | "PhoneNumber" | "RegistrationId" | "RiskTopic" | "Jurisdiction" | "CompanyGroup";
  readonly identity_state: string;
  readonly jurisdiction?: string | null;
  readonly label: string;
  readonly label_evidence_id: string;
}

export interface QueryPath {
  readonly ambiguities?: ReadonlyArray<string>;
  readonly as_of?: string;
  readonly cycle?: QueryPathCycle | null;
  readonly document_type?: "PATH_REQUEST" | "PATH_RESULT";
  readonly exposure_derivation?: QueryPathExposureDerivation;
  readonly ordered_hops?: ReadonlyArray<QueryPathHop>;
  readonly outcome?: "determinate" | "ambiguous" | "cycle_detected";
  readonly schema_version?: "1.0.0";
  readonly source_entity_ref?: string;
  readonly target_entity_ref?: string;
  readonly temporal_view?: "world" | "belief";
  readonly weakest_hop?: number | null;
}

export interface QueryPathCycle {
  readonly [key: string]: JsonValue;
}

export interface QueryPathExposureDerivation {
  readonly contributing_hop_refs: ReadonlyArray<number>;
  readonly lower: number;
  readonly reason?: string | null;
  readonly status: "determinate" | "indeterminate";
  readonly upper: number;
}

export interface QueryPathHop {
  readonly citation_chain: CitationChain;
  readonly direction: string;
  readonly predicate: string;
  readonly valid_from: string | null;
  readonly valid_to: string | null;
}

export interface QueryPathRequest {
  readonly as_of: string;
  readonly document_type: "PATH_REQUEST";
  readonly schema_version: "1.0.0";
  readonly source_entity_ref: string;
  readonly target_entity_ref: string;
  readonly temporal_view: "world" | "belief";
}

export interface QueryPathResult {
  readonly ambiguities: ReadonlyArray<string>;
  readonly cycle: QueryPathResultCycle | null;
  readonly document_type: "PATH_RESULT";
  readonly exposure_derivation: QueryPathExposureDerivation;
  readonly ordered_hops: ReadonlyArray<QueryPathHop>;
  readonly outcome: "determinate" | "ambiguous" | "cycle_detected";
  readonly schema_version: "1.0.0";
  readonly weakest_hop: number | null;
}

export interface QueryPathResultCycle {
  readonly [key: string]: JsonValue;
}

export interface QueryProfile {
  readonly accepted_facts?: ReadonlyArray<QueryProfileAcceptedFact>;
  readonly as_of: string;
  readonly coverage?: QueryProfileCoverage;
  readonly document_type: "PROFILE_REQUEST" | "PROFILE_RESULT";
  readonly entity_ref: string;
  readonly exposure?: QueryProfileExposureSummary;
  readonly schema_version: "1.0.0";
  readonly unknowns?: ReadonlyArray<QueryProfileExplicitUnknown>;
}

export interface QueryProfileAcceptedFact {
  readonly citation_chain_refs: ReadonlyArray<string>;
  readonly fact: Fact;
}

export interface QueryProfileCoverage {
  readonly sources_checked: ReadonlyArray<string>;
  readonly sources_overdue: ReadonlyArray<string>;
  readonly unresolved: ReadonlyArray<string>;
}

export interface QueryProfileExplicitUnknown {
  readonly field: string;
  readonly reason: string;
  readonly value: null;
}

export interface QueryProfileExposureSummary {
  readonly derivation_path: ReadonlyArray<string>;
  readonly lower: number;
  readonly status: "determinate" | "indeterminate";
  readonly unknown_segments: ReadonlyArray<string>;
  readonly upper: number;
}

export interface QueryScreen {
  readonly as_of?: string;
  readonly document_type?: "SCREEN_REQUEST" | "SCREEN_RESULT";
  readonly entity_refs?: ReadonlyArray<string>;
  readonly rows?: ReadonlyArray<QueryScreenRow>;
  readonly schema_version?: "1.0.0";
  readonly topics?: ReadonlyArray<string>;
}

export interface QueryScreenCoverage {
  readonly sources_checked: ReadonlyArray<string>;
  readonly unresolved: ReadonlyArray<string>;
}

export interface QueryScreenExposure {
  readonly lower: number;
  readonly status: "determinate" | "indeterminate";
  readonly upper: number;
}

export interface QueryScreenRequest {
  readonly as_of: string;
  readonly document_type: "SCREEN_REQUEST";
  readonly entity_refs: ReadonlyArray<string>;
  readonly schema_version: "1.0.0";
  readonly topics: ReadonlyArray<string>;
}

export interface QueryScreenResult {
  readonly document_type: "SCREEN_RESULT";
  readonly rows: ReadonlyArray<QueryScreenRow>;
  readonly schema_version: "1.0.0";
}

export interface QueryScreenRow {
  readonly citations: ReadonlyArray<CitationChain>;
  readonly coverage: QueryScreenCoverage;
  readonly duplicate_of: number | null;
  readonly exposure: QueryScreenExposure;
  readonly input: string;
  readonly normalized_input: string | null;
  readonly outcome: "resolved" | "unresolved" | "duplicate" | "malformed";
  readonly priority: number | null;
}

export interface QuerySearch {
  readonly as_of?: string;
  readonly document_type: "SEARCH_REQUEST" | "SEARCH_RESULT";
  readonly kind_counts?: QuerySearchKindCounts;
  readonly limit?: number;
  readonly matches?: ReadonlyArray<QuerySearchSearchMatch>;
  readonly outcome?: "matched" | "no_match";
  readonly query?: string;
  readonly schema_version: "1.1.0";
}

export interface QuerySearchKindCounts {
  readonly [key: string]: number;
}

export interface QuerySearchSearchMatch {
  readonly alias_type: "legal_name" | "trade_name" | "former_name" | "abbreviation" | "transliteration" | "local_language";
  readonly designation_status: "none" | "designated" | "unresolved_candidate";
  readonly entity_ref: string;
  readonly entity_type: "Company" | "Person" | "Address" | "BankAccount" | "PhoneNumber" | "RegistrationId" | "RiskTopic" | "Jurisdiction" | "CompanyGroup";
  readonly evidence_id: string;
  readonly identity_state: string;
  readonly jurisdiction?: string | null;
  readonly label: string;
  readonly language?: string | null;
  readonly lei?: string | null;
  readonly score: number;
  readonly script: string;
  readonly valid_from?: string | null;
  readonly valid_to?: string | null;
}

export interface RecoveryCheckpoint {
  readonly archive: RecoveryCheckpointArchive;
  readonly artifact_root: RecoveryCheckpointArtifactRoot;
  readonly checkpoint_id: string;
  readonly cloud_publication: RecoveryCheckpointCloudPublication;
  readonly compatibility_verification: RecoveryCheckpointCompatibilityVerification;
  readonly config_hash: string;
  readonly copy_verification: RecoveryCheckpointCopyVerification;
  readonly created_at: string;
  readonly database_schema_version: string;
  readonly deletion_control: RecoveryCheckpointDeletionControl;
  readonly failure_domain: RecoveryCheckpointFailureDomain;
  readonly invalidation: null | RecoveryCheckpointInvalidation;
  readonly migration: RecoveryCheckpointMigration;
  readonly outbox_high_water_mark: number;
  readonly publication: RecoveryCheckpointPublication;
  readonly recovery_manifest_artifact_id: string;
  readonly restorable: boolean;
  readonly restore_verification: RecoveryCheckpointRestoreVerification;
  readonly run_envelope_schema_version: string;
  readonly run_id: string;
  readonly schema_version: string;
  readonly source_snapshot: RecoveryCheckpointSourceSnapshot;
  readonly status: "verified" | "invalidated";
  readonly verification: RecoveryCheckpointVerification;
  readonly world_clock: RecoveryCheckpointWorldClock;
}

export interface RecoveryCheckpointArchive {
  readonly archive_id: string;
  readonly created_at: string;
  readonly digest: string;
  readonly digest_algorithm: "sha256";
  readonly format: "postgresql_custom";
  readonly included_outbox_high_water_mark: number;
  readonly included_run_id: string;
  readonly included_run_state: "checkpointing";
  readonly media_type: "application/x-postgresql-custom-dump";
  readonly postgresql_version: string;
  readonly size_bytes: number;
}

export interface RecoveryCheckpointArtifact {
  readonly artifact_id: string;
  readonly artifact_type: "run_config" | "world_clock" | "source_snapshot" | "document" | "evidence" | "claimset" | "response_recording" | "trace_summary" | "semantic_artifact" | "deletion_manifest" | "deletion_catalog";
  readonly digest: string;
  readonly digest_algorithm: "sha256";
  readonly sequence: number;
  readonly size_bytes: number;
}

export interface RecoveryCheckpointArtifactRoot {
  readonly artifact_count: number;
  readonly artifact_root_id: string;
  readonly artifacts: ReadonlyArray<RecoveryCheckpointArtifact>;
  readonly closed_at: string;
  readonly digest_algorithm: "sha256";
  readonly required_artifact_ids: ReadonlyArray<string>;
  readonly root_digest: string;
  readonly storage_semantics: "immutable_content_addressed";
  readonly total_size_bytes: number;
}

export interface RecoveryCheckpointCloudPublication {
  readonly content_objects: ReadonlyArray<RecoveryCheckpointCloudPublicationContentObjectsItems>;
  readonly manifest_generation: number;
  readonly manifest_object_name: string;
  readonly manifest_published_last: true;
}

export interface RecoveryCheckpointCloudPublicationContentObjectsItems {
  readonly generation: number;
  readonly object_name: string;
  readonly read_back_verified: true;
  readonly sha256: string;
  readonly size_bytes: number;
}

export interface RecoveryCheckpointCompatibilityVerification {
  readonly contract_schema_compatible: true;
  readonly database_schema_compatible: true;
  readonly migration_set_compatible: true;
  readonly postgresql_version_compatible: true;
  readonly run_config_compatible: true;
  readonly status: "verified";
  readonly verified_at: string;
}

export interface RecoveryCheckpointCopyProof {
  readonly expected_digest: string;
  readonly expected_size_bytes: number;
  readonly object_id: string;
  readonly read_back_digest: string;
  readonly read_back_size_bytes: number;
  readonly result: "match";
}

export interface RecoveryCheckpointCopyVerification {
  readonly archive: RecoveryCheckpointCopyProof;
  readonly artifact_root: RecoveryCheckpointCopyProof;
  readonly artifacts: ReadonlyArray<RecoveryCheckpointCopyProof>;
  readonly copy_completed_at: string;
  readonly copy_started_at: string;
  readonly read_back_verified_at: string;
  readonly status: "verified";
}

export interface RecoveryCheckpointDeletionControl {
  readonly catalog_schema_version: string;
  readonly deletion_catalog_digest: string;
  readonly deletion_catalog_id: string;
  readonly deletion_manifest_digest: string;
  readonly deletion_manifest_id: string;
}

export interface RecoveryCheckpointEncryptionClaim {
  readonly encryption_id: string;
  readonly scheme: "apfs_encrypted" | "luks2" | "bitlocker" | "filevault";
  readonly status: "verified";
}

export interface RecoveryCheckpointFailureDomain {
  readonly covered_failures: ReadonlyArray<"process_or_container_failure" | "postgresql_or_colima_volume_loss" | "primary_host_disk_loss">;
  readonly gcs_target: RecoveryCheckpointFailureDomainGcsTarget;
  readonly kind: "gcs_primary_recovery";
}

export interface RecoveryCheckpointFailureDomainGcsTarget {
  readonly bucket_name: string;
  readonly encryption_scheme: "google_managed";
  readonly location: "EU";
  readonly project_id: string;
  readonly public_access_prevention: true;
  readonly uniform_bucket_level_access: true;
  readonly versioning_enabled: true;
}

export interface RecoveryCheckpointGraphRebuild {
  readonly semantic_equality_verified: true;
  readonly start_event_id: 0;
  readonly through_event_id: number;
}

export interface RecoveryCheckpointInvalidation {
  readonly authority_reference?: string;
  readonly category: "governed_deletion" | "artifact_integrity_failed" | "archive_integrity_failed" | "compatibility_failed" | "recovery_medium_failed";
  readonly code: string;
  readonly deletion_manifest_id?: string;
  readonly detail: string;
  readonly invalidated_at: string;
  readonly next_options: ReadonlyArray<RecoveryCheckpointNextOption>;
}

export interface RecoveryCheckpointMigration {
  readonly digest: string;
  readonly digest_algorithm: "sha256";
  readonly head_revision: string;
  readonly migration_set_id: string;
}

export interface RecoveryCheckpointNextOption {
  readonly action: "publish_clean_checkpoint" | "inspect_artifact" | "repair_checkpoint" | "remediate_compatibility" | "replace_recovery_medium";
  readonly description: string;
  readonly requires_authorization: boolean;
}

export interface RecoveryCheckpointPreflight {
  readonly capacity_sufficient: true;
  readonly checked_at: string;
  readonly encryption_verified: true;
  readonly physical_store_identity_verified: true;
  readonly status: "verified";
}

export interface RecoveryCheckpointPublication {
  readonly content_directory_synced_at: string;
  readonly content_publication_sequence: number;
  readonly manifest_closed_at: string;
  readonly manifest_digest: string;
  readonly manifest_digest_algorithm: "sha256";
  readonly manifest_directory_synced_at: string;
  readonly manifest_publication_sequence: number;
  readonly manifest_published_at: string;
  readonly manifest_published_last: true;
  readonly manifest_staged_at: string;
  readonly method: "conditional_create";
  readonly status: "published";
}

export interface RecoveryCheckpointRecoveryStore {
  readonly encryption: RecoveryCheckpointEncryptionClaim;
  readonly identity_basis: "os_physical_store_id" | "hardware_device_id";
  readonly medium_kind: "external_local_medium";
  readonly physical_store_id: string;
}

export interface RecoveryCheckpointRestoreVerification {
  readonly archive_restore_verified: true;
  readonly artifact_restore_verified: true;
  readonly deletion_catalog_verified: true;
  readonly fact_evidence_digests_verified: true;
  readonly graph_rebuild: RecoveryCheckpointGraphRebuild;
  readonly outbox_position_verified: true;
  readonly status: "verified";
  readonly verified_at: string;
}

export interface RecoveryCheckpointSourceSnapshot {
  readonly digest: string;
  readonly digest_algorithm: "sha256";
  readonly source_snapshot_id: string;
}

export interface RecoveryCheckpointStoreIdentity {
  readonly identity_basis: "os_physical_store_id" | "hardware_device_id";
  readonly medium_kind: "internal_disk";
  readonly physical_store_id: string;
}

export interface RecoveryCheckpointVerification {
  readonly archive_verified: true;
  readonly artifact_manifest_verified: true;
  readonly compatibility_verified: true;
  readonly read_back_verified: true;
  readonly restore_verified: true;
  readonly second_medium_verified: true;
  readonly status: "verified";
  readonly verified_at: string;
}

export interface RecoveryCheckpointWorldClock {
  readonly as_of: string;
  readonly digest: string;
  readonly digest_algorithm: "sha256";
  readonly mode: "live" | "replay" | "synthetic";
  readonly world_clock_id: string;
}

export interface ResearchGapPlan {
  readonly queries: ReadonlyArray<string>;
  readonly source_urls: ReadonlyArray<string>;
}

export interface ResearchGapReport {
  readonly answer: string;
  readonly findings: ReadonlyArray<ResearchGapReportFindingsItems>;
  readonly follow_up_queries: ReadonlyArray<string>;
  readonly open_questions: ReadonlyArray<string>;
}

export interface ResearchGapReportFindingsItems {
  readonly named_parties: ReadonlyArray<string>;
  readonly quote: string;
  readonly statement: string;
  readonly url: string;
}

export interface ResearchReport {
  readonly answer: string;
  readonly findings: ReadonlyArray<ResearchReportFindingsItems>;
  readonly follow_up_queries: ReadonlyArray<string>;
  readonly open_questions: ReadonlyArray<string>;
}

export interface ResearchReportFindingsItems {
  readonly quote: string;
  readonly statement: string;
  readonly url: string;
}

export interface ResearchRunRequest {
  readonly conversation_id: string | null;
  readonly coordinator_model_id?: string | null;
  readonly idempotency_key: string;
  readonly judge_model_id: string;
  readonly max_cost_usd: number | null;
  readonly max_documents: number;
  readonly max_seconds: number;
  readonly max_tasks?: number;
  readonly model_id: string;
  readonly output_mode: "preview" | "ingest";
  readonly parent_run_id: string | null;
  readonly question: string;
  readonly research_focus?: ReadonlyArray<"identity" | "roles" | "ownership" | "transactions" | "business" | "sanctions" | "enforcement" | "country">;
  readonly researcher_instructions?: string;
  readonly source_constraints?: ResearchRunRequestSourceConstraints;
  readonly source_mode: "urls" | "urls_web" | "web";
  readonly strategy: "focused" | "deep";
  readonly target_entity_ref?: string | null;
  readonly target_entity_type?: "Company" | "Person" | "Any";
  readonly urls: ReadonlyArray<string>;
  readonly workflow?: "research" | "brain";
}

export interface ResearchRunRequestSourceConstraints {
  readonly [key: string]: ResearchRunRequestSourceConstraintsAdditionalProperties;
}

export interface ResearchRunRequestSourceConstraintsAdditionalProperties {
  readonly expected_sha256?: string | null;
  readonly published_at?: string | null;
}

export interface ResearchTask {
  readonly allowed_sources: ReadonlyArray<string>;
  readonly as_of: string;
  readonly budget: ResearchTaskBudget;
  readonly entity_id?: string | null;
  readonly freshness_target_days?: number | null;
  readonly predicate_scope?: ReadonlyArray<string>;
  readonly question: string;
  readonly reason?: "overdue" | "detected_change" | "gap" | "contradiction" | "identity_ambiguity" | "targeted_followup";
  readonly run_id: string;
  readonly seed?: number | null;
  readonly task_id: string;
}

export interface ResearchTaskBudget {
  readonly max_cost_usd: number;
  readonly max_tokens_in: number;
  readonly max_tokens_out: number;
  readonly max_tool_calls: number;
  readonly max_wall_seconds: number;
  readonly [key: string]: JsonValue;
}

export interface ResolutionDecision {
  readonly abstain_reason?: string | null;
  readonly decided_at: string;
  readonly decider_version: string;
  readonly decision_id: string;
  readonly evidence_ids?: ReadonlyArray<string>;
  readonly left_ref: string;
  readonly method: "strong_identifier" | "contextual" | "manual" | "probabilistic";
  readonly outcome: "merge" | "distinct" | "abstain";
  readonly promotes_placeholder?: boolean | null;
  readonly reversible_snapshot?: ResolutionDecisionReversibleSnapshot | null;
  readonly right_ref: string;
  readonly signals?: ResolutionDecisionSignals;
}

export interface ResolutionDecisionReversibleSnapshot {
  readonly [key: string]: JsonValue;
}

export interface ResolutionDecisionSignals {
  readonly address_match?: boolean | null;
  readonly incorporation_date_match?: boolean | null;
  readonly jurisdiction_match?: boolean | null;
  readonly name_similarity?: number | null;
  readonly officer_overlap?: number | null;
  readonly shared_domain?: boolean | null;
  readonly shared_strong_identifier?: string | null;
  readonly temporal_plausible?: boolean | null;
}

export interface ReviewCase {
  readonly candidate_refs: ReadonlyArray<string>;
  readonly case_type: "ambiguous_identity" | "conflicting_claim" | "absence_observation";
  readonly created_at: string;
  readonly evidence_ids: ReadonlyArray<string>;
  readonly reason: string;
  readonly resolution_ref?: string | null;
  readonly review_case_id: string;
  readonly run_id: string;
  readonly schema_version: "1.0.0";
  readonly status: "open" | "resolved";
  readonly subject_refs: ReadonlyArray<string>;
}

export interface RichnessReport {
  readonly config_hash: string;
  readonly dataset_version: string;
  readonly document_type: "richness_report";
  readonly generated_at: string;
  readonly metrics: ReadonlyArray<RichnessReportRichnessMetric>;
  readonly ratchet_comparison: null | RichnessReportRatchetComparison;
  readonly report_id: string;
  readonly schema_version: "1.0.0";
  readonly snapshot_id: string;
  readonly violations: ReadonlyArray<RichnessReportInvariantViolation>;
}

export interface RichnessReportInvariantViolation {
  readonly count: number;
  readonly invariant_id: string;
  readonly references: ReadonlyArray<string>;
}

export interface RichnessReportRatchetChange {
  readonly direction: "higher" | "lower" | "equal" | "not_comparable";
  readonly metric_name: string;
}

export interface RichnessReportRatchetComparison {
  readonly changes: ReadonlyArray<RichnessReportRatchetChange>;
  readonly prior_report_id: string;
}

export interface RichnessReportRichnessMetric {
  readonly dimensions: RichnessReportRichnessMetricDimensions;
  readonly name: string;
  readonly quadrant: "\u2461";
  readonly tier: "T0";
  readonly unit: string;
  readonly value: number;
}

export interface RichnessReportRichnessMetricDimensions {
  readonly [key: string]: string;
}

export interface RubricVerdict {
  readonly evidence_sequences: ReadonlyArray<number>;
  readonly explanation: string;
  readonly score: number | null;
  readonly unable_to_grade: boolean;
}

export interface RunActivity {
  readonly at: string;
  readonly data: RunActivityData;
  readonly kind: string;
  readonly message: string;
  readonly role: string;
  readonly run_id: string;
  readonly sequence: number;
}

export interface RunActivityData {
  readonly [key: string]: JsonValue;
}

export interface RunConfig {
  readonly adjudication_policy: RunConfigAdjudicationPolicy;
  readonly budgets: RunConfigBudgets;
  readonly canonicalization_version: string;
  readonly config_hash: string;
  readonly extraction_policy: RunConfigExtractionPolicy;
  readonly model_assignments: ReadonlyArray<ModelAssignment>;
  readonly orchestration: RunConfigOrchestration;
  readonly recording: RunConfigRecording;
  readonly resolution_policy: RunConfigResolutionPolicy;
  readonly schema_version: string;
  readonly scope: RunConfigScope;
  readonly semaphores: RunConfigSemaphores;
  readonly software: RunConfigSoftware;
  readonly source_policy: RunConfigSourcePolicy;
  readonly storage: RunConfigStorage;
  readonly world_clock: WorldClock;
}

export interface RunConfigAdjudicationPolicy {
  readonly acceptance_threshold_bps: number;
  readonly adapter: string;
  readonly adapter_version: string;
  readonly evidence_bar_version: string;
  readonly minimum_independence_groups: number;
  readonly policy_version: string;
}

export interface RunConfigBudgets {
  readonly max_cost_microusd: number;
  readonly max_model_requests: number;
  readonly max_run_seconds: number;
  readonly max_source_requests: number;
  readonly max_task_seconds: number;
  readonly max_tokens: number;
}

export interface RunConfigClaimsetKeyManifest {
  readonly keys: ReadonlyArray<RunConfigClaimsetPublicKey>;
  readonly manifest_version: "1.0.0";
}

export interface RunConfigClaimsetPublicKey {
  readonly key_id: string;
  readonly public_key: string;
  readonly state: "active" | "retired" | "revoked";
  readonly valid_from: string;
  readonly valid_to: string | null;
}

export interface RunConfigExtractionPolicy {
  readonly adapter: string;
  readonly adapter_version: string;
  readonly max_claims_per_document: number;
  readonly policy_version: string;
  readonly predicate_registry_version: string;
}

export interface RunConfigOrchestration {
  readonly adapter: string;
  readonly adapter_version: string;
  readonly claimset_key_manifest: RunConfigClaimsetKeyManifest;
  readonly concurrency_mode: "deterministic" | "concurrent";
  readonly research_adapter: string;
  readonly research_adapter_version: string;
  readonly retry: RunConfigRetry;
}

export interface RunConfigRecording {
  readonly capture_responses: boolean;
  readonly format_version: string;
  readonly mode: "capture" | "replay";
  readonly network_policy: "allowlisted" | "deny";
  readonly on_miss: "capture" | "incomplete";
  readonly recording_set_digest: string;
}

export interface RunConfigResolutionPolicy {
  readonly abstain_below_bps: number;
  readonly adapter: string;
  readonly adapter_version: string;
  readonly merge_threshold_bps: number;
  readonly policy_version: string;
}

export interface RunConfigRetry {
  readonly backoff_ms: number;
  readonly jitter: "none" | "seeded";
  readonly max_attempts: number;
}

export interface RunConfigScope {
  readonly dataset_version: string;
  readonly feature_ids: ReadonlyArray<string>;
  readonly query_classes: ReadonlyArray<"ASK" | "DELTA" | "PATH" | "PROFILE" | "SCREEN">;
  readonly target_set_digest: string;
}

export interface RunConfigSemaphores {
  readonly global_research: number;
  readonly model_calls: number;
  readonly per_source: ReadonlyArray<RunConfigSourceSemaphore>;
}

export interface RunConfigSoftware {
  readonly code_commit: string;
  readonly dependency_lock_digest: string;
}

export interface RunConfigSourceAdapter {
  readonly adapter: string;
  readonly enabled: boolean;
  readonly version: string;
}

export interface RunConfigSourcePolicy {
  readonly adapters: ReadonlyArray<RunConfigSourceAdapter>;
  readonly denied_adapters: ReadonlyArray<string>;
  readonly policy_version: string;
  readonly snapshot_digest: string;
}

export interface RunConfigSourceSemaphore {
  readonly adapter: string;
  readonly max_concurrency: number;
  readonly requests_per_minute: number;
}

export interface RunConfigStorage {
  readonly adapter: string;
  readonly adapter_version: string;
  readonly mailbox_format_version: string;
  readonly migration_version: string;
  readonly projection_version: string;
}

export interface RunEnvelope {
  readonly artifacts: ReadonlyArray<RunEnvelopeArtifactReference>;
  readonly attempt_number: number;
  readonly budget: RunEnvelopeBudget;
  readonly code_commit: string;
  readonly config_hash: string;
  readonly coverage: RunEnvelopeCoverage;
  readonly execution: RunEnvelopeExecutionOneOf1 | RunEnvelopeExecutionOneOf2 | RunEnvelopeExecutionOneOf3 | RunEnvelopeExecutionOneOf4;
  readonly finished_at: null | string;
  readonly predecessor_run_id: null | string;
  readonly recorded_from: string;
  readonly recorded_to: null | string;
  readonly recording_sets: RunEnvelopeRecordingSets;
  readonly run_id: string;
  readonly schema_version: string;
  readonly semantic_projection: null | RunEnvelopeSemanticProjection;
  readonly source_snapshot: RunEnvelopeSourceSnapshot;
  readonly started_at: null | string;
  readonly state: RunEnvelopeRunStateOneOf1 | RunEnvelopeRunStateOneOf2 | RunEnvelopeRunStateOneOf3 | RunEnvelopeRunStateOneOf4 | RunEnvelopeRunStateOneOf5 | RunEnvelopeRunStateOneOf6 | RunEnvelopeRunStateOneOf7;
  readonly telemetry: RunEnvelopeAttemptTelemetry;
}

export interface RunEnvelopeArtifactReference {
  readonly artifact_id: string;
  readonly artifact_type: "semantic_artifact" | "recovery_manifest" | "claimset" | "coverage" | "score_report" | "graph_snapshot" | "trace_summary" | "recording_set" | "run_config" | "document" | "evidence";
  readonly digest: string;
  readonly digest_algorithm: "sha256";
  readonly size_bytes: number;
}

export interface RunEnvelopeAttemptTelemetry {
  readonly measured_cost_usd: number;
  readonly measured_latency_ms: number;
  readonly provider_request_ids: ReadonlyArray<string>;
  readonly trace_id: string;
}

export interface RunEnvelopeBudget {
  readonly exhausted_dimensions: ReadonlyArray<"tokens_in" | "tokens_out" | "cost_usd" | "tool_calls" | "wall_seconds" | "peak_fetches_per_source">;
  readonly limits: RunEnvelopeBudgetLimits;
  readonly status: "within_budget" | "exhausted";
  readonly usage: RunEnvelopeBudgetUsage;
}

export interface RunEnvelopeBudgetLimits {
  readonly max_cost_usd: number;
  readonly max_fetches_per_source: number;
  readonly max_tokens_in: number;
  readonly max_tokens_out: number;
  readonly max_tool_calls: number;
  readonly max_wall_seconds: number;
}

export interface RunEnvelopeBudgetUsage {
  readonly cost_usd: number;
  readonly peak_fetches_per_source: number;
  readonly tokens_in: number;
  readonly tokens_out: number;
  readonly tool_calls: number;
  readonly wall_seconds: number;
}

export interface RunEnvelopeCheckpointVerification {
  readonly artifact_digests_verified: true;
  readonly checkpoint_id: string;
  readonly closed_manifest_verified: true;
  readonly cloud_read_back_verified: true;
  readonly failure_domain: "gcs_primary_recovery";
  readonly manifest_published_last: true;
  readonly object_generations_verified: true;
  readonly postgres_archive_verified: true;
  readonly recovery_manifest_artifact_id: string;
  readonly target_verified: true;
  readonly transaction_high_water_durable: true;
  readonly verified_at: string;
}

export interface RunEnvelopeCoverage {
  readonly checked: number;
  readonly failed: number;
  readonly open_questions: ReadonlyArray<string>;
  readonly scope_total: number;
  readonly status: "not_started" | "in_progress" | "partial" | "incomplete" | "complete";
  readonly unresolved: number;
}

export interface RunEnvelopeCoverageImpact {
  readonly failed: number;
  readonly unresolved: number;
}

export interface RunEnvelopeExecutionOneOf1 {
  readonly mode: "live";
}

export interface RunEnvelopeExecutionOneOf2 {
  readonly mode: "synthetic";
}

export interface RunEnvelopeExecutionOneOf3 {
  readonly capture_of: RunEnvelopeExecutionOneOf3CaptureOf;
  readonly mode: "capture";
}

export interface RunEnvelopeExecutionOneOf3CaptureOf {
  readonly request_set_digest: string;
  readonly request_set_id: string;
}

export interface RunEnvelopeExecutionOneOf4 {
  readonly exact_recording_lookup: true;
  readonly live_fallback: false;
  readonly mode: "replay";
  readonly network_egress: "denied";
  readonly replay_of: string;
}

export interface RunEnvelopeFailure {
  readonly category: "recording_miss" | "budget_exhausted" | "artifact_integrity_failed" | "source_refused" | "model_failed" | "policy_rejected" | "commit_failed" | "projection_failed" | "checkpoint_failed" | "configuration_invalid" | "capability_denied";
  readonly code: string;
  readonly coverage_impact: RunEnvelopeCoverageImpact;
  readonly detail: string;
  readonly missing_request_hash?: string;
  readonly next_options: ReadonlyArray<RunEnvelopeNextOption>;
  readonly retryable: boolean;
  readonly stage: "planning" | "research" | "source" | "extraction" | "resolution" | "adjudication" | "commit" | "projection" | "checkpoint" | "replay" | "recovery";
}

export interface RunEnvelopeIsCheckpointing {
  readonly state: RunEnvelopeIsCheckpointingState;
  readonly [key: string]: JsonValue;
}

export interface RunEnvelopeIsCheckpointingState {
  readonly state: "checkpointing";
  readonly [key: string]: JsonValue;
}

export interface RunEnvelopeIsCompleted {
  readonly state: RunEnvelopeIsCompletedState;
  readonly [key: string]: JsonValue;
}

export interface RunEnvelopeIsCompletedState {
  readonly state: "completed";
  readonly [key: string]: JsonValue;
}

export interface RunEnvelopeIsIncompleteOrFailed {
  readonly state: RunEnvelopeIsIncompleteOrFailedState;
  readonly [key: string]: JsonValue;
}

export interface RunEnvelopeIsIncompleteOrFailedState {
  readonly state: "incomplete" | "failed";
  readonly [key: string]: JsonValue;
}

export interface RunEnvelopeIsPartial {
  readonly state: RunEnvelopeIsPartialState;
  readonly [key: string]: JsonValue;
}

export interface RunEnvelopeIsPartialState {
  readonly state: "partial";
  readonly [key: string]: JsonValue;
}

export interface RunEnvelopeIsPlanned {
  readonly state: RunEnvelopeIsPlannedState;
  readonly [key: string]: JsonValue;
}

export interface RunEnvelopeIsPlannedState {
  readonly state: "planned";
  readonly [key: string]: JsonValue;
}

export interface RunEnvelopeIsRunning {
  readonly state: RunEnvelopeIsRunningState;
  readonly [key: string]: JsonValue;
}

export interface RunEnvelopeIsRunningState {
  readonly state: "running";
  readonly [key: string]: JsonValue;
}

export interface RunEnvelopeNextOption {
  readonly action: "authorized_capture" | "resume_next_run" | "inspect_artifact" | "retry" | "change_config" | "repair_checkpoint" | "investigate_source" | "reduce_scope" | "abort";
  readonly description: string;
  readonly requires_authorization: boolean;
}

export interface RunEnvelopeRecordingSet {
  readonly digest: string;
  readonly digest_algorithm: "sha256";
  readonly recording_count: number;
  readonly recording_set_id: string;
}

export interface RunEnvelopeRecordingSets {
  readonly model: RunEnvelopeRecordingSet;
  readonly source: RunEnvelopeRecordingSet;
}

export interface RunEnvelopeRunStateOneOf1 {
  readonly state: "planned";
}

export interface RunEnvelopeRunStateOneOf2 {
  readonly state: "running";
}

export interface RunEnvelopeRunStateOneOf3 {
  readonly failures: ReadonlyArray<RunEnvelopeFailure>;
  readonly state: "partial";
}

export interface RunEnvelopeRunStateOneOf4 {
  readonly failures: ReadonlyArray<RunEnvelopeFailure>;
  readonly state: "incomplete";
}

export interface RunEnvelopeRunStateOneOf5 {
  readonly failures: ReadonlyArray<RunEnvelopeFailure>;
  readonly state: "failed";
}

export interface RunEnvelopeRunStateOneOf6 {
  readonly checkpoint_id: string;
  readonly state: "checkpointing";
  readonly verification_state: "pending";
}

export interface RunEnvelopeRunStateOneOf7 {
  readonly checkpoint_verification: RunEnvelopeCheckpointVerification;
  readonly state: "completed";
}

export interface RunEnvelopeSemanticProjection {
  readonly artifact_id: string;
  readonly canonicalization: "RFC8785";
  readonly digest_algorithm: "sha256";
  readonly projection_version: string;
  readonly semantic_digest: string;
}

export interface RunEnvelopeSourceSnapshot {
  readonly digest: string;
  readonly digest_algorithm: "sha256";
  readonly snapshot_id: string;
}

export interface RunMetrics {
  readonly config_hash: string;
  readonly dataset: RunMetricsDatasetIdentity;
  readonly evaluation_completed_at: string;
  readonly evaluation_started_at: string;
  readonly metrics: ReadonlyArray<RunMetricsMetric>;
  readonly run_id: string;
  readonly schema_version: string;
}

export interface RunMetricsBooleanValue {
  readonly kind: "boolean";
  readonly value: boolean;
}

export interface RunMetricsDatasetIdentity {
  readonly dataset_id: string;
  readonly dataset_version: string;
}

export interface RunMetricsMetric {
  readonly artifact_refs: ReadonlyArray<string>;
  readonly direction: "higher_is_better" | "lower_is_better" | "target" | "descriptive";
  readonly evidence_refs: ReadonlyArray<string>;
  readonly metric_name: string;
  readonly metric_version: string;
  readonly quadrant: "\u2460" | "\u2461" | "\u2462" | "\u2463";
  readonly sample_count: number;
  readonly tier: "T0" | "T1" | "T2" | "T3";
  readonly unit: string;
  readonly value: RunMetricsNumberValue | RunMetricsSeriesValue | RunMetricsBooleanValue | RunMetricsTextValue | RunMetricsUnavailableValue;
}

export interface RunMetricsNumberValue {
  readonly kind: "number";
  readonly value: number;
}

export interface RunMetricsSeriesPoint {
  readonly period: string;
  readonly value: number;
}

export interface RunMetricsSeriesValue {
  readonly kind: "series";
  readonly points: ReadonlyArray<RunMetricsSeriesPoint>;
}

export interface RunMetricsTextValue {
  readonly kind: "text";
  readonly value: string;
}

export interface RunMetricsUnavailableValue {
  readonly kind: "unavailable";
  readonly reason: string;
}

export interface RuntimeBinding {
  readonly binding_id: string;
  readonly config_hash: string;
  readonly document_type: "runtime_binding";
  readonly fallback_policy: "forbid";
  readonly model: string;
  readonly model_version: string;
  readonly provider: string;
  readonly role: "planner" | "extractor" | "judge" | "self_review";
  readonly schema_version: "1.0.0";
  readonly transport: RuntimeBindingRuntimeTransport;
}

export interface RuntimeBindingModelExecutionFailure {
  readonly detail: string;
  readonly kind: "unavailable" | "unauthenticated" | "quota" | "timeout" | "malformed" | "tool_event" | "provider_error" | "policy_violation";
}

export interface RuntimeBindingModelExecutionOutcome {
  readonly binding_id: string;
  readonly document_type: "model_execution_outcome";
  readonly failure?: RuntimeBindingModelExecutionFailure;
  readonly finished_at: string;
  readonly request_id: string;
  readonly role: "planner" | "extractor" | "judge" | "self_review";
  readonly run_id: string;
  readonly schema_version: "1.0.0";
  readonly started_at: string;
  readonly success?: RuntimeBindingModelExecutionSuccess;
}

export interface RuntimeBindingModelExecutionSuccess {
  readonly provider_request_id: null | string;
  readonly response: RuntimeBindingModelExecutionSuccessResponse;
  readonly usage: null | RuntimeBindingModelUsage;
  readonly usage_unknown_reason: null | string;
}

export interface RuntimeBindingModelExecutionSuccessResponse {
  readonly [key: string]: JsonValue;
}

export interface RuntimeBindingModelUsage {
  readonly input_tokens: number;
  readonly output_tokens: number;
}

export interface RuntimeBindingRuntimeTransport {
  readonly executable: null | string;
  readonly executable_version: null | string;
  readonly kind: "litellm" | "codex_cli" | "claude_cli";
  readonly max_output_bytes: number;
  readonly request_limit: number;
  readonly structured_output_mode: "response_schema" | "output_schema" | "json_schema";
  readonly timeout_seconds: number;
  readonly token_limit: number;
  readonly tool_policy: "forbid";
}

export interface SimScenario {
  readonly entities: ReadonlyArray<SimScenarioFictionalEntity>;
  readonly expected_label_source: SimScenarioExpectedLabelSource;
  readonly injections: ReadonlyArray<SimScenarioInjection>;
  readonly scenario_digest: string;
  readonly scenario_id: string;
  readonly scenario_version: string;
  readonly schema_version: "1.0.0";
  readonly simulated_date: string;
  readonly source_snapshot: SimScenarioSourceSnapshot;
  readonly world_clock: WorldClock;
}

export interface SimScenarioExpectedLabelSource {
  readonly access_scope: "evaluator_only";
  readonly artifact_id: string;
  readonly kind: "synthetic_oracle";
  readonly schema_version: "1.0.0";
  readonly sha256: string;
}

export interface SimScenarioFictionalEntity {
  readonly entity_id: string;
  readonly fictional: true;
  readonly fixture_ref: string;
  readonly fixture_sha256: string;
}

export interface SimScenarioInjection {
  readonly affected_entity_ids: ReadonlyArray<string>;
  readonly document_version_ids: ReadonlyArray<string>;
  readonly fixture_sha256: string;
  readonly injection_id: string;
  readonly kind: "contradiction" | "ownership_threshold_crossing" | "retraction" | "name_change" | "near_name_collision" | "source_dark" | "syndicated_content" | "announced_not_completed";
  readonly occurs_at: string;
  readonly sequence: number;
}

export interface SimScenarioSourceSnapshot {
  readonly document_version_ids: ReadonlyArray<string>;
  readonly generated_at: string;
  readonly schema_version: "1.0.0";
  readonly sha256: string;
  readonly snapshot_id: string;
  readonly snapshot_version: string;
  readonly source_ids: ReadonlyArray<string>;
}

export interface Source {
  readonly adapter: SourceAdapter | null;
  readonly coverage: SourceCoverage;
  readonly eligibility: SourceEligibility;
  readonly independence: SourceIndependence;
  readonly kind: "registry" | "filing_system" | "government_list" | "exchange" | "company_publication" | "news" | "website" | "search" | "reference_aggregator";
  readonly legal: SourceLegal;
  readonly name: string;
  readonly predicate_authority: ReadonlyArray<SourcePredicateAuthorityItems>;
  readonly source_id: string;
  readonly source_key: string;
  readonly source_version: number;
  readonly status: SourceStatus;
  readonly validity: SourceValidity;
}

export interface SourceAdapter {
  readonly adapter_id: string;
  readonly adapter_version: string;
  readonly transport: "rest" | "html" | "rss" | "bulk_download" | "file" | "search";
}

export interface SourceApprovalRequest {
  readonly confirmed: true;
  readonly domain: string;
  readonly expires_at: string | null;
  readonly original_publication_confirmed: true;
  readonly permission_basis: string;
  readonly predicates: ReadonlyArray<string>;
  readonly publisher_domain: string;
  readonly retention: "project_lifetime";
  readonly reviewer: string;
  readonly terms_url: string;
}

export interface SourceCoverage {
  readonly jurisdiction_scope: "global" | "explicit" | "unknown";
  readonly jurisdiction_unknown_reason: string | null;
  readonly jurisdictions: ReadonlyArray<"AD" | "AE" | "AF" | "AG" | "AI" | "AL" | "AM" | "AO" | "AQ" | "AR" | "AS" | "AT" | "AU" | "AW" | "AX" | "AZ" | "BA" | "BB" | "BD" | "BE" | "BF" | "BG" | "BH" | "BI" | "BJ" | "BL" | "BM" | "BN" | "BO" | "BQ" | "BR" | "BS" | "BT" | "BV" | "BW" | "BY" | "BZ" | "CA" | "CC" | "CD" | "CF" | "CG" | "CH" | "CI" | "CK" | "CL" | "CM" | "CN" | "CO" | "CR" | "CU" | "CV" | "CW" | "CX" | "CY" | "CZ" | "DE" | "DJ" | "DK" | "DM" | "DO" | "DZ" | "EC" | "EE" | "EG" | "EH" | "ER" | "ES" | "ET" | "FI" | "FJ" | "FK" | "FM" | "FO" | "FR" | "GA" | "GB" | "GD" | "GE" | "GF" | "GG" | "GH" | "GI" | "GL" | "GM" | "GN" | "GP" | "GQ" | "GR" | "GS" | "GT" | "GU" | "GW" | "GY" | "HK" | "HM" | "HN" | "HR" | "HT" | "HU" | "ID" | "IE" | "IL" | "IM" | "IN" | "IO" | "IQ" | "IR" | "IS" | "IT" | "JE" | "JM" | "JO" | "JP" | "KE" | "KG" | "KH" | "KI" | "KM" | "KN" | "KP" | "KR" | "KW" | "KY" | "KZ" | "LA" | "LB" | "LC" | "LI" | "LK" | "LR" | "LS" | "LT" | "LU" | "LV" | "LY" | "MA" | "MC" | "MD" | "ME" | "MF" | "MG" | "MH" | "MK" | "ML" | "MM" | "MN" | "MO" | "MP" | "MQ" | "MR" | "MS" | "MT" | "MU" | "MV" | "MW" | "MX" | "MY" | "MZ" | "NA" | "NC" | "NE" | "NF" | "NG" | "NI" | "NL" | "NO" | "NP" | "NR" | "NU" | "NZ" | "OM" | "PA" | "PE" | "PF" | "PG" | "PH" | "PK" | "PL" | "PM" | "PN" | "PR" | "PS" | "PT" | "PW" | "PY" | "QA" | "RE" | "RO" | "RS" | "RU" | "RW" | "SA" | "SB" | "SC" | "SD" | "SE" | "SG" | "SH" | "SI" | "SJ" | "SK" | "SL" | "SM" | "SN" | "SO" | "SR" | "SS" | "ST" | "SV" | "SX" | "SY" | "SZ" | "TC" | "TD" | "TF" | "TG" | "TH" | "TJ" | "TK" | "TL" | "TM" | "TN" | "TO" | "TR" | "TT" | "TV" | "TW" | "TZ" | "UA" | "UG" | "UM" | "US" | "UY" | "UZ" | "VA" | "VC" | "VE" | "VG" | "VI" | "VN" | "VU" | "WF" | "WS" | "YE" | "YT" | "ZA" | "ZM" | "ZW">;
  readonly language_unknown_reason: string | null;
  readonly languages: ReadonlyArray<string>;
}

export interface SourceEligibility {
  readonly policy_version: string;
  readonly producer_use: "evidence" | "lead_only" | "forbidden";
  readonly reason: string;
  readonly source_class: "primary" | "corroborating" | "discovery" | "reference";
}

export interface SourceIndependence {
  readonly assessment_method: "declared" | "attribution" | "content_similarity" | "unknown";
  readonly derivation: "origin" | "mirror" | "syndicated" | "aggregated" | "unknown";
  readonly derived_from_source_ids: ReadonlyArray<string>;
  readonly independence_group: string | null;
  readonly origin_source_ids: ReadonlyArray<string>;
  readonly policy_version: string;
  readonly source_family: string | null;
  readonly state: "known" | "unknown";
  readonly unknown_reason: string | null;
}

export interface SourceLegal {
  readonly access: SourceLegalAccess;
  readonly licence: SourceLegalLicence;
  readonly robots: SourceLegalRobots;
  readonly terms: SourceLegalTerms;
}

export interface SourceLegalAccess {
  readonly classification: "public";
  readonly content_login_required: false;
  readonly terms_url: string;
}

export interface SourceLegalLicence {
  readonly attribution_required: boolean | null;
  readonly identifier: string | null;
  readonly name: string | null;
  readonly redistribution: "permitted" | "citation_only" | "metadata_only" | "restricted" | "unknown";
  readonly retention: "project_lifetime" | "evidence_spans_only" | "metadata_only" | "restricted" | "unknown";
  readonly state: "known" | "unknown";
  readonly terms_url: string | null;
  readonly unknown_reason: string | null;
}

export interface SourceLegalRobots {
  readonly checked_at: string | null;
  readonly state: "respected" | "not_applicable" | "disallowed" | "unknown";
  readonly unknown_reason: string | null;
  readonly user_agent: string | null;
}

export interface SourceLegalTerms {
  readonly reviewed_at: string | null;
  readonly status: "accepted" | "restricted" | "rejected" | "unknown";
  readonly unknown_reason: string | null;
  readonly url: string | null;
  readonly version: string | null;
}

export interface SourcePolicyEntry {
  readonly domain: string;
  readonly origin: "built_in" | "configured" | "custom";
  readonly policy_id: string;
  readonly request: SourceApprovalRequest | null;
  readonly reviewed_at: string | null;
  readonly revocation_reason: string | null;
  readonly revoked_at: string | null;
  readonly revoked_by: string | null;
  readonly source_id: string;
  readonly status: "active" | "revoked" | "expired" | "restricted";
  readonly terms_url: string | null;
}

export interface SourcePredicateAuthorityItems {
  readonly authority: "authoritative" | "corroborating";
  readonly predicate: string;
}

export interface SourceRevocationRequest {
  readonly reason: string;
  readonly reviewer: string;
}

export interface SourceStatus {
  readonly reason: string | null;
  readonly state: "active" | "ineligible" | "suspended" | "retired";
}

export interface SourceValidity {
  readonly valid_from: string | null;
  readonly valid_from_unknown_reason: string | null;
  readonly valid_to: string | null;
  readonly valid_to_state: "open" | "known" | "unknown";
  readonly valid_to_unknown_reason: string | null;
}

export interface TraceSummary {
  readonly adapter: string;
  readonly agent: "producer" | "committer";
  readonly config_hash: string;
  readonly duration_ms: number;
  readonly ended_at: string;
  readonly entity_id: string;
  readonly error: TraceSummaryError | null;
  readonly measurements: ReadonlyArray<TraceSummaryMeasurement>;
  readonly outcome: "success" | "partial" | "failed";
  readonly prompt_version: string;
  readonly references: TraceSummaryReferences;
  readonly role: "adjudicator" | "extractor" | "judge" | "planner" | "researcher" | "resolver";
  readonly root_span_id: string;
  readonly run_id: string;
  readonly schema_version: string;
  readonly sim_date: string;
  readonly spans: ReadonlyArray<TraceSummarySpanSummary>;
  readonly started_at: string;
  readonly tool_name: string | null;
  readonly trace_id: string;
  readonly usage: ReadonlyArray<TraceSummaryModelUsage>;
}

export interface TraceSummaryError {
  readonly category: "artifact_integrity_failed" | "budget_exhausted" | "capability_denied" | "checkpoint_failed" | "commit_failed" | "configuration_invalid" | "model_failed" | "policy_rejected" | "projection_failed" | "recording_miss" | "source_refused";
  readonly code: string;
  readonly retryable: boolean;
  readonly stage: "adjudication" | "checkpoint" | "commit" | "extraction" | "planning" | "projection" | "recovery" | "replay" | "research" | "resolution" | "source";
}

export interface TraceSummaryMeasurement {
  readonly measurement_name: string;
  readonly measurement_version: string;
  readonly quadrant: "\u2460" | "\u2461" | "\u2462" | "\u2463";
  readonly sample_count: number;
  readonly tier: "T0" | "T1" | "T2" | "T3";
  readonly unit: string;
  readonly value: number;
}

export interface TraceSummaryModelUsage {
  readonly calls: number;
  readonly cost_usd: number;
  readonly latency_ms: number;
  readonly model: string;
  readonly model_version: string;
  readonly provider: string;
  readonly tokens_in: number;
  readonly tokens_out: number;
}

export interface TraceSummaryReferences {
  readonly artifact_ids: ReadonlyArray<string>;
  readonly evidence_ids: ReadonlyArray<string>;
  readonly source_ids: ReadonlyArray<string>;
}

export interface TraceSummarySpanSummary {
  readonly adapter: string;
  readonly agent: "producer" | "committer";
  readonly config_hash: string;
  readonly cost_usd: number;
  readonly duration_ms: number;
  readonly ended_at: string;
  readonly entity_id: string;
  readonly error: TraceSummaryError | null;
  readonly latency_ms: number;
  readonly model: string | null;
  readonly model_version: string | null;
  readonly operation: string;
  readonly outcome: "success" | "partial" | "failed";
  readonly parent_span_id: string | null;
  readonly prompt_version: string | null;
  readonly provider: string | null;
  readonly role: "adjudicator" | "extractor" | "judge" | "planner" | "researcher" | "resolver";
  readonly run_id: string;
  readonly sequence: number;
  readonly sim_date: string;
  readonly span_id: string;
  readonly started_at: string;
  readonly tokens_in: number;
  readonly tokens_out: number;
  readonly tool_name: string | null;
  readonly trace_id: string;
}

export interface WatchTarget {
  readonly cadence_days: number;
  readonly consecutive_empty: number;
  readonly consecutive_failures: number;
  readonly next_check_at: string | null;
  readonly predicate_scope: ReadonlyArray<string>;
  readonly priority: WatchTargetPriority;
  readonly recorded_from: string;
  readonly recorded_to: string | null;
  readonly source_policy: WatchTargetSourcePolicy;
  readonly status: WatchTargetStatusOneOf1 | WatchTargetStatusOneOf2 | WatchTargetStatusOneOf3 | WatchTargetStatusOneOf4;
  readonly target: WatchTargetTargetOneOf1 | WatchTargetTargetOneOf2 | WatchTargetTargetOneOf3;
  readonly valid_from: string | null;
  readonly valid_from_unknown_reason: string | null;
  readonly valid_to: string | null;
  readonly verification: WatchTargetVerificationOneOf1 | WatchTargetVerificationOneOf2 | WatchTargetVerificationOneOf3;
  readonly watch_target_id: string;
  readonly yield_score: number;
}

export interface WatchTargetPriority {
  readonly rank: number;
  readonly reason: string;
}

export interface WatchTargetSourcePolicy {
  readonly hash_algorithm: "sha256";
  readonly policy_hash: string;
  readonly policy_id: string;
}

export interface WatchTargetStatusOneOf1 {
  readonly state: "active";
}

export interface WatchTargetStatusOneOf2 {
  readonly demoted_at: string;
  readonly reason: string;
  readonly state: "demoted";
}

export interface WatchTargetStatusOneOf3 {
  readonly backoff_until: string;
  readonly quarantined_at: string;
  readonly reason: string;
  readonly state: "quarantined";
}

export interface WatchTargetStatusOneOf4 {
  readonly reason: "operator_deactivated" | "portfolio_removed" | "source_decommissioned" | "superseded" | "target_deceased" | "target_dissolved" | "watch_scope_completed";
  readonly state: "ended";
}

export interface WatchTargetTargetOneOf1 {
  readonly kind: "company";
  readonly party_id: string;
}

export interface WatchTargetTargetOneOf2 {
  readonly kind: "person";
  readonly party_id: string;
}

export interface WatchTargetTargetOneOf3 {
  readonly kind: "portfolio";
  readonly portfolio_id: string;
}

export interface WatchTargetVerificationOneOf1 {
  readonly reason: "not_yet_checked";
  readonly state: "never_checked";
}

export interface WatchTargetVerificationOneOf2 {
  readonly last_verified_at: string;
  readonly state: "verified";
}

export interface WatchTargetVerificationOneOf3 {
  readonly reason: string;
  readonly state: "unknown";
}

export interface WorkbenchRun {
  readonly config_hash: string;
  readonly created_at: string;
  readonly error: string | null;
  readonly execution_config?: WorkbenchRunExecutionConfig | null;
  readonly request: ResearchRunRequest;
  readonly result: WorkbenchRunResult | null;
  readonly run_id: string;
  readonly status: "queued" | "running" | "completed" | "partial" | "failed" | "cancelled";
  readonly updated_at: string;
}

export interface WorkbenchRunExecutionConfig {
  readonly [key: string]: JsonValue;
}

export interface WorkbenchRunResult {
  readonly [key: string]: JsonValue;
}

export interface WorldClock {
  readonly as_of: string;
  readonly mode: "live" | "replay" | "synthetic";
  readonly provenance: WorldClockProvenance;
  readonly schema_version: "1.0.0";
  readonly seed: number;
}

export interface WorldClockProvenance {
  readonly kind: "injected" | "recording" | "scenario";
  readonly reference: string;
  readonly version: string;
}
