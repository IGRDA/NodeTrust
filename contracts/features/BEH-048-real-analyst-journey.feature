@BEH-048 @FR-310 @FR-311
Feature: Complete the analyst journey against real retained data
  An analyst needs one coherent browser workflow whose facts, relationships, history,
  screening outcomes, saved state, and exports retain their evidence.

  Background:
    Given a clean local deployment backed by the real API and database
    And the retained corpus contains current and historical evidence
    And no illustrative fixture or mocked network response is used

  Scenario: Research flows through evidence exploration and cited export
    Given an analyst searches for a company not yet present
    When the analyst submits research and waits for its explicit outcome
    And opens the resulting profile and graph
    And inspects a relationship path and exposure derivation
    And saves the investigation and exports its result
    Then every displayed fact and relationship resolves to retained evidence
    And the export includes the citations used by the saved investigation

  Scenario: World time and belief time remain distinct
    Given a company has facts with different effective and recorded periods
    When the analyst changes world time without changing belief time
    Then the visible graph, properties, and history reflect the selected world time
    And the interface labels world time as the clock that changed
    When the analyst changes belief time without changing world time
    Then the visible graph, properties, and history reflect the selected belief time
    And the interface labels belief time as the clock that changed

  Scenario: Every bulk-screening row has an explicit outcome
    Given a CSV contains a matched name, an ambiguous name, and an unknown name
    When the analyst screens the CSV
    Then every input row has exactly one explicit outcome
    And matched outcomes carry citations
    And ambiguous and unknown outcomes remain explicitly unresolved

  Scenario: Restoring an investigation preserves its analytical state
    Given an investigation has selected entities, graph filters, a temporal position, and citations
    When the analyst saves and later restores the investigation
    Then the selected entities, graph filters, temporal position, and citation identities are preserved
    And a cited export represents the restored state

  Scenario: Superseded evidence does not silently rewrite a saved investigation
    Given an investigation cites an evidence version
    And a later refresh supersedes that evidence version
    When the analyst restores the investigation
    Then the retained cited version remains identifiable
    And the interface makes the supersession visible
