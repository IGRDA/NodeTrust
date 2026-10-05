-- CTR-003 / ADR-0064: the registry of typed relationships owns every display label.
-- Additive. Instantiates DOM-002's nine categories, which have been prose since 001.

CREATE TABLE public.predicate_registry (
    predicate_id text PRIMARY KEY
        CONSTRAINT predicate_registry_id_shape CHECK (predicate_id ~ '^[A-Z][A-Z_]*[A-Z]$')
        -- INV-011. The ban is enforced here, not described in a comment.
        CONSTRAINT predicate_registry_no_vague_predicates CHECK (
            predicate_id NOT IN (
                'CONNECTED_WITH', 'LINKED_TO', 'ASSOCIATED_WITH', 'PARTNERED_WITH', 'RELATED_TO'
            )
        ),
    category text NOT NULL CHECK (category IN (
        'Parents',
        'Ownership, Control & Organizational Structure',
        'Leadership & Management',
        'Facilitation & Support',
        'Business Associates',
        'Financial Relationships',
        'Contact Information',
        'Activities',
        'Transactions'
    )),
    display_label text NOT NULL CHECK (btrim(display_label) <> ''),
    direction_verb text NOT NULL CHECK (btrim(direction_verb) <> ''),
    subject_types text[] NOT NULL CHECK (cardinality(subject_types) >= 1),
    object_types text[] NOT NULL CHECK (cardinality(object_types) >= 1),
    -- `symmetric` is a PostgreSQL reserved word; CTR-003's field keeps its name and the
    -- read model maps it. Quoting it everywhere would be worse.
    is_symmetric boolean NOT NULL DEFAULT false,
    required_qualifiers text[] NOT NULL DEFAULT '{}',
    optional_qualifiers text[] NOT NULL DEFAULT '{}',
    authority_ranking text[] NOT NULL CHECK (cardinality(authority_ranking) >= 1),
    creation_bar text NOT NULL CHECK (creation_bar IN ('corroborated', 'single_authoritative')),
    retirement_bar text NOT NULL CHECK (retirement_bar = 'positive_evidence_only'),
    propagates_exposure text CHECK (propagates_exposure IN ('by_percentage', 'fully', 'not_at_all')),
    taxonomy_version text NOT NULL CHECK (btrim(taxonomy_version) <> '')
);

COMMENT ON TABLE public.predicate_registry IS
    'CTR-003. Categories are presentation, predicates are the contract, display labels are data. '
    'ADR-0064: no client composes a relationship label from a predicate id.';

