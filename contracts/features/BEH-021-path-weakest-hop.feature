@BEH-021 @DOM-007 @api
Feature: PATH exposes the weakest supported connection

  Scenario: A temporal path returns ordered cited hops and its weakest evidence strength
    Given a valid PATH request between two entities at an as-of instant
    When the API returns a supported connection
    Then the result preserves the request temporal view
    And every hop is ordered with predicate direction validity and CitationChain
    And the weakest hop is explicit rather than inferred from presentation order

  Scenario: PATH reports uncertainty and cycles without inventing a connection
    Given a path search has an ambiguous branch or detects a cycle
    When the API returns the PATH result
    Then the result records the ambiguity or cycle outcome
    And it does not fabricate an ordered supported path
