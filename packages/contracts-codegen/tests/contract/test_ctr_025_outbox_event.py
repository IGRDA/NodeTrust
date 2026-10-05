"""CTR-025 contract tests for authoritative outbox and projection checkpoints.

The schema can close and bound one record.  Ordering, transactional publication,
idempotent application, and replay equivalence span records or storage engines; those
obligations therefore have explicit machine-readable enforcement annotations below.
"""

from __future__ import annotations

import copy
import importlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol, cast

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "outbox_event.schema.json"

EVENT_ID = "10000000-0000-4000-8000-000000000025"
NEXT_EVENT_ID = "10000000-0000-4000-8000-000000000026"
THIRD_EVENT_ID = "10000000-0000-4000-8000-000000000027"
TRANSACTION_ID = "20000000-0000-4000-8000-000000000025"
AGGREGATE_ID = "30000000-0000-4000-8000-000000000025"
FACT_ID = "40000000-0000-4000-8000-000000000025"
RUN_ID = "50000000-0000-4000-8000-000000000025"
SUBJECT_ID = "60000000-0000-4000-8000-000000000025"
OBJECT_ID = "70000000-0000-4000-8000-000000000025"

SEMANTIC_ARTIFACT_DIGEST = f"sha256:{'a' * 64}"
SEMANTIC_CLAIM_KEY = f"sha256:{'b' * 64}"
PAYLOAD_DIGEST = f"sha256:{'c' * 64}"
NEXT_PAYLOAD_DIGEST = f"sha256:{'d' * 64}"
THIRD_PAYLOAD_DIGEST = f"sha256:{'e' * 64}"
IDEMPOTENCY_KEY = f"sha256:{'f' * 64}"
SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")

_DELETE = object()


class _ValidationError(Protocol):
    @property
    def json_path(self) -> str: ...

    @property
    def message(self) -> str: ...


class _Validator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationError]: ...


class _ValidatorClass(Protocol):
    def check_schema(self, schema: object) -> None: ...

    def __call__(self, schema: object, *, format_checker: object) -> _Validator: ...


class _FormatCheckerClass(Protocol):
    def __call__(self) -> object: ...


def _jsonschema_types() -> tuple[_ValidatorClass, _FormatCheckerClass]:
    """Load the optional contract-test dependency without weakening strict mypy."""
    module = importlib.import_module("jsonschema")
    validator_class = cast(_ValidatorClass, getattr(module, "Draft202012Validator"))
    format_checker_class = cast(_FormatCheckerClass, getattr(module, "FormatChecker"))
    return validator_class, format_checker_class


def _load_schema() -> dict[str, object]:
    assert SCHEMA_PATH.is_file(), (
        "CTR_025 requires contracts/schema/outbox_event.schema.json; "
        "T047 is red until the schema exists"
    )
    decoded: object = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(decoded, dict), "CTR_025 schema root must be a JSON object"
    return cast(dict[str, object], decoded)


def _schema_errors(instance: object) -> list[str]:
    schema = _load_schema()
    validator_class, format_checker_class = _jsonschema_types()
    validator_class.check_schema(schema)
    validator = validator_class(schema, format_checker=format_checker_class())
    errors = sorted(validator.iter_errors(instance), key=lambda error: error.json_path)
    return [f"{error.json_path}: {error.message}" for error in errors]


def _assert_valid(instance: object) -> None:
    errors = _schema_errors(instance)
    assert not errors, "CTR_025 valid fixture was rejected:\n" + "\n".join(errors)


def _assert_invalid(instance: object) -> None:
    errors = _schema_errors(instance)
    assert errors, f"CTR_025 malformed record was accepted: {instance!r}"


