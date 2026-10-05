@BEH-022
Feature: SCREEN preserves unresolved counterparties
  A screening response is a triage view, not a filter for identities the system can resolve.
  Every submitted counterparty remains represented so that uncertainty is visible to the user.

  Scenario: Generated SCREEN output retains every unresolved row
    Given a SCREEN request contains resolved and unresolved counterparties
    When the generated SCREEN result is returned
    Then every submitted counterparty has a row
    And each unresolved counterparty row is marked "unresolved"
    And no unresolved counterparty is silently omitted

  Scenario: An unresolved counterparty can become a watch target
    Given a SCREEN row is unresolved
    When an operator creates a watch target for that row
    Then the created target retains the unresolved entity reference
    And listing watch targets returns that target unchanged
