@BEH-023 @M1 @api @delta
Feature: Explain supported changes over an interval
  A DELTA response distinguishes a change in the world or its source evidence from a
  change in NodeTrust's interpretation, while preserving both world time and belief time.
  It never presents an empty result as proof that nothing changed.

  Background:
    Given the caller asks for changes recorded from "2026-07-01T00:00:00Z" through "2026-07-31T23:59:59Z"
    And the requested scope is the entity "entity-acme"

  Scenario: A newly published source supports a world-time change discovered later
    Given a source announced that "person-ada" became chief executive effective "2026-07-03"
    And NodeTrust accepted that change on "2026-07-08T09:30:00Z" from evidence "evidence-appointment"
    When the caller requests DELTA for the interval
    Then the change cause is "new_evidence"
    And its effective time is "2026-07-03"
    And its detected time is "2026-07-08T09:30:00Z"
    And the change cites the exact fact and evidence identifiers that support it

  Scenario: Re-evaluation is not reported as a source change
    Given the retained source document and evidence span did not change
    And policy "policy-2" superseded "policy-1" on "2026-07-12T11:00:00Z"
    And applying "policy-2" changed the accepted qualifier without new source evidence
    When the caller requests DELTA for the interval
    Then the change cause is "re_evaluation"
    And the response identifies "policy-2" as the interpretation that produced the change
    And the response does not claim that a source changed
    And the change retains the exact supporting fact and evidence identifiers

  Scenario: Coverage and unknowns qualify every delta answer
    Given the requested scope includes one checked source and one overdue source
    And the effective time of one supported change is unknown for a stated reason
    When the caller requests DELTA for the interval
    Then the response identifies the checked and overdue coverage
    And it represents the effective time as unknown with its reason
    And it does not substitute publication, fetch, or detection time for world time

  Scenario: No supported change is an explicit open-world outcome
    Given no accepted evidence-backed change falls within the requested interval
    And one source in scope has not been checked during that interval
    When the caller requests DELTA for the interval
    Then the outcome is "no_supported_change"
    And the response contains no changes or citations
    And the unchecked source remains explicit in coverage and unknowns
    And the response does not claim that nothing changed in the world

  Scenario: Maintenance is coverage activity rather than a change
    Given an existing fact was re-verified without changing its accepted version
    When the caller requests DELTA for the interval
    Then the re-verification appears in coverage
    And it does not appear as a change