def _outbox_event(
    *,
    event_id: str = EVENT_ID,
    position: int = 1,
    payload_digest: str = PAYLOAD_DIGEST,
    payload_kind: str = "fact_version_reference",
    event_type: str = "CREATE",
) -> dict[str, object]:
    if payload_kind == "fact_projection":
        projection: dict[str, object] = {
            "kind": "fact_projection",
            "fact_id": FACT_ID,
            "fact_version": 1,
            "relationship": {
                "subject_id": SUBJECT_ID,
                "predicate": "controls",
                "object_id": OBJECT_ID,
                "state": "ACCEPTED",
            },
        }
    else:
        projection = {
            "kind": payload_kind,
            "fact_id": FACT_ID,
            "fact_version": 1,
        }

    return {
        "kind": "outbox_event",
        "schema_version": "1.0.0",
        "event_id": event_id,
        "position": position,
        "transaction_id": TRANSACTION_ID,
        "aggregate": {
            "aggregate_type": "fact",
            "aggregate_id": AGGREGATE_ID,
            "fact_id": FACT_ID,
            "fact_version": 1,
        },
        "run_id": RUN_ID,
        "semantic_artifact_digest": SEMANTIC_ARTIFACT_DIGEST,
        "semantic_claim_key": SEMANTIC_CLAIM_KEY,
        "event_type": event_type,
        "projection_version": "1.0.0",
        "recorded_at": "2026-09-08T00:00:00Z",
        "payload_digest": payload_digest,
        "payload_size_bytes": 256,
        "projection": projection,
        "idempotency_key": IDEMPOTENCY_KEY,
        "source_authority": "postgresql",
    }


def _checkpoint(*, applied: bool = False) -> dict[str, object]:
    return {
        "kind": "projection_checkpoint",
        "schema_version": "1.0.0",
        "consumer_id": "neo4j-projector-primary",
        "projection_id": "company-knowledge-graph",
        "projection_version": "1.0.0",
        "last_applied_position": 1 if applied else 0,
        "last_applied_event_id": EVENT_ID if applied else None,
        "last_applied_payload_digest": PAYLOAD_DIGEST if applied else None,
        "last_applied_at": "2026-09-08T00:00:01Z" if applied else None,
        "rebuild_from_position": 0,
        "source_authority": "postgresql",
    }


def _changed(
    document: dict[str, object], path: tuple[str, ...], value: object
) -> dict[str, object]:
    assert path
    result = copy.deepcopy(document)
    parent = result
    for component in path[:-1]:
        child = parent.get(component)
        assert isinstance(child, dict), f"fixture path is not an object: {path!r}"
        parent = cast(dict[str, object], child)
    if value is _DELETE:
        parent.pop(path[-1], None)
    else:
        parent[path[-1]] = value
    return result


def _constraint(schema: object, annotation: str, constraint_id: str) -> dict[str, object] | None:
    """Return one well-formed uniquely identified contract annotation."""
    if not isinstance(schema, dict):
        return None
    candidates = schema.get(annotation)
    if not isinstance(candidates, list):
        return None
    matches: list[dict[str, object]] = []
    for candidate in candidates:
        if isinstance(candidate, dict) and candidate.get("id") == constraint_id:
            matches.append(cast(dict[str, object], candidate))
    if len(matches) != 1:
        return None
    return matches[0]


def _checkpoint_state(checkpoint: object) -> tuple[list[str], int, str | None, str | None]:
    if not isinstance(checkpoint, dict):
        return ["checkpoint:not-an-object"], 0, None, None

    position = checkpoint.get("last_applied_position")
    event_id = checkpoint.get("last_applied_event_id")
    digest = checkpoint.get("last_applied_payload_digest")
    if isinstance(position, bool) or not isinstance(position, int) or position < 0:
        return ["checkpoint:invalid-position"], 0, None, None
    if event_id is not None and not isinstance(event_id, str):
        return ["checkpoint:invalid-event-id"], position, None, None
    if digest is not None and (
        not isinstance(digest, str) or SHA256_PATTERN.fullmatch(digest) is None
    ):
        return ["checkpoint:invalid-digest"], position, event_id, None
    if position == 0 and (event_id is not None or digest is not None):
        return ["checkpoint:event-zero-must-be-empty"], position, event_id, digest
    if position > 0 and (not event_id or not digest):
        return ["checkpoint:applied-event-must-be-complete"], position, event_id, digest
    return [], position, event_id, digest


