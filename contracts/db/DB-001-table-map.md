# DB-001 — Table map

**Status:** Accepted · Postgres is the system of record ([ARC-004](../../docs/architecture.md)).

## Identity
| Table | Key columns |
|---|---|
| `entities` | `internal_id`, `type`, `identity_state` (resolved\|candidate\|placeholder), `created_from`, `created_to` |
| `entity_identifiers` | `entity_id`, `namespace` (lei\|cik\|uk_ch\|uscc\|…), `value`, `jurisdiction`, `evidence_id`. Registry ids are `(namespace, value, jurisdiction)` — never the bare number. |
| `entity_aliases` | `entity_id`, `text`, `script`, `language`, `translit_key`, `alias_type`, `valid_from`, `valid_to`, `evidence_id` |
| `resolution_decisions` | `left_id`, `right_id`, `outcome` (merge\|distinct\|**abstain**), `method`, `evidence_ids`, `decided_at`, `decider_version` |

## Evidence
| Table | Key columns |
|---|---|
| `sources` | `source_id`, `kind`, `authority_profile`, `licence`, `terms_url` ([CON-003](../../docs/constraints/CON-003-data-licensing.md)) |
| `documents` | `document_id`, `source_id`, `url`, `first_seen_at` |
| `document_versions` | `document_version_id`, `document_id`, `sha256`, `blob_path`, `fetched_at`, `published_at`, `retrieval_method`, `http_status` |
| `evidence_spans` | per `evidence.schema.json`, plus `independence_group`, `derives_from_evidence_id` |
| `evidence_independence_groups` | `group_id`, `basis` (syndication\|same_owner\|registry_mirror\|independent) |

## Knowledge
| Table | Key columns |
|---|---|
| `claims` | `claim_id`, `subject_ref`, `predicate`, `object_ref`, `qualifiers`, `run_id`, `extractor_version`, `prompt_version` |
| `claim_evidence` | `claim_id`, `evidence_id` |
| `decision_events` | `decision_id`, `claim_id`, `outcome` (accept\|reject\|review), `reason_code`, `policy_version`, `decided_at`, `adjudicator_model` |
| `fact_versions` | per `fact.schema.json`. **Exclusion constraint on `(fact_id, tstzrange(recorded_from, recorded_to))`.** |
| `absence_observations` | `entity_id`, `predicate`, `observed_at`, `source_id`, `note`. **Never retires a fact** ([DOM-003](../../docs/10-domain/DOM-003-temporal-model.md)). |

## Risk
`risk_topics` (hierarchical) · `topic_propagation_rules` (which predicates propagate, and how) ·
`regulatory_status` (`entity_id`, `jurisdiction`, `list_name`, `programme`, `status`, `listed_at`, `delisted_at`, `evidence_id`)

## Operations
`watch_targets` (yield score, consecutive_empty, consecutive_failures, status, next_check_at) ·
`source_checks` · `research_runs` (RLS by role) · `review_cases` · `freshness_state`
(`entity_id`, `predicate`, `last_verified_at`, `target_interval`)

## Publishing
`outbox_events` (written in the same transaction as the fact) · `projection_status`

## Experiments
`run_configs` (content-hashed) · `runs` · `run_metrics` (with `tier`, `dataset_version`) ·
`run_artifacts` · `build_log` (spec_id, harness, model, red_proof, rework_rate)

## Vectors
`evidence_embeddings` — pgvector over **evidence spans**, not document chunks
([architecture](../../docs/architecture.md)).
