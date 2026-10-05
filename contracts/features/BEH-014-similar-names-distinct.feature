@BEH-014 @INV-050 @INV-051 @INV-052 @INV-053 @INV-054 @INV-055 @resolution
Feature: Similar names remain distinct without identity evidence
  A false merge contaminates knowledge already attached to both identities. The
  resolver therefore treats names, domains, fuzzy scores, and embedding candidates
  as retrieval signals rather than proof that two records identify one entity.

  Scenario: An exact strong identifier merges two records
    Given two organization records with the same identifier namespace, value, and jurisdiction
    And evidence supports both identifier observations
    When the records are resolved
    Then the outcome is "merge" by "strong_identifier"
    And the decision records the supporting evidence
    And both prior identity records are retained in a reversible snapshot

  Scenario: The same registry number in different jurisdictions is not one identifier
    Given two records with the same registry namespace and number
    But the identifier jurisdictions differ
    When the records are resolved
    Then the records are not merged
    And no shared strong identifier is reported

  Scenario: Similar names with conflicting strong identifiers remain distinct
    Given two people with similar names
    And each has a different source-specific identifier in the same jurisdiction
    And evidence supports both identifier observations
    When the records are resolved
    Then the outcome is "distinct"
    And neither person's prior identity is overwritten

  Scenario: A name and shared website cannot decide identity
    Given two records with the same display name and website
    But neither has a strong identifier or contextual identity evidence
    When the records are resolved
    Then the outcome is "abstain"
    And the ambiguity reason is recorded
    And no merge is emitted

  Scenario: Candidate similarity never decides
    Given a candidate retriever assigns two records its highest similarity
    But there is no strong identifier or contextual identity evidence
    When the candidate pair is resolved
    Then the outcome is "abstain"
    And the candidate score is not a deciding method

  Scenario: A named record can promote a placeholder only with evidence
    Given a placeholder and a named organization share a strong identifier
    And evidence names the placeholder as that organization
    When the records are resolved
    Then the outcome is "merge"
    And the decision marks a placeholder promotion
    And the reversible snapshot retains both the placeholder and named identity

  Scenario: A placeholder is preserved when naming evidence is absent
    Given a placeholder and a named organization appear to share an identifier
    But no evidence names the placeholder
    When the records are resolved
    Then the outcome is "abstain"
    And the placeholder is not promoted
    And the ambiguity reason is recorded

  Scenario: Candidate ordering cannot change a decision
    Given the same candidate records are returned in duplicate and different orders
    When candidates are generated repeatedly
    Then candidate references are unique and stably ordered
    And resolving the same pair with the same evidence produces the same decision