def _apply_projection_sequence(
    events: object, checkpoint: object
) -> tuple[list[str], int, str | None, str | None]:
    """Small state oracle for requirements that JSON Schema cannot express."""
    errors, position, event_id, digest = _checkpoint_state(checkpoint)
    if errors:
        return errors, position, event_id, digest
    if not isinstance(events, list):
        return ["events:not-an-array"], position, event_id, digest

    for index, candidate in enumerate(events):
        if not isinstance(candidate, dict):
            errors.append(f"event-{index}:not-an-object")
            break
        candidate_position = candidate.get("position")
        candidate_id = candidate.get("event_id")
        candidate_digest = candidate.get("payload_digest")
        if (
            isinstance(candidate_position, bool)
            or not isinstance(candidate_position, int)
            or candidate_position < 1
            or not isinstance(candidate_id, str)
            or not candidate_id
            or not isinstance(candidate_digest, str)
            or SHA256_PATTERN.fullmatch(candidate_digest) is None
        ):
            errors.append(f"event-{index}:malformed")
            break

        if candidate_position == position:
            if candidate_id == event_id and candidate_digest == digest:
                continue
            errors.append(f"event-{index}:position-conflict")
            break

        expected_position = position + 1
        if candidate_position < expected_position:
            errors.append(f"event-{index}:stale-conflict")
            break
        if candidate_position > expected_position:
            errors.append(
                f"event-{index}:gap-expected-{expected_position}-got-{candidate_position}"
            )
            break

        position = candidate_position
        event_id = candidate_id
        digest = candidate_digest

    return errors, position, event_id, digest


DATABASE_CONSTRAINTS: dict[str, dict[str, object]] = {
    "same-transaction-publication": {
        "id": "same-transaction-publication",
        "enforced_by": "postgres-commit-function",
        "operation": "atomic-insert-with-accepted-fact-change",
        "transaction_pointer": "/transaction_id",
    },
    "event-identity-uniqueness": {
        "id": "event-identity-uniqueness",
        "enforced_by": "postgres-unique-constraint",
        "fields": ["/event_id"],
    },
    "ordered-position-uniqueness": {
        "id": "ordered-position-uniqueness",
        "enforced_by": "postgres-unique-constraint",
        "fields": ["/position"],
    },
    "monotonic-position-allocation": {
        "id": "monotonic-position-allocation",
        "enforced_by": "postgres-sequence",
        "field": "/position",
        "rule": "strictly-increasing",
    },
    "idempotency-identity-uniqueness": {
        "id": "idempotency-identity-uniqueness",
        "enforced_by": "postgres-unique-constraint",
        "fields": ["/idempotency_key"],
    },
    "checkpoint-identity-uniqueness": {
        "id": "checkpoint-identity-uniqueness",
        "enforced_by": "postgres-unique-constraint",
        "fields": ["/consumer_id", "/projection_id", "/projection_version"],
    },
}

RUNTIME_CONSTRAINTS: dict[str, dict[str, object]] = {
    "deterministic-payload-digest": {
        "id": "deterministic-payload-digest",
        "enforced_by": "projector-runtime",
        "algorithm": "sha-256",
        "canonicalization": "rfc8785",
        "input_pointer": "/projection",
        "digest_pointer": "/payload_digest",
    },
    "deterministic-idempotency-identity": {
        "id": "deterministic-idempotency-identity",
        "enforced_by": "publisher-runtime",
        "algorithm": "sha-256",
        "canonicalization": "rfc8785",
        "input_pointers": [
            "/semantic_artifact_digest",
            "/semantic_claim_key",
            "/event_type",
            "/aggregate/aggregate_id",
            "/aggregate/fact_version",
        ],
        "identity_pointer": "/idempotency_key",
    },
    "contiguous-ordered-apply": {
        "id": "contiguous-ordered-apply",
        "enforced_by": "projector-runtime",
        "event_position_pointer": "/position",
        "checkpoint_position_pointer": "/last_applied_position",
        "rule": "event_position == last_applied_position + 1",
    },
    "duplicate-event-no-op": {
        "id": "duplicate-event-no-op",
        "enforced_by": "projector-runtime",
        "identity_pointers": ["/position", "/event_id", "/payload_digest"],
        "effect": "no-op",
    },
    "gap-rejection-and-resume": {
        "id": "gap-rejection-and-resume",
        "enforced_by": "projector-runtime",
        "rule": "event_position > last_applied_position + 1",
        "effect": "reject-and-resume-from-missing-position",
    },
    "checkpoint-consistency": {
        "id": "checkpoint-consistency",
        "enforced_by": "projector-runtime",
        "rule": "advance-only-after-committed-event-projection-succeeds",
        "checkpoint_tuple": [
            "/last_applied_position",
            "/last_applied_event_id",
            "/last_applied_payload_digest",
            "/last_applied_at",
        ],
    },
    "event-zero-rebuild-equivalence": {
        "id": "event-zero-rebuild-equivalence",
        "enforced_by": "projection-replay-test",
        "invariant": "INV-070",
        "origin_position": 0,
        "equivalent_to": "incremental-projection",
    },
}


