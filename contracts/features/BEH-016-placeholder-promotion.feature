@BEH-016 @DOM-006 @INV-055 @resolution
Feature: Placeholder promotion is an evidenced reversible merge

  Scenario: A placeholder is promoted only through an evidenced merge decision
    Given a placeholder and a resolved entity share a strong identifier with evidence
    When the resolver promotes the placeholder
    Then the decision outcome is "merge"
    And it marks promotes_placeholder true
    And it retains both prior identities in a reversible snapshot

  Scenario: A placeholder with only a similar name remains unresolved
    Given a placeholder and a resolved entity share only a similar name
    When the resolver compares them
    Then it records "distinct" or "abstain", never a merge
