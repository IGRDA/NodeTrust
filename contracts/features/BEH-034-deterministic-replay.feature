@BEH-034 @INV-080 @INV-104
Feature: Deterministic one-day capture and exact replay
  The approved SemanticArtifact projection is the exact determinism comparator.
  RunEnvelope identity remains unique audit history and never enters that projection.

  Background:
    Given a bounded one-day synthetic input with an injected WorldClock and seed
    And Producer-visible input contains only an opaque expected-label artifact reference and digest

  Scenario: A captured synthetic day replays with exact semantic identity
    Given every canonical source and model response is captured under its exact request hash
    When the same day is replayed with source and model network egress denied
    And scheduler order and map insertion order are perturbed
    Then the RFC 8785 SemanticArtifact bytes are byte-identical
    And their SHA-256 semantic digests are identical
    But capture and replay have distinct immutable RunEnvelopes and run identifiers
    And the replay envelope links to the capture envelope
    And replay makes zero live source or model calls

  Scenario: An exact recording miss fails closed
    Given one exact canonical request recording is absent
    When the day is replayed with source and model network egress denied
    Then the run is incomplete with failure category "recording_miss"
    And the missing canonical request hash and coverage impact are retained
    And an actionable option requests an authorized capture
    And replay makes zero live source or model calls

  Scenario: Outcome-bearing input changes semantic identity
    Given an accepted one-day configuration and its canonical request set
    When an outcome-bearing decision threshold changes
    Then the RFC 8785 config hash changes
    And every affected canonical request identity changes
    And the semantic digest changes

  Scenario: Human expected labels remain isolated
    Given human-approved expected labels exist outside the Producer boundary
    When the synthetic day is captured and replayed
    Then no expected label, gold fact, or pre-linked answer is present in Producer input
    And only opaque expected-label artifact linkage is visible to the run
