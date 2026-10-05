"""CTR-020 contract tests for the DELTA query boundary.

These tests deliberately validate wire values through JSON Schema.  Application types are
generated from that schema, so accepting a hand-written lookalike is not sufficient.
"""

from __future__ import annotations

import json
from copy import deepcopy
from importlib import import_module
from pathlib import Path
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "query_delta.schema.json"


JsonObject = dict[str, Any]


def _load_schema() -> JsonObject:
    assert SCHEMA_PATH.is_file(), (
        "CTR-020 is accepted, but contracts/schema/query_delta.schema.json does not exist"
    )
    value: object = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(value, dict), "CTR-020 must be a JSON object schema"
    schema = value
    jsonschema = import_module("jsonschema")
    jsonschema.Draft202012Validator.check_schema(schema)
    return schema


def _validation_errors(instance: JsonObject) -> list[str]:
    jsonschema = import_module("jsonschema")
    validator = jsonschema.Draft202012Validator(
        _load_schema(),
        format_checker=jsonschema.FormatChecker(),
    )
    return [error.message for error in validator.iter_errors(instance)]


def _assert_valid(instance: JsonObject) -> None:
    assert _validation_errors(instance) == []


def _assert_invalid(instance: JsonObject) -> None:
    assert _validation_errors(instance), f"unexpectedly accepted: {instance!r}"


def _scope() -> JsonObject:
    return {
        "entity_refs": ["entity:gb:01234567"],
        "predicate_ids": ["company.director"],
        "jurisdictions": ["GB"],
    }


def _request(*, temporal_view: str = "world") -> JsonObject:
    return {
        "kind": "delta_request",
        "from": "2026-08-01T00:00:00Z",
        "to": "2026-09-01T00:00:00Z",
        "temporal_view": temporal_view,
        "scope": _scope(),
    }


def _fact_ref(version_no: int) -> JsonObject:
    return {
        "fact_id": "fact:company-director:01234567:alice-example",
        "version_no": version_no,
    }


def _citation() -> JsonObject:
    return {
        "fact_id": "fact:company-director:01234567:alice-example",
        "evidence_id": "evidence:companies-house:filing-2026-08-17:span-4",
    }


def _created_change() -> JsonObject:
    return {
        "change_id": "change:2026-08-17:director-created",
        "change_type": "created",
        "fact_before": None,
        "fact_after": _fact_ref(1),
        "cause": "new_evidence",
        "evidence_added": ["evidence:companies-house:filing-2026-08-17:span-4"],
        "citations": [_citation()],
        "detected_at": "2026-08-18T09:30:00Z",
        "effective_at": "2026-08-17",
        "effective_at_unknown_reason": None,
        "policy_version": "policy-2026-08-01",
        "extractor_version": "extractor-4.2.0",
    }


def _retired_change() -> JsonObject:
    change = _created_change()
    change.update(
        {
            "change_id": "change:2026-08-20:director-retired",
            "change_type": "retired",
            "fact_before": _fact_ref(1),
            "fact_after": None,
            "effective_at": "2026-08-20",
            "evidence_added": ["evidence:companies-house:resignation-2026-08-20:span-2"],
            "citations": [
                {
                    "fact_id": "fact:company-director:01234567:alice-example",
                    "evidence_id": ("evidence:companies-house:resignation-2026-08-20:span-2"),
                }
            ],
        }
    )
    return change


def _superseded_change() -> JsonObject:
    change = _created_change()
    change.update(
        {
            "change_id": "change:2026-08-24:director-superseded",
            "change_type": "superseded",
            "fact_before": _fact_ref(1),
            "fact_after": _fact_ref(2),
            "cause": "correction",
        }
    )
    return change


def _coverage() -> JsonObject:
    return {
        "checked_source_ids": ["source:companies-house"],
        "overdue_source_ids": ["source:uk-gazette"],
        "unresolved": [
            {
                "subject_ref": "entity:gb:01234567",
                "reason": "regional-register-not-yet-available",
            }
        ],
    }


def _result_with_changes() -> JsonObject:
    return {
        "kind": "delta_result",
        "from": "2026-08-01T00:00:00Z",
        "to": "2026-09-01T00:00:00Z",
        "temporal_view": "world",
        "scope": _scope(),
        "outcome": "changes",
        "changes": [
            _created_change(),
            _retired_change(),
            _superseded_change(),
        ],
        "unknowns": [],
        "coverage": _coverage(),
    }


def _no_supported_change_result() -> JsonObject:
    result = _result_with_changes()
    result.update(
        {
            "outcome": "no_supported_change",
            "changes": [],
            "unknowns": [
                {
                    "path": "/coverage/overdue_source_ids/0",
                    "reason": "source-overdue",
                }
            ],
        }
    )
    return result


