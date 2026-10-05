@BEH-004 @DOM-003 @INV-021 @INV-022
Feature: Belief periods never overlap
  An analyst must be able to reconstruct what NodeTrust believed at any instant without
  two versions of the same fact both claiming that instant.

  Scenario: A correction closes the old belief exactly where the new belief opens
    Given NodeTrust believed version 1 of a fact from 2026-07-05T09:00:00Z
    When supported corrective evidence changes that belief at 2026-07-20T14:30:00Z
    Then version 1 is retained with recorded_to 2026-07-20T14:30:00Z
    And version 2 opens with recorded_from 2026-07-20T14:30:00Z
    And no recorded-time instant belongs to both belief periods

  Scenario: World time and belief time answer different questions
    Given a leadership fact is world-valid on 2026-07-02
    And NodeTrust recorded an initial belief on 2026-07-05T09:00:00Z
    And NodeTrust recorded a supported correction on 2026-07-20T14:30:00Z
    When the fact is queried for world date 2026-07-02 and belief time 2026-07-10T00:00:00Z
    Then the initial belief is returned
    When the same world date is queried at belief time 2026-07-21T00:00:00Z
    Then the corrected belief is returned

  Scenario: An overlapping belief period is rejected atomically
    Given a retained fact already has a belief period containing 2026-07-10T00:00:00Z
    When another version of that fact is proposed with a belief period containing the same instant
    Then the proposal is rejected
    And the retained history is unchanged
