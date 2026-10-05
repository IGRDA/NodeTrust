Feature: A demoted watch target can revive
  Watch-target history is operational memory, not evidence about the watched entity.
  Empty and failed checks change scheduling state but never delete the target.

  Scenario: Repeated empty checks demote without deleting a target
    Given an active watch target with a positive yield score
    When 3 scheduled checks return no useful evidence
    Then the target is retained with status "demoted"
    And its yield score has decayed
    And it has a future next-check time

  Scenario: Useful evidence revives a demoted target
    Given a demoted watch target retained in operational memory
    When a scheduled check yields useful evidence
    Then the target status is "active"
    And its empty and failure streaks are reset
    And the useful evidence increases its decayed yield score

  Scenario: Repeated source failures quarantine with bounded backoff
    Given an active watch target whose source can fail
    When 3 scheduled checks fail
    Then the target is retained with status "quarantined"
    And its next-check time is not before the quarantine backoff
    And the failures assert nothing about the entity's facts