def test_schema_is_a_registered_closed_draft_2020_12_contract() -> None:
    schema = _load_schema()
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == "https://nodetrust.dev/contracts/query_delta.schema.json"


@given(temporal_view=st.sampled_from(["world", "belief"]))
def test_request_has_a_bounded_interval_and_an_explicit_temporal_view(
    temporal_view: str,
) -> None:
    _assert_valid(_request(temporal_view=temporal_view))


@given(field=st.sampled_from(["from", "to", "temporal_view", "scope"]))
def test_request_cannot_make_its_interval_view_or_scope_implicit(field: str) -> None:
    request = _request()
    del request[field]
    _assert_invalid(request)


@given(
    field=st.sampled_from(["from", "to"]),
    invalid_value=st.sampled_from([None, "", "2026-08-01", "now", "not-a-timestamp"]),
)
def test_interval_endpoints_are_non_null_rfc3339_instants(
    field: str,
    invalid_value: object,
) -> None:
    request = _request()
    request[field] = invalid_value
    _assert_invalid(request)


@given(invalid_view=st.text(min_size=1).filter(lambda value: value not in {"world", "belief"}))
def test_temporal_view_vocabulary_is_closed(invalid_view: str) -> None:
    request = _request()
    request["temporal_view"] = invalid_view
    _assert_invalid(request)


def test_created_retired_and_superseded_items_are_distinguishable() -> None:
    _assert_valid(_result_with_changes())


def test_effective_at_accepts_a_dom_003_world_date() -> None:
    known_world_date = _result_with_changes()
    known_world_date["changes"] = [_created_change()]
    _assert_valid(known_world_date)


def test_effective_at_rejects_an_api_invented_midnight_instant() -> None:
    invented_midnight = _result_with_changes()
    invented_midnight["changes"] = [_created_change()]
    invented_midnight["changes"][0]["effective_at"] = "2026-08-17T00:00:00Z"
    _assert_invalid(invented_midnight)


@given(temporal_view=st.sampled_from(["world", "belief"]))
def test_result_echoes_the_temporal_view_it_answers(temporal_view: str) -> None:
    result = _result_with_changes()
    result["temporal_view"] = temporal_view
    _assert_valid(result)


@given(
    field=st.sampled_from(
        [
            "from",
            "to",
            "temporal_view",
            "scope",
            "outcome",
            "changes",
            "unknowns",
            "coverage",
        ]
    )
)
def test_result_cannot_omit_its_query_context_or_knowledge_state(field: str) -> None:
    result = _result_with_changes()
    del result[field]
    _assert_invalid(result)


@given(
    change_type=st.sampled_from(["created", "retired", "superseded"]),
    before_present=st.booleans(),
    after_present=st.booleans(),
)
def test_change_variant_requires_the_semantic_before_after_shape(
    change_type: str,
    before_present: bool,
    after_present: bool,
) -> None:
    required_shape = {
        "created": (False, True),
        "retired": (True, False),
        "superseded": (True, True),
    }
    change = _created_change()
    change["change_type"] = change_type
    change["fact_before"] = _fact_ref(1) if before_present else None
    change["fact_after"] = _fact_ref(2) if after_present else None
    result = _result_with_changes()
    result["changes"] = [change]

    if (before_present, after_present) == required_shape[change_type]:
        _assert_valid(result)
    else:
        _assert_invalid(result)


@given(cause=st.sampled_from(["new_evidence", "re_evaluation", "policy_change", "correction"]))
def test_every_registered_change_cause_is_wire_visible(cause: str) -> None:
    result = _result_with_changes()
    change = _created_change()
    change["cause"] = cause
    result["changes"] = [change]
    _assert_valid(result)


@given(
    field=st.sampled_from(
        [
            "change_id",
            "change_type",
            "fact_before",
            "fact_after",
            "cause",
            "evidence_added",
            "citations",
            "detected_at",
            "effective_at",
            "effective_at_unknown_reason",
            "policy_version",
            "extractor_version",
        ]
    )
)
def test_change_items_cannot_omit_audit_or_temporal_context(field: str) -> None:
    result = _result_with_changes()
    result["changes"] = [_created_change()]
    del result["changes"][0][field]
    _assert_invalid(result)


def test_maintain_is_not_a_delta_and_unregistered_causes_are_rejected() -> None:
    maintained = _result_with_changes()
    maintained["changes"][0]["change_type"] = "maintained"
    _assert_invalid(maintained)

    unexplained = _result_with_changes()
    unexplained["changes"][0]["cause"] = "source_changed"
    _assert_invalid(unexplained)


@given(field=st.sampled_from(["evidence_added", "citations"]))
def test_every_change_has_non_empty_exact_support_references(field: str) -> None:
    result = _result_with_changes()
    result["changes"] = [_created_change()]
    result["changes"][0][field] = []
    _assert_invalid(result)


