@BEH-024 @DOM-007 @INV-081 @api
Feature: ASK answers only from complete retained provenance

  Scenario: A supported answer carries the complete fact-to-evidence citation chain
    Given an ASK request with an as-of instant and scope
    When the API answers from accepted knowledge
    Then every assertion identifies its fact ids and evidence ids
    And every assertion references a retained CitationChain
    And no assertion exceeds the cited graph knowledge

  Scenario: Missing support becomes an explicit abstention
    Given an ASK request whose graph knowledge is insufficient
    When the API cannot support an assertion
    Then it returns an abstention with missing knowledge and a follow-up
    And it returns no unsupported assertion
