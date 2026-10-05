@BEH-047 @FR-307 @FR-308 @FR-309
Feature: Temporal corpus refresh and honest richness reporting
  An operator needs to distinguish kinds of change between retained snapshots and
  describe database coverage without presenting richness as correctness.

  Background:
    Given controlled consecutive snapshots of the retained GLEIF, EDGAR, and OFAC corpus

  Scenario: A refresh distinguishes the meaning of changes
    Given the newer snapshot contains a source-document change, an effective-world change, and an interpretation change
    When the newer snapshot is refreshed
    Then each change is linked to both snapshot identities
    And each change is classified as source, effective-world, or interpretation change
    And the three classifications remain distinguishable to the operator

  Scenario: Mere absence cannot end an accepted fact
    Given an accepted fact appears in the earlier snapshot
    And the corresponding item is absent from the newer snapshot
    And no positive evidence says that the fact ended
    When the newer snapshot is refreshed
    Then the accepted fact is not retired
    And the absence remains an observation rather than ending evidence

  Scenario: Positive ending evidence can support retirement
    Given an accepted fact appears in the earlier snapshot
    And the newer snapshot contains positive evidence that the fact ended
    When the newer snapshot is refreshed
    Then any retirement resolves to that positive evidence
    And the retirement is applied through an accepted commit door

  Scenario: Richness is a reproducible multidimensional description
    Given the newer snapshot has completed successfully
    When the operator generates its richness report twice with the same immutable configuration
    Then the two reports have the same semantic content
    And the report describes coverage by entity, predicate, source, jurisdiction, evidence, time, and graph structure
    And every metric identifies its dataset version, configuration hash, tier "T0", and quadrant "②"
    And the report contains no composite score
    And the report does not claim that richness measures correctness

  Scenario: Repeating an unchanged refresh is semantically idempotent
    Given the newer snapshot has already been refreshed
    When the same snapshot is refreshed again
    Then no duplicate semantic entity, fact, alias, evidence, or change is created
    And the resulting delta and richness report retain the same semantic content
