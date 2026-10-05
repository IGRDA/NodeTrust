@BEH-046 @FR-301 @FR-302 @FR-303 @FR-304 @FR-305 @FR-306
Feature: Live research is independently adjudicated across the trust boundary
  An analyst needs researched facts that are supported by retained evidence and an
  independent decision, even when a live model dependency is unreliable.

  Background:
    Given a company absent from the database
    And the run fixes the exact provider, model, and version for every model role
    And the research and extraction process has no database capability
    And the committing process has no source, search, or general-network capability

  Scenario: A prose-derived fact is accepted only after live independent judgement
    Given retained prose evidence supports a claim about the company
    And the claim was extracted by provider "OpenAI"
    And live provider "Mistral" is assigned to judge the claim
    When the analyst researches the company
    Then the company is searchable
    And the accepted fact resolves through its decision, claim, evidence span, retained document, source, and run
    And the decision records the live judge provider, model, version, and verdict
    And the judge provider differs from the extractor provider

  Scenario Outline: A failed live dependency cannot create an unsupported fact
    Given the required live dependency returns <failure>
    When the analyst researches the company
    Then the run records a typed actionable <outcome>
    And no claim affected by the failure is accepted
    And no unsupported fact is committed

    Examples:
      | failure             | outcome              |
      | unavailable         | provider_unavailable |
      | exhausted quota     | quota_exhausted      |
      | malformed output    | malformed_response   |
      | configured timeout  | provider_timeout     |

  Scenario: Provider independence is enforced by provider rather than model name
    Given extractor model "extract-small" and judge model "judge-large" both resolve to provider "OpenAI"
    When the claim reaches adjudication
    Then adjudication fails closed with a provider-collision outcome
    And no fact for the claim is committed

  Scenario: A subscription model cannot use a tool or silently change identity
    Given the subscription model attempts to invoke a tool or fall back to another model
    When the model response is processed
    Then the dependency fails closed with a typed actionable outcome
    And no affected claim is accepted

  Scenario: Retained replay is offline and semantically deterministic
    Given a completed live run and all of its retained source and model recordings
    When the same inputs are replayed in offline mode
    Then no live source or model is called
    And the replay has the same canonical semantic digest as the live run
    And the replay has its own run identity

  Scenario: A missing replay recording is explicit
    Given an offline replay has no exact recording for a required source or model request
    When the replay reaches the missing recording
    Then the affected item has an explicit incomplete outcome
    And no live source or model is called
    And no unsupported fact is committed
