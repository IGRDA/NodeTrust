@BEH-015 @DOM-006 @INV-054 @resolution
Feature: Ambiguous identity is recorded as abstention

  Scenario: A collision trap creates a reviewable abstention
    Given two candidates share a name and website but lack a strong identifier or contextual evidence
    When the resolver cannot distinguish them
    Then it records an "abstain" decision with a non-empty reason
    And it produces no merge
