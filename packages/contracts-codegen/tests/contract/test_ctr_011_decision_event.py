"""Executable contract tests for CTR-011 immutable DecisionEvent records."""

from __future__ import annotations

import json
from collections.abc import Iterable
from copy import deepcopy
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, NoReturn, Protocol, cast

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_ROOT = REPOSITORY_ROOT / "contracts" / "schema"
DECISION_EVENT_SCHEMA_PATH = SCHEMA_ROOT / "decision_event.schema.json"

DECISION_ID = "10000000-0000-4000-8000-000000000001"
CLAIM_ID = "20000000-0000-4000-8000-000000000001"
RUN_ID = "30000000-0000-4000-8000-000000000001"
FACT_ID = "40000000-0000-4000-8000-000000000001"
SECOND_FACT_ID = "40000000-0000-4000-8000-000000000002"
EVIDENCE_ID = "50000000-0000-4000-8000-000000000001"
RESEARCH_TASK_ID = "60000000-0000-4000-8000-000000000001"
SECOND_RESEARCH_TASK_ID = "60000000-0000-4000-8000-000000000002"
CONFIG_HASH = "a" * 64
RUNTIME_CONSTRAINTS_KEY = "x-nodetrust-runtime-constraints"
MISSING_POINTER_VALUE = object()


class _ValidationFailure(Protocol):
    absolute_path: Iterable[str | int]
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationFailure]: ...


class _SchemaRegistry(Protocol):
    def with_resource(self, uri: str, resource: object) -> _SchemaRegistry: ...


jsonschema_module = import_module("jsonschema")
draft_validator_class = getattr(jsonschema_module, "Draft202012Validator")
validator_factory = cast(Callable[..., object], draft_validator_class)
check_schema = cast(Callable[[object], None], getattr(draft_validator_class, "check_schema"))
format_checker_factory = cast(Callable[[], object], getattr(jsonschema_module, "FormatChecker"))

referencing_module = import_module("referencing")
registry_factory = cast(Callable[..., _SchemaRegistry], getattr(referencing_module, "Registry"))
resource_class = getattr(referencing_module, "Resource")
resource_from_contents = cast(Callable[[object], object], getattr(resource_class, "from_contents"))


def _load_json_object(path: Path) -> dict[str, Any]:
    parsed: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise TypeError(f"{path.name} must contain a JSON object")
    return cast(dict[str, Any], parsed)


def _decision_event_schema() -> dict[str, Any]:
    assert DECISION_EVENT_SCHEMA_PATH.is_file(), (
        "CTR-011 requires contracts/schema/decision_event.schema.json; "
        "the DecisionEvent contract is missing"
    )
    return _load_json_object(DECISION_EVENT_SCHEMA_PATH)


def _reject_network_resolution(uri: str) -> NoReturn:
    raise AssertionError(f"CTR-011 attempted non-local schema resolution: {uri}")


def _offline_registry() -> _SchemaRegistry:
    registry = registry_factory(retrieve=_reject_network_resolution)
    for path in sorted(SCHEMA_ROOT.glob("*.schema.json")):
        schema = _load_json_object(path)
        schema_id = schema.get("$id")
        if isinstance(schema_id, str):
            registry = registry.with_resource(
                schema_id,
                resource_from_contents(schema),
            )
    return registry


def _validator(schema: dict[str, Any]) -> _SchemaValidator:
    check_schema(schema)
    return cast(
        _SchemaValidator,
        validator_factory(
            schema,
            registry=_offline_registry(),
            format_checker=format_checker_factory(),
        ),
    )


def _provider_inequality_constraint(schema: dict[str, Any]) -> dict[str, Any]:
    constraints = schema.get(RUNTIME_CONSTRAINTS_KEY)
    assert isinstance(constraints, list), (
        f"CTR-011 must declare {RUNTIME_CONSTRAINTS_KEY} for INV-030"
    )
    matches = [
        constraint
        for constraint in constraints
        if isinstance(constraint, dict)
        and constraint.get("invariant") == "INV-030"
        and constraint.get("operator") == "not_equal"
        and (
            (
                constraint.get("left") == "/judge_provider"
                and constraint.get("right") == "/extractor_provider"
            )
            or (
                constraint.get("left") == "/extractor_provider"
                and constraint.get("right") == "/judge_provider"
            )
        )
    ]
    assert len(matches) == 1, (
        "CTR-011 must encode exactly one INV-030 not_equal constraint between "
        "/judge_provider and /extractor_provider"
    )
    return cast(dict[str, Any], matches[0])


def _json_pointer_value(instance: dict[str, Any], pointer: object) -> object:
    assert isinstance(pointer, str) and pointer.startswith("/"), (
        f"runtime constraint pointer must be an absolute JSON Pointer: {pointer!r}"
    )
    value: object = instance
    for raw_token in pointer[1:].split("/"):
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if not isinstance(value, dict) or token not in value:
            return MISSING_POINTER_VALUE
        value = value[token]
    return value