def test_CTR_025_annotation_lookup_handles_hostile_shapes_without_schema() -> None:
    annotation = "x-nodetrust-runtime-constraints"
    expected = RUNTIME_CONSTRAINTS["duplicate-event-no-op"]
    valid: object = {annotation: [expected, {"id": "unrelated", "extra": True}]}

    assert _constraint(valid, annotation, "duplicate-event-no-op") == expected
    assert _constraint(None, annotation, "duplicate-event-no-op") is None
    assert _constraint({}, annotation, "duplicate-event-no-op") is None
    assert _constraint({annotation: "wrong-type"}, annotation, "duplicate-event-no-op") is None
    assert _constraint({annotation: [None, [], {"id": 7}]}, annotation, "x") is None
    assert (
        _constraint({annotation: [expected, expected]}, annotation, "duplicate-event-no-op") is None
    )


def test_CTR_025_projector_oracle_audits_order_duplicate_gap_and_resume() -> None:
    zero: dict[str, object] = {
        "last_applied_position": 0,
        "last_applied_event_id": None,
        "last_applied_payload_digest": None,
    }
    first = _outbox_event()
    second = _outbox_event(event_id=NEXT_EVENT_ID, position=2, payload_digest=NEXT_PAYLOAD_DIGEST)
    third = _outbox_event(event_id=THIRD_EVENT_ID, position=3, payload_digest=THIRD_PAYLOAD_DIGEST)

    assert _apply_projection_sequence([], zero) == ([], 0, None, None)
    assert _apply_projection_sequence([first, second], zero) == (
        [],
        2,
        NEXT_EVENT_ID,
        NEXT_PAYLOAD_DIGEST,
    )
    assert _apply_projection_sequence([first, first, second], zero) == (
        [],
        2,
        NEXT_EVENT_ID,
        NEXT_PAYLOAD_DIGEST,
    )

    wrong_events = _apply_projection_sequence(None, zero)
    wrong_checkpoint = _apply_projection_sequence([], None)
    malformed = _apply_projection_sequence([{}], zero)
    conflicting_duplicate = _apply_projection_sequence(
        [first, _changed(first, ("event_id",), NEXT_EVENT_ID)], zero
    )
    reordered = _apply_projection_sequence([second, first], zero)
    gap = _apply_projection_sequence([first, third], zero)

    assert wrong_events[0] == ["events:not-an-array"]
    assert wrong_checkpoint[0] == ["checkpoint:not-an-object"]
    assert malformed[0] == ["event-0:malformed"]
    assert conflicting_duplicate[0] == ["event-1:position-conflict"]
    assert reordered[0] == ["event-0:gap-expected-1-got-2"]
    assert gap[:2] == (["event-1:gap-expected-2-got-3"], 1)

    after_first = {
        "last_applied_position": 1,
        "last_applied_event_id": EVENT_ID,
        "last_applied_payload_digest": PAYLOAD_DIGEST,
    }
    assert _apply_projection_sequence([second, third], after_first) == (
        [],
        3,
        THIRD_EVENT_ID,
        THIRD_PAYLOAD_DIGEST,
    )
    inconsistent_zero = _changed(zero, ("last_applied_event_id",), EVENT_ID)
    assert _apply_projection_sequence([], inconsistent_zero)[0] == [
        "checkpoint:event-zero-must-be-empty"
    ]


def test_CTR_025_schema_is_registered_as_closed_draft_2020_12() -> None:
    schema = _load_schema()
    validator_class, _ = _jsonschema_types()

    assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
    schema_id = schema.get("$id")
    assert isinstance(schema_id, str)
    assert schema_id.startswith("https://")
    assert schema_id.endswith("/outbox_event.schema.json")
    assert schema.get("title") == "OutboxEvent"
    assert schema.get("unevaluatedProperties") is False
    variants = schema.get("oneOf")
    assert isinstance(variants, list) and len(variants) == 2
    validator_class.check_schema(schema)


