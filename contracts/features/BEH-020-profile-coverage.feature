@BEH-020 @MIL-1 @api
Feature: PROFILE reports accepted knowledge together with its coverage
  An analyst must be able to distinguish supported knowledge from what NodeTrust did not
  establish.  The transport exposes the accepted contracts without turning research prose,
  rejected claims, or missing values into facts.

  Background:
    Given a trusted local operator
    And a fixed accepted source snapshot for one company
    And the analyst selects an explicit world as-of time

  Scenario: A profile makes support, unknowns, and research coverage explicit
    Given one accepted ownership fact with an exact citation chain
    And the ownership percentage was not disclosed by the checked source
    And another eligible source is overdue
    When the analyst requests PROFILE for the company and as-of time
    Then the result contains the accepted fact with confidence and temporal context
    And the unknown ownership percentage is null with a reason rather than zero
    And coverage identifies the checked source, overdue source, and unresolved question
    And every returned fact refers to at least one citation chain

  Scenario: A partial research run remains useful and actionable
    Given an asynchronous profile research run could not check one approved source
    When the analyst reads the run status
    Then the generated run envelope reports the run as partial
    And it preserves completed coverage and names the open question
    And the failure names at least one safe next option
    And the run is not presented as completed

  Scenario: A material profile statement can be explained end to end
    Given the analyst selects an accepted fact from PROFILE
    When the analyst requests the fact explanation and version
    Then the explanation links the statement to the matching fact and acceptance decision
    And it links the decision to the claim and its entailed evidence span
    And it links the span to the immutable document version and approved source
    And it links the accepted knowledge to the completed research run

  Scenario: Unaccepted and application-private fields cannot become API knowledge
    Given a query result also carries application diagnostics and research-agent prose
    When PROFILE, run status, and fact explanation are serialized
    Then each response is serialized by its generated closed contract
    And application diagnostics and research-agent prose are absent
    And no rejected, retired, or superseded assertion is presented as an accepted profile fact