def _runtime_errors(
    schema: dict[str, Any],
    instance: dict[str, Any],
) -> list[tuple[str, ...]]:
    constraint = _provider_inequality_constraint(schema)
    left = _json_pointer_value(instance, constraint.get("left"))
    right = _json_pointer_value(instance, constraint.get("right"))
    if not isinstance(left, str) or not isinstance(right, str):
        return []
    if left == right:
        return [("$runtime", "INV-030")]
    return []


def _schema_errors(
    schema: dict[str, Any],
    instance: dict[str, Any],
) -> list[_ValidationFailure]:
    return sorted(
        _validator(schema).iter_errors(instance),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )


def _format_schema_errors(errors: list[_ValidationFailure]) -> str:
    return "\n".join(
        f"{'.'.join(str(part) for part in error.absolute_path) or '<root>'}: {error.message}"
        for error in errors
    )


def _assert_valid(schema: dict[str, Any], instance: dict[str, Any]) -> None:
    schema_errors = _schema_errors(schema, instance)
    runtime_errors = _runtime_errors(schema, instance)
    assert not schema_errors, _format_schema_errors(schema_errors)
    assert not runtime_errors, f"runtime constraint failures: {runtime_errors!r}"


def _assert_invalid(schema: dict[str, Any], instance: dict[str, Any]) -> None:
    schema_errors = _schema_errors(schema, instance)
    runtime_errors = _runtime_errors(schema, instance)
    assert schema_errors or runtime_errors, "CTR-011 accepted a contradictory DecisionEvent"


def _evidence_assessment(disposition: str) -> dict[str, Any]:
    result_by_disposition = {
        "accept": "met",
        "reject": "not_met",
        "abstain": "indeterminate",
        "follow_up": "insufficient",
    }
    return {
        "result": result_by_disposition[disposition],
        "evidence_refs": [EVIDENCE_ID],
        "independence_groups": ["official-register:primary"],
    }


def _valid_event(disposition: str = "accept") -> dict[str, Any]:
    reason_by_disposition = {
        "accept": "evidence_bar_met",
        "reject": "evidence_bar_not_met",
        "abstain": "conflicting_evidence",
        "follow_up": "additional_primary_evidence_required",
    }
    event: dict[str, Any] = {
        "decision_id": DECISION_ID,
        "claim_id": CLAIM_ID,
        "run_id": RUN_ID,
        "config_hash": CONFIG_HASH,
        "policy_version": "adjudication-policy-v1",
        "decided_at": "2026-09-08T00:00:00Z",
        "disposition": disposition,
        "reason_codes": [reason_by_disposition[disposition]],
        "reason_detail": "Deterministic adjudication under the recorded policy and run.",
        "evidence_bar": "corporate-control-primary-v1",
        "evidence_assessment": _evidence_assessment(disposition),
        "extractor_provider": "openai",
        "judge_provider": "google",
    }
    if disposition == "accept":
        event["accepted_fact_refs"] = [FACT_ID, SECOND_FACT_ID]
    elif disposition == "follow_up":
        event["follow_up_research_task_refs"] = [
            RESEARCH_TASK_ID,
            SECOND_RESEARCH_TASK_ID,
        ]
    return event


@pytest.mark.parametrize("disposition", ("accept", "reject", "abstain", "follow_up"))
def test_ctr_011_accepts_each_deterministic_disposition(disposition: str) -> None:
    schema = _decision_event_schema()
    _assert_valid(schema, _valid_event(disposition))


def test_ctr_011_declares_machine_readable_provider_independence() -> None:
    schema = _decision_event_schema()
    _provider_inequality_constraint(schema)


def test_ctr_011_contract_harness_rejects_equal_provider_identities() -> None:
    schema = _decision_event_schema()
    event = _valid_event()
    _assert_valid(schema, event)
    event["judge_provider"] = event["extractor_provider"]
    assert _runtime_errors(schema, event) == [("$runtime", "INV-030")]
    _assert_invalid(schema, event)