def test_CTR_025_declares_exact_database_and_runtime_enforcement() -> None:
    schema = _load_schema()

    for constraint_id, expected in DATABASE_CONSTRAINTS.items():
        assert _constraint(schema, "x-nodetrust-database-constraints", constraint_id) == expected, (
            f"CTR_025 missing exact database constraint {constraint_id!r}"
        )
    for constraint_id, expected in RUNTIME_CONSTRAINTS.items():
        assert _constraint(schema, "x-nodetrust-runtime-constraints", constraint_id) == expected, (
            f"CTR_025 missing exact runtime constraint {constraint_id!r}"
        )


def test_CTR_025_valid_event_and_checkpoint_fixtures_are_explicit() -> None:
    for event_type in ("CREATE", "RETIRE", "SUPERSEDE"):
        _assert_valid(_outbox_event(payload_kind="fact_version_reference", event_type=event_type))
    _assert_valid(_outbox_event(payload_kind="fact_projection"))
    _assert_valid(_checkpoint(applied=False))
    _assert_valid(_checkpoint(applied=True))


@pytest.mark.parametrize(
    "instance",
    [None, True, 1, "outbox_event", [], [None], {}],
    ids=["null", "boolean", "number", "string", "empty-array", "array", "empty-object"],
)
def test_CTR_025_record_rejects_non_object_and_ambiguous_roots(instance: object) -> None:
    _assert_invalid(instance)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("kind",), "unknown_record"),
        (("schema_version",), ""),
        (("schema_version",), "version-one"),
        (("event_id",), "not-a-uuid"),
        (("position",), 0),
        (("position",), False),
        (("position",), 9_223_372_036_854_775_808),
        (("transaction_id",), ""),
        (("aggregate", "aggregate_type"), "entity"),
        (("aggregate", "aggregate_id"), "not-a-uuid"),
        (("aggregate", "fact_id"), "not-a-uuid"),
        (("aggregate", "fact_version"), 0),
        (("run_id",), "not-a-uuid"),
        (("semantic_artifact_digest",), f"sha256:{'A' * 64}"),
        (("semantic_claim_key",), ""),
        (("event_type",), "UNKNOWN"),
        (("projection_version",), "latest"),
        (("recorded_at",), "2026-09-08T00:00:00"),
        (("payload_digest",), "sha256:short"),
        (("payload_size_bytes",), 0),
        (("payload_size_bytes",), "256"),
        (("payload_size_bytes",), 16_777_217),
        (("idempotency_key",), ""),
        (("source_authority",), "neo4j"),
    ],
    ids=lambda value: str(value),
)
def test_CTR_025_event_rejects_blank_malformed_unbounded_or_unknown_values(
    path: tuple[str, ...], value: object
) -> None:
    _assert_invalid(_changed(_outbox_event(), path, value))


@pytest.mark.parametrize(
    "path",
    [
        ("event_id",),
        ("kind",),
        ("schema_version",),
        ("position",),
        ("transaction_id",),
        ("aggregate",),
        ("aggregate", "aggregate_type"),
        ("aggregate", "aggregate_id"),
        ("aggregate", "fact_id"),
        ("aggregate", "fact_version"),
        ("run_id",),
        ("semantic_artifact_digest",),
        ("semantic_claim_key",),
        ("event_type",),
        ("projection_version",),
        ("recorded_at",),
        ("payload_digest",),
        ("payload_size_bytes",),
        ("projection",),
        ("idempotency_key",),
        ("source_authority",),
    ],
    ids=lambda path: ".".join(path),
)
def test_CTR_025_event_rejects_missing_identity_or_authority(
    path: tuple[str, ...],
) -> None:
    _assert_invalid(_changed(_outbox_event(), path, _DELETE))


@pytest.mark.parametrize(
    ("payload_kind", "path", "value"),
    [
        ("fact_version_reference", ("projection", "kind"), "unknown"),
        ("fact_version_reference", ("projection", "fact_id"), "not-a-uuid"),
        ("fact_version_reference", ("projection", "fact_version"), 0),
        ("fact_version_reference", ("projection", "relationship"), {}),
        ("fact_projection", ("projection", "relationship", "subject_id"), ""),
        ("fact_projection", ("projection", "relationship", "predicate"), ""),
        ("fact_projection", ("projection", "relationship", "predicate"), "x" * 129),
        ("fact_projection", ("projection", "relationship", "object_id"), "bad"),
        ("fact_projection", ("projection", "relationship", "state"), "UNKNOWN"),
    ],
    ids=lambda value: str(value),
)
def test_CTR_025_projection_payload_is_typed_bounded_and_unambiguous(
    payload_kind: str, path: tuple[str, ...], value: object
) -> None:
    _assert_invalid(_changed(_outbox_event(payload_kind=payload_kind), path, value))


