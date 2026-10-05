@BEH-005 @DOM-003 @INV-020
Feature: Corrections append history instead of overwriting it
  A compliance analyst must be able to inspect the belief before a correction, the belief
  after it, and the evidence responsible for each version.

  Scenario: A supported correction retains before-and-after context
    Given version 1 of a fact is accepted with its original evidence and policy provenance
    When different entailed evidence supports a correction
    Then version 1 remains queryable as superseded
    And version 2 is appended as the current accepted belief
    And the delta context contains both versions with their own evidence and provenance

  Scenario: An absence observation cannot become an ending
    Given a currently accepted fact
    When a later eligible source check does not contain the expected item
    Then an absence observation records the entity, predicate, source, and check time
    And the accepted fact remains current
    And no retirement version or retirement evidence is created

  Scenario: Absence context remains independently auditable
    Given an absence observation led to bounded follow-up research
    When an analyst requests the observation history for the prior fact
    Then the source and observation time are returned
    And the coverage note and follow-up reference are returned when recorded
    And the observation is not presented as a fact version