@pytest.mark.parametrize(
    "field",
    (
        "decision_id",
        "claim_id",
        "run_id",
        "config_hash",
        "policy_version",
        "decided_at",
        "extractor_provider",
        "judge_provider",
        "evidence_bar",
        "evidence_assessment",
        "reason_codes",
        "reason_detail",
    ),
)
def test_ctr_011_requires_reproducible_decision_identity(field: str) -> None:
    schema = _decision_event_schema()
    event = _valid_event()
    _assert_valid(schema, event)
    del event[field]
    _assert_invalid(schema, event)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    (
        ("decision_id", "not-a-uuid"),
        ("claim_id", "not-a-uuid"),
        ("run_id", "not-a-uuid"),
        ("config_hash", "abc123"),
        ("policy_version", "   "),
        ("decided_at", "September 8 sometime"),
        ("extractor_provider", ""),
        ("judge_provider", "   "),
        ("evidence_bar", ""),
    ),
)
def test_ctr_011_rejects_blank_or_malformed_identity(
    field: str,
    bad_value: str,
) -> None:
    schema = _decision_event_schema()
    event = _valid_event()
    _assert_valid(schema, event)
    event[field] = bad_value
    _assert_invalid(schema, event)


@pytest.mark.parametrize("disposition", ("review", "human_review", "pending_approval"))
def test_ctr_011_has_no_human_review_or_approval_disposition(
    disposition: str,
) -> None:
    schema = _decision_event_schema()
    event = _valid_event()
    _assert_valid(schema, event)
    event["disposition"] = disposition
    _assert_invalid(schema, event)


@pytest.mark.parametrize("field", ("human_review_id", "approved_by", "approval_status"))
def test_ctr_011_has_no_human_approval_dependency(field: str) -> None:
    schema = _decision_event_schema()
    event = _valid_event()
    _assert_valid(schema, event)
    event[field] = "human-gate"
    _assert_invalid(schema, event)


@pytest.mark.parametrize(
    ("disposition", "mutation"),
    (
        ("accept", {"accepted_fact_refs": []}),
        ("accept", {"follow_up_research_task_refs": [RESEARCH_TASK_ID]}),
        ("reject", {"accepted_fact_refs": [FACT_ID]}),
        ("reject", {"follow_up_research_task_refs": [RESEARCH_TASK_ID]}),
        ("abstain", {"accepted_fact_refs": [FACT_ID]}),
        ("abstain", {"follow_up_research_task_refs": [RESEARCH_TASK_ID]}),
        ("follow_up", {"follow_up_research_task_refs": []}),
        ("follow_up", {"accepted_fact_refs": [FACT_ID]}),
    ),
)
def test_ctr_011_rejects_disposition_payload_contradictions(
    disposition: str,
    mutation: dict[str, Any],
) -> None:
    schema = _decision_event_schema()
    event = _valid_event(disposition)
    _assert_valid(schema, event)
    event.update(mutation)
    _assert_invalid(schema, event)


@pytest.mark.parametrize("disposition", ("accept", "follow_up"))
def test_ctr_011_requires_its_disposition_reference_payload(disposition: str) -> None:
    schema = _decision_event_schema()
    event = _valid_event(disposition)
    _assert_valid(schema, event)
    field = "accepted_fact_refs" if disposition == "accept" else "follow_up_research_task_refs"
    del event[field]
    _assert_invalid(schema, event)


@pytest.mark.parametrize("disposition", ("reject", "abstain"))
@pytest.mark.parametrize(
    ("field", "bad_value"),
    (
        ("reason_codes", []),
        ("reason_codes", ["duplicate_reason", "duplicate_reason"]),
        ("reason_codes", ["Not Machine Readable"]),
        ("reason_detail", ""),
        ("reason_detail", "   "),
    ),
)
def test_ctr_011_requires_explicit_reject_and_abstain_reasons(
    disposition: str,
    field: str,
    bad_value: object,
) -> None:
    schema = _decision_event_schema()
    event = _valid_event(disposition)
    _assert_valid(schema, event)
    event[field] = bad_value
    _assert_invalid(schema, event)


def test_ctr_011_closes_event_and_evidence_assessment_objects() -> None:
    schema = _decision_event_schema()
    event = _valid_event()
    _assert_valid(schema, event)

    extra_event_field = deepcopy(event)
    extra_event_field["manual_override"] = True
    _assert_invalid(schema, extra_event_field)

    extra_assessment_field = deepcopy(event)
    assessment = extra_assessment_field["evidence_assessment"]
    assert isinstance(assessment, dict)
    assessment["judge_notes"] = "uncontracted state"
    _assert_invalid(schema, extra_assessment_field)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    (
        ("evidence_refs", []),
        ("evidence_refs", [EVIDENCE_ID, EVIDENCE_ID]),
        ("evidence_refs", ["not-a-uuid"]),
        (
            "independence_groups",
            ["official-register:primary", "official-register:primary"],
        ),
        ("result", "maybe"),
    ),
)
def test_ctr_011_rejects_ambiguous_evidence_assessments(
    field: str,
    bad_value: object,
) -> None:
    schema = _decision_event_schema()
    event = _valid_event()
    _assert_valid(schema, event)
    assessment = event["evidence_assessment"]
    assert isinstance(assessment, dict)
    assessment[field] = bad_value
    _assert_invalid(schema, event)