INSERT INTO public.predicate_registry (
    predicate_id, category, display_label, direction_verb,
    subject_types, object_types, required_qualifiers, authority_ranking,
    creation_bar, retirement_bar, propagates_exposure, taxonomy_version
) VALUES
    -- GLEIF Level 2
    ('DIRECT_PARENT_OF', 'Parents', 'Direct parent of', 'is the direct parent of',
     '{Company}', '{Company}', '{percentage_unknown_reason}', '{registry,filing}',
     'single_authoritative', 'positive_evidence_only', 'by_percentage', '2026.09.1'),
    ('ULTIMATE_PARENT_OF', 'Parents', 'Ultimate parent of', 'is the ultimate parent of',
     '{Company}', '{Company}', '{percentage_unknown_reason}', '{registry,filing}',
     'single_authoritative', 'positive_evidence_only', 'by_percentage', '2026.09.1'),
    ('SUCCEEDED_BY', 'Ownership, Control & Organizational Structure', 'Succeeded by',
     'was succeeded by', '{Company}', '{Company}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    -- GLEIF Level 1 structure
    ('REGISTERED_AT', 'Contact Information', 'Registered at', 'is registered at',
     '{Company}', '{Address}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('HEADQUARTERED_AT', 'Contact Information', 'Headquartered at', 'is headquartered at',
     '{Company}', '{Address}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('HAS_ADDRESS', 'Contact Information', 'Also at', 'also has an address at',
     '{Company,Person}', '{Address}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('REGISTERED_AS', 'Ownership, Control & Organizational Structure', 'Registered as',
     'is registered as', '{Company}', '{RegistrationId}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    -- SEC EDGAR ownership filings
    ('DIRECTOR_OF', 'Leadership & Management', 'Director of', 'is a director of',
     '{Person}', '{Company}', '{}', '{filing,registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('OFFICER_OF', 'Leadership & Management', 'Officer of', 'is an officer of',
     '{Person}', '{Company}', '{}', '{filing,registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    -- OFAC SDN designations and published relations.
    -- 'Associate Of' (OFAC RelationTypeID 1555) is deliberately absent: it is exactly the vague
    -- association INV-011 bans, and DOM-002 rules that such evidence produces a ReviewCase,
    -- not an edge. See specs/004-intelligence-workspace/corpus-plan.md.
    ('DESIGNATED_BY', 'Activities', 'Designated by', 'is designated by',
     '{Company,Person}', '{Jurisdiction}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('OWNED_OR_CONTROLLED_BY', 'Ownership, Control & Organizational Structure',
     'Owned or controlled by', 'is owned or controlled by',
     '{Company,Person}', '{Company,Person}', '{percentage_unknown_reason}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'by_percentage', '2026.09.1'),
    ('OWNS_CONTROLS_OR_OPERATES', 'Ownership, Control & Organizational Structure',
     'Owns, controls or operates', 'owns, controls or operates',
     '{Company,Person}', '{Company,Person}', '{percentage_unknown_reason}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'by_percentage', '2026.09.1'),
    ('ACTING_FOR', 'Facilitation & Support', 'Acting for', 'is acting for or on behalf of',
     '{Company,Person}', '{Company,Person}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('PROVIDING_SUPPORT_TO', 'Facilitation & Support', 'Providing support to',
     'is providing support to', '{Company,Person}', '{Company,Person}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('LEADER_OR_OFFICIAL_OF', 'Leadership & Management', 'Leader or official of',
     'is a leader or official of', '{Person}', '{Company}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('PRINCIPAL_EXECUTIVE_OFFICER_OF', 'Leadership & Management', 'Principal executive officer of',
     'is the principal executive officer of', '{Person}', '{Company}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('FAMILY_MEMBER_OF', 'Business Associates', 'Family member of', 'is a family member of',
     '{Person}', '{Person}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('SIGNIFICANT_ROLE_IN', 'Activities', 'Significant role in', 'plays a significant role in',
     '{Company,Person}', '{Company,RiskTopic}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1'),
    ('PROPERTY_IN_THE_INTEREST_OF', 'Activities', 'Property in the interest of',
     'is property in the interest of', '{Company}', '{Company,Person}', '{}', '{registry}',
     'single_authoritative', 'positive_evidence_only', 'not_at_all', '2026.09.1');

-- 003 committed lowercase storage keys. Rename them onto their registered ids so the
-- foreign key below can exist at all; this is the drift ADR-0064 exists to prevent.
UPDATE public.fact_versions SET predicate = 'DIRECT_PARENT_OF' WHERE predicate = 'direct_parent';
UPDATE public.fact_versions SET predicate = 'ULTIMATE_PARENT_OF' WHERE predicate = 'ultimate_parent';

ALTER TABLE public.fact_versions
    ADD CONSTRAINT fact_versions_predicate_registered
    FOREIGN KEY (predicate) REFERENCES public.predicate_registry(predicate_id) ON DELETE RESTRICT;

ALTER TABLE public.predicate_registry OWNER TO nodetrust_commit_function_owner;
REVOKE ALL ON public.predicate_registry FROM PUBLIC;
REVOKE ALL ON public.predicate_registry FROM nodetrust_api, nodetrust_planner,
    nodetrust_committer, nodetrust_projector;
GRANT SELECT ON public.predicate_registry TO nodetrust_api;
