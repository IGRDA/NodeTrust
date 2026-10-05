# BEH-006 · Spec: DOM-004 · Owner: packages/adjudication
Feature: No fact is accepted without an entailed evidence span

  Scenario: A claim with no span is never accepted
    Given a claim "Company A OWNS 60% of Company B" with no evidence span
    When the adjudicator processes it
    Then the claim is rejected with reason "no_evidence"
    And no fact version is created

  Scenario: A span that does not support the claim is rejected
    Given a claim "Company A OWNS 60% of Company B"
    And a span reading "Company A and Company B announced a joint marketing agreement"
    When the entailment judge evaluates the span against the claim
    Then the verdict is "not_entailed"
    And the claim is rejected
    And the failure is categorised as "unsupported_by_cited_span"

  Scenario: Qualifiers are entailed separately from the relation
    Given a claim "Company A OWNS Company B" with qualifier percentage 60
    And a span reading "Company A holds a majority stake in Company B"
    When the entailment judge evaluates the span
    Then the verdict is "partially_entailed"
    And "percentage" is listed in unsupported_qualifiers
    And the fact may be accepted without the percentage
    And the percentage is stored as null with percentage_unknown_reason "source_ambiguous"

  Scenario: The judge may not be the extractor
    Given a claim extracted by model "X"
    When the adjudicator requests an entailment verdict from model "X"
    Then the model port raises a contract violation
    And no verdict is recorded

  Scenario: Syndication counts once
    Given five articles reproducing one press release about an acquisition
    When independence is assessed
    Then all five evidence spans share one independence group
    And the confidence reflects one independent source, not five
