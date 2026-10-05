@BEH-049 @FR-312 @FR-313
Feature: Evaluate a real run from attributable and secret-redacted traces
  An operator needs evaluation results whose run, configuration, data basis, and
  epistemic strength are explicit without exposing secrets or sealed assets.

  Background:
    Given a completed fixed-cohort run with an immutable configuration

  Scenario: Every live role and handoff is attributable without leaking a secret
    When the operator inspects the run traces
    Then each live role and handoff is joined to the run and immutable configuration
    And every source, tool, and model call records its role, resolved provider and model, latency, usage, and outcome
    And credentials and secret values are absent from trace attributes, events, errors, and exports

  Scenario: Accepted facts pass deterministic trace assertions
    Given the run contains an accepted fact
    When deterministic trace assertions execute
    Then the fact has a containing fetch and evidence span from the same run
    And no prohibited capability was used
    And trace content was not used as fact evidence

  Scenario: Evaluation metrics remain comparable and non-composite
    When the accepted public evaluations execute
    Then every metric records its dataset version, configuration hash, tier, and quadrant
    And no composite score is emitted
    And the accepted metric definitions, judge prompts, and thresholds remain unchanged

  Scenario: Sealed scoring crosses only the aggregate command boundary
    Given a public evaluation artifact contains the permitted completed-run inputs
    When the operator submits that artifact through the aggregate scorer command
    Then only aggregate metrics and failure categories are returned
    And no gold label or sealed asset appears in logs, traces, errors, or retained output

  Scenario: Lost trace export is reported instead of concealed
    Given the trace export dependency is unavailable
    When the product run completes
    Then the product outcome remains explicit
    And a typed telemetry failure is retained
    And evaluation does not claim that missing traces passed trace assertions