@given(missing=st.sampled_from(["fact_id", "evidence_id"]))
def test_a_citation_is_an_exact_fact_to_evidence_reference(missing: str) -> None:
    result = _result_with_changes()
    result["changes"] = [_created_change()]
    del result["changes"][0]["citations"][0][missing]
    _assert_invalid(result)


@given(field=st.sampled_from(["fact_id", "evidence_id"]))
def test_citation_identifiers_cannot_be_placeholders(field: str) -> None:
    result = _result_with_changes()
    result["changes"] = [_created_change()]
    result["changes"][0]["citations"][0][field] = ""
    _assert_invalid(result)


def test_reference_lists_reject_duplicates_and_free_text_substitutes() -> None:
    duplicate_evidence = _result_with_changes()
    evidence_id = duplicate_evidence["changes"][0]["evidence_added"][0]
    duplicate_evidence["changes"][0]["evidence_added"] = [evidence_id, evidence_id]
    _assert_invalid(duplicate_evidence)

    prose_citation = _result_with_changes()
    prose_citation["changes"][0]["citations"] = [
        {"quote": "A statement without stable fact and evidence identifiers"}
    ]
    _assert_invalid(prose_citation)


def test_unknown_world_time_is_explicit_and_reasoned() -> None:
    result = _result_with_changes()
    change = _created_change()
    change["effective_at"] = None
    change["effective_at_unknown_reason"] = "source-did-not-state-effective-date"
    result["changes"] = [change]
    result["unknowns"] = [
        {
            "path": "/changes/0/effective_at",
            "reason": "source-did-not-state-effective-date",
        }
    ]
    _assert_valid(result)


def test_unknown_world_time_cannot_be_silent_or_contradict_a_known_time() -> None:
    silent = _result_with_changes()
    silent["changes"] = [_created_change()]
    silent["changes"][0]["effective_at"] = None
    silent["changes"][0]["effective_at_unknown_reason"] = None
    _assert_invalid(silent)

    contradictory = _result_with_changes()
    contradictory["changes"] = [_created_change()]
    contradictory["changes"][0]["effective_at_unknown_reason"] = "unknown"
    _assert_invalid(contradictory)


@given(field=st.sampled_from(["checked_source_ids", "overdue_source_ids", "unresolved"]))
def test_coverage_never_disappears_from_a_delta_result(field: str) -> None:
    result = _result_with_changes()
    del result["coverage"][field]
    _assert_invalid(result)


def test_no_supported_change_is_an_explicit_covered_result() -> None:
    _assert_valid(_no_supported_change_result())


def test_no_supported_change_cannot_hide_changes_or_omit_coverage() -> None:
    contradictory = _no_supported_change_result()
    contradictory["changes"] = [_created_change()]
    _assert_invalid(contradictory)

    uncovered = _no_supported_change_result()
    uncovered["coverage"] = {
        "checked_source_ids": [],
        "overdue_source_ids": [],
        "unresolved": [],
    }
    _assert_invalid(uncovered)


def test_changes_outcome_cannot_be_an_unexplained_empty_list() -> None:
    result = _result_with_changes()
    result["changes"] = []
    _assert_invalid(result)


@given(
    location=st.sampled_from(
        [
            (),
            ("scope",),
            ("coverage",),
            ("changes", 0),
            ("changes", 0, "fact_after"),
            ("changes", 0, "citations", 0),
            ("unknowns", 0),
            ("coverage", "unresolved", 0),
        ]
    ),
    unexpected_key=st.from_regex(r"x_[a-z]{1,12}", fullmatch=True),
)
def test_every_object_in_the_result_contract_is_closed(
    location: tuple[str | int, ...],
    unexpected_key: str,
) -> None:
    result = _result_with_changes()
    result["unknowns"] = [{"path": "/coverage/overdue_source_ids/0", "reason": "source-overdue"}]
    target: object = result
    for component in location:
        if isinstance(component, int):
            assert isinstance(target, list)
            target = target[component]
        else:
            assert isinstance(target, dict)
            target = target[component]
    assert isinstance(target, dict)
    target[unexpected_key] = "must-not-be-ignored"
    _assert_invalid(result)


@given(
    location=st.sampled_from([(), ("scope",)]),
    unexpected_key=st.from_regex(r"x_[a-z]{1,12}", fullmatch=True),
)
def test_every_object_in_the_request_contract_is_closed(
    location: tuple[str | int, ...],
    unexpected_key: str,
) -> None:
    request = deepcopy(_request())
    target: object = request
    for component in location:
        assert isinstance(component, str)
        assert isinstance(target, dict)
        target = target[component]
    assert isinstance(target, dict)
    target[unexpected_key] = "must-not-be-ignored"
    _assert_invalid(request)
