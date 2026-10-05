@BEH-013 @DOM-006 @INV-050 @resolution
Feature: Multilingual aliases resolve without collapsing collisions

  Scenario: An evidenced Cyrillic legal name and its deterministic Latin transliteration resolve together
    Given aliases in Cyrillic and Latin script for the same legal entity with naming evidence
    When the resolver compares them using the versioned ICU transliteration key
    Then they resolve to the same entity
    And the recorded decision identifies the matching evidence and reversible prior identities

  Scenario: Similar legal names without identity evidence remain separate
    Given two distinct entities named "Acme Ltd" in different jurisdictions
    When the resolver compares them
    Then it records "distinct" or "abstain", never a merge based on the name
