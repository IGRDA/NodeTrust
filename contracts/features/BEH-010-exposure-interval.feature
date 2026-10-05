# BEH-010 · Spec: DOM-005 · Owner: packages/domain
Feature: Exposure is an interval with a derivation path

  Scenario: A fully known chain gives a point-like interval
    Given "State Council" owns 100% of "Holdco"
    And "Holdco" owns 60% of "Target"
    And "State Council" is associated with risk topic "CHINA-GOV"
    When exposure of "Target" to "CHINA-GOV" is computed as of today
    Then the lower bound is 60
    And the upper bound is 60
    And the derivation path names both ownership facts and their evidence

  Scenario: An unknown segment widens the interval
    Given "State Council" owns 100% of "Holdco"
    And "Holdco" owns an undisclosed percentage of "Mid"
    And "Mid" owns 60% of "Target"
    When exposure of "Target" to "CHINA-GOV" is computed
    Then the lower bound is 0
    And the upper bound is 60
    And the unknown segments name the "Holdco to Mid" ownership
    And the result is not collapsed to a single number

  Scenario: The 50% rule aggregates across paths
    Given a blocked person owns 30% of "Target" directly
    And the same blocked person owns 100% of "Other" which owns 25% of "Target"
    When the 50%-rule closure is computed
    Then the aggregate ownership is 55
    And "Target" is reported as blocked by aggregation
    And the derivation path names both routes

  Scenario: Indeterminate is a first-class answer
    Given aggregate ownership by blocked persons has lower bound 30 and upper bound 70
    When the 50%-rule closure is computed
    Then the result is "indeterminate"
    And a review case is raised
    And the result is not reported as blocked
    And the result is not reported as clear

  Scenario: An announced acquisition does not create exposure
    Given an acquisition of "Target" by a blocked person with status "announced"
    When exposure of "Target" is computed
    Then no ownership relationship from that transaction is used
    And the exposure is unchanged
