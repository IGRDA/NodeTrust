# BEH-003 · Spec: DOM-003 · Owner: packages/adjudication
# The single most important behavioural rule in the system.

Feature: Creating, maintaining and retiring a fact are not the same operation

  Background:
    Given the graph holds an accepted fact "Person P HOLDS_ROLE_AT Company C" as CEO
    And that fact was last verified 8 days ago
    And the freshness target for HOLDS_ROLE_AT is 7 days

  Scenario: Re-verification maintains without creating a version
    When the official leadership page is fetched and still lists P as CEO
    Then the fact's last_verified_at is updated
    And no new fact version is created
    And the change does not appear in DELTA
    And the daily-increment metric does not count it

  Scenario: Absence does not retire
    When the official leadership page no longer lists P
    And no announcement of a departure is found
    Then an absence observation is recorded
    And a review case is raised
    And the fact remains accepted
    And the fact is not retired

  Scenario: Positive evidence retires
    When an announcement stating that P stepped down on 2026-06-30 is found and entailed
    Then the fact is retired with valid_to 2026-06-30
    And the retirement carries the announcement as retirement evidence
    And DELTA reports change_type "retired" with cause "new_evidence"

  Scenario: A successor does not implicitly close the incumbent
    When an announcement names Q as CEO of Company C
    And the announcement does not state that P departed
    And the role scope of Q is not stated
    Then a review case is raised for the potential conflict
    And P's role is not retired
    And Q's role is not accepted as exclusive