@pytest.mark.parametrize(
    ("payload_kind", "path"),
    [
        ("fact_version_reference", ("projection", "kind")),
        ("fact_version_reference", ("projection", "fact_id")),
        ("fact_version_reference", ("projection", "fact_version")),
        ("fact_projection", ("projection", "kind")),
        ("fact_projection", ("projection", "fact_id")),
        ("fact_projection", ("projection", "fact_version")),
        ("fact_projection", ("projection", "relationship")),
        ("fact_projection", ("projection", "relationship", "subject_id")),
        ("fact_projection", ("projection", "relationship", "predicate")),
        ("fact_projection", ("projection", "relationship", "object_id")),
        ("fact_projection", ("projection", "relationship", "state")),
    ],
    ids=lambda value: str(value),
)
def test_CTR_025_projection_payload_rejects_missing_variant_state(
    payload_kind: str, path: tuple[str, ...]
) -> None:
    _assert_invalid(_changed(_outbox_event(payload_kind=payload_kind), path, _DELETE))


@pytest.mark.parametrize(
    ("base", "path"),
    [
        (_outbox_event(), ("unexpected",)),
        (_outbox_event(), ("aggregate", "unexpected")),
        (_outbox_event(), ("projection", "unexpected")),
        (
            _outbox_event(payload_kind="fact_projection"),
            ("projection", "relationship", "unexpected"),
        ),
        (_checkpoint(), ("unexpected",)),
    ],
    ids=["event", "aggregate", "reference", "inline-payload", "checkpoint"],
)
def test_CTR_025_every_instance_object_is_closed(
    base: dict[str, object], path: tuple[str, ...]
) -> None:
    _assert_invalid(_changed(base, path, "must-not-be-accepted"))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("kind",), "outbox_event"),
        (("schema_version",), ""),
        (("consumer_id",), ""),
        (("consumer_id",), "x" * 129),
        (("projection_id",), ""),
        (("projection_version",), "latest"),
        (("last_applied_position",), -1),
        (("last_applied_position",), False),
        (("last_applied_position",), 9_223_372_036_854_775_808),
        (("rebuild_from_position",), 1),
        (("source_authority",), "neo4j"),
    ],
    ids=lambda value: str(value),
)
def test_CTR_025_checkpoint_rejects_malformed_unbounded_or_false_authority(
    path: tuple[str, ...], value: object
) -> None:
    _assert_invalid(_changed(_checkpoint(), path, value))


@pytest.mark.parametrize(
    "path",
    [
        ("kind",),
        ("schema_version",),
        ("consumer_id",),
        ("projection_id",),
        ("projection_version",),
        ("last_applied_position",),
        ("last_applied_event_id",),
        ("last_applied_payload_digest",),
        ("last_applied_at",),
        ("rebuild_from_position",),
        ("source_authority",),
    ],
    ids=lambda path: ".".join(path),
)
def test_CTR_025_checkpoint_rejects_missing_progress_state(
    path: tuple[str, ...],
) -> None:
    _assert_invalid(_changed(_checkpoint(), path, _DELETE))


@pytest.mark.parametrize(
    ("applied", "path", "value"),
    [
        (False, ("last_applied_event_id",), EVENT_ID),
        (False, ("last_applied_payload_digest",), PAYLOAD_DIGEST),
        (False, ("last_applied_at",), "2026-09-08T00:00:01Z"),
        (True, ("last_applied_event_id",), None),
        (True, ("last_applied_payload_digest",), None),
        (True, ("last_applied_at",), None),
        (True, ("last_applied_event_id",), "not-a-uuid"),
        (True, ("last_applied_payload_digest",), "sha256:short"),
        (True, ("last_applied_at",), "2026-09-08T00:00:01"),
    ],
    ids=lambda value: str(value),
)
def test_CTR_025_checkpoint_progress_tuple_cannot_be_contradictory(
    applied: bool, path: tuple[str, ...], value: object
) -> None:
    _assert_invalid(_changed(_checkpoint(applied=applied), path, value))
