Feature: Budget exhaustion returns actionable partial research
  A daily run must be able to complete when a bounded research task runs out of budget.
  Exhaustion is reported as coverage, not hidden as completeness or raised as a crash.

  Scenario: A bounded task returns partial evidence when its tool-call budget is exhausted
    Given a specific ResearchTask bounded to two tool calls
    And an opaque research workflow has partial evidence, a rejected lead, and an open question
    When the Research adapter reaches the task budget
    Then the caller receives a valid EvidencePack instead of an exception
    And the pack records the exhausted budget and attempted coverage
    And the retained evidence and open question make the partial result actionable
