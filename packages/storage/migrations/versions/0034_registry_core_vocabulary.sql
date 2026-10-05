-- CTR-003 / ADR-0064: the registry holds the taxonomy, not only the corpus's slice of it.
--
-- 0026 seeded the predicates the curated corpus commits. The rest of the system legitimately
-- uses more of DOM-002's vocabulary (OWNS, CONTROLS, HOLDS_ROLE_AT …), and with the
-- `fact_versions.predicate` foreign key in place those became uncommittable. Registering them
-- is the correct fix: an unregistered predicate should be impossible, and these are registered
-- relationships, not drift.

INSERT INTO public.predicate_registry (
    predicate_id, category, display_label, direction_verb,
    subject_types, object_types, required_qualifiers, authority_ranking,
    creation_bar, retirement_bar, propagates_exposure, taxonomy_version
) VALUES
    ('OWNS', 'Ownership, Control & Organizational Structure', 'Owns', 'owns',
     '{Company,Person}', '{Company}', '{percentage_unknown_reason}', '{registry,filing}',
     'single_authoritative', 'positive_evidence_only', 'by_percentage', '2026.09.1'),
    ('CONTROLS', 'Ownership, Control & Organizational Structure', 'Controls', 'controls',
     '{Company,Person}', '{Company}', '{percentage_unknown_reason}', '{registry,filing}',
     'single_authoritative', 'positive_evidence_only', 'fully', '2026.09.1'),
    ('HAS_CONTROLLER', 'Ownership, Control & Organizational Structure', 'Controlled by',
     'is controlled by', '{Company}', '{Company,Person}', '{percentage_unknown_reason}',
     '{registry,filing}', 'single_authoritative', 'positive_evidence_only', 'fully', '2026.09.1'),
    ('BENEFICIALLY_OWNS', 'Ownership, Control & Organizational Structure', 'Beneficially owns',
     'beneficially owns', '{Person,Company}', '{Company}', '{percentage_unknown_reason}',
     '{registry}', 'single_authoritative', 'positive_evidence_only', 'by_percentage', '2026.09.1'),
    ('HOLDS_ROLE_AT', 'Leadership & Management', 'Holds a role at', 'holds a role at',
     '{Person}', '{Company}', '{}', '{filing,registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('IDENTIFIED_BY', 'Ownership, Control & Organizational Structure', 'Identified by',
     'is identified by', '{Company,Person}', '{RegistrationId}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('HAS_LEGAL_NAME', 'Ownership, Control & Organizational Structure', 'Has legal name',
     'has the legal name', '{Company,Person}', '{Company,Person}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('LEGAL_NAME', 'Ownership, Control & Organizational Structure', 'Legal name',
     'has the legal name', '{Company,Person}', '{Company,Person}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('CONTRIBUTED_CAPITAL_TO', 'Financial Relationships', 'Contributed capital to',
     'contributed capital to', '{Company,Person}', '{Company}', '{}', '{registry,filing}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    -- DOM-003 keeps the end of a role as its own fact rather than a mutation of the role, so
    -- the terminating predicate must be registered too.
    ('DIRECTORSHIP_ENDED', 'Leadership & Management', 'Directorship ended',
     'ceased to be a director of', '{Person}', '{Company}', '{}', '{filing,registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1')
ON CONFLICT (predicate_id) DO NOTHING;
