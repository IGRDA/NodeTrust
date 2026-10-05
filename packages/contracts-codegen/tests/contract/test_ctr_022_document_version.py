"""Executable contract tests for CTR-022 immutable DocumentVersion records."""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import date, datetime
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, NoReturn, Protocol, cast

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_ROOT = REPOSITORY_ROOT / "contracts" / "schema"
SCHEMA_PATH = SCHEMA_ROOT / "document_version.schema.json"
SCHEMA_ID = "https://nodetrust.local/schema/document_version.schema.json"

DOCUMENT_VERSION_ID = "10000000-0000-4000-8000-000000000001"
DOCUMENT_ID = "20000000-0000-4000-8000-000000000001"
SOURCE_ID = "30000000-0000-4000-8000-000000000001"
REQUEST_ID = "40000000-0000-4000-8000-000000000001"
DIGEST_HEX = "a" * 64
CONTENT_DIGEST = f"sha256:{DIGEST_HEX}"
BLOB_REF = f"blob:{CONTENT_DIGEST}"
REQUEST_DIGEST = "sha256:" + "b" * 64
RUNTIME_CONSTRAINTS_KEY = "x-nodetrust-runtime-constraints"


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


def _document_version_schema() -> dict[str, Any]:
    assert SCHEMA_PATH.is_file(), (
        "CTR-022 requires contracts/schema/document_version.schema.json; "
        "the accepted DocumentVersion contract is missing"
    )
    return _load_json_object(SCHEMA_PATH)


def _reject_network_resolution(uri: str) -> NoReturn:
    raise AssertionError(f"CTR-022 attempted non-local schema resolution: {uri}")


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


def _runtime_constraint(
    schema: dict[str, Any],
    constraint_id: str,
) -> dict[str, Any]:
    constraints = schema.get(RUNTIME_CONSTRAINTS_KEY)
    assert isinstance(constraints, list), (
        f"CTR-022 must declare {RUNTIME_CONSTRAINTS_KEY} as an array"
    )
    matches = [
        constraint
        for constraint in constraints
        if isinstance(constraint, dict) and constraint.get("id") == constraint_id
    ]
    assert len(matches) == 1, f"CTR-022 requires exactly one runtime constraint {constraint_id!r}"
    return cast(dict[str, Any], matches[0])


def _expected_runtime_constraints() -> dict[str, dict[str, Any]]:
    return {
        "immutable-content-identity": {
            "id": "immutable-content-identity",
            "operation": "immutable_after_publish",
            "scope": "/",
            "identity": [
                "/document_version_id",
                "/document_id",
                "/source_id",
                "/content_digest",
            ],
            "unique_tuple": ["/document_id", "/content_digest"],
        },
        "blob-integrity": {
            "id": "blob-integrity",
            "operation": "hash_retained_blob_and_compare",
            "algorithm": "sha-256",
            "blob": "/blob_ref",
            "digest": "/content_digest",
            "byte_size": "/byte_size",
            "verified_digest": "/integrity/verified_content_digest",
        },
        "temporal-order": {
            "id": "temporal-order",
            "operation": "interval_end_not_before_start",
            "intervals": [
                ["/valid_from", "/valid_to"],
                ["/recorded_from", "/recorded_to"],
            ],
        },
        "source-world-clock-gate": {
            "id": "source-world-clock-gate",
            "operation": "published_not_after_as_of",
            "published_at": "/published_at",
            "as_of": "/retrieval_context/world_clock_as_of",
            "mode": "/retrieval_context/mode",
            "future_result": "reject",
            "undated_replay": "reject",
        },
        "INV-024": {
            "id": "INV-024",
            "operation": "forbid_timestamp_derivation",
            "source": "/fetched_at",
            "target": "/valid_from",
        },
        "INV-066": {
            "id": "INV-066",
            "operation": "require_ingress_port",
            "pointer": "/retrieval_context/ingress_port",
            "value": "Source",
        },
    }


def _assert_runtime_annotations(schema: dict[str, Any]) -> None:
    for constraint_id, expected in _expected_runtime_constraints().items():
        assert _runtime_constraint(schema, constraint_id) == expected


def _parse_date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _content_integrity_errors(instance: object) -> list[str]:
    if not isinstance(instance, dict):
        return ["document-version:not-an-object"]
    errors: list[str] = []
    content_digest = instance.get("content_digest")
    blob_ref = instance.get("blob_ref")
    integrity = instance.get("integrity")

    if not isinstance(content_digest, str):
        errors.append("content-digest:missing-or-malformed")
    if not isinstance(blob_ref, str):
        errors.append("blob-ref:missing-or-malformed")
    if not isinstance(integrity, dict):
        errors.append("integrity:not-an-object")
        return errors

    verified_digest = integrity.get("verified_content_digest")
    if isinstance(content_digest, str):
        if blob_ref != f"blob:{content_digest}":
            errors.append("blob-ref:digest-mismatch")
        if verified_digest != content_digest:
            errors.append("integrity:verified-digest-mismatch")
    if integrity.get("algorithm") != "sha-256":
        errors.append("integrity:algorithm-mismatch")
    return errors


def _temporal_runtime_errors(instance: object) -> list[str]:
    if not isinstance(instance, dict):
        return ["document-version:not-an-object"]
    errors: list[str] = []
    retrieval = instance.get("retrieval_context")
    if not isinstance(retrieval, dict):
        return ["retrieval-context:not-an-object"]

    published_at = instance.get("published_at")
    published_reason = instance.get("published_at_unknown_reason")
    if published_at is None:
        if not isinstance(published_reason, str) or not published_reason.strip():
            errors.append("published-at:missing-unknown-reason")
    else:
        if _parse_datetime(published_at) is None:
            errors.append("published-at:malformed")
        if published_reason is not None:
            errors.append("published-at:contradictory-unknown-reason")

    valid_from = instance.get("valid_from")
    valid_reason = instance.get("valid_from_unknown_reason")
    valid_to = instance.get("valid_to")
    parsed_valid_from = _parse_date(valid_from)
    parsed_valid_to = _parse_date(valid_to)
    if valid_from is None:
        if not isinstance(valid_reason, str) or not valid_reason.strip():
            errors.append("valid-from:missing-unknown-reason")
    else:
        if parsed_valid_from is None:
            errors.append("valid-from:malformed")
        if valid_reason is not None:
            errors.append("valid-from:contradictory-unknown-reason")
    if valid_to is not None and parsed_valid_to is None:
        errors.append("valid-to:malformed")
    if (
        parsed_valid_from is not None
        and parsed_valid_to is not None
        and parsed_valid_to < parsed_valid_from
    ):
        errors.append("validity-interval:reversed")

    recorded_from = _parse_datetime(instance.get("recorded_from"))
    recorded_to_value = instance.get("recorded_to")
    recorded_to = _parse_datetime(recorded_to_value)
    if recorded_from is None:
        errors.append("recorded-from:missing-or-malformed")
    if recorded_to_value is not None and recorded_to is None:
        errors.append("recorded-to:malformed")
    if recorded_from is not None and recorded_to is not None and recorded_to < recorded_from:
        errors.append("recorded-interval:reversed")

    fetched_at = _parse_datetime(instance.get("fetched_at"))
    if fetched_at is None:
        errors.append("fetched-at:missing-or-malformed")

    as_of = _parse_datetime(retrieval.get("world_clock_as_of"))
    if as_of is None:
        errors.append("world-clock-as-of:missing-or-malformed")
    parsed_published_at = _parse_datetime(published_at)
    if parsed_published_at is not None and as_of is not None and parsed_published_at > as_of:
        errors.append("published-at:future-result")
    if retrieval.get("mode") == "replay" and published_at is None:
        errors.append("published-at:undated-replay")
    return errors


def _runtime_errors(schema: dict[str, Any], instance: object) -> list[str]:
    _assert_runtime_annotations(schema)
    return _content_integrity_errors(instance) + _temporal_runtime_errors(instance)


def _assert_valid(schema: dict[str, Any], instance: dict[str, Any]) -> None:
    schema_errors = _schema_errors(schema, instance)
    assert not schema_errors, _format_schema_errors(schema_errors)
    runtime_errors = _runtime_errors(schema, instance)
    assert not runtime_errors, f"runtime constraint failures: {runtime_errors!r}"


def _assert_invalid(schema: dict[str, Any], instance: dict[str, Any]) -> None:
    schema_errors = _schema_errors(schema, instance)
    if schema_errors:
        return
    runtime_errors = _runtime_errors(schema, instance)
    assert runtime_errors, "CTR-022 accepted an invalid DocumentVersion"


def _valid_document_version(
    *,
    mode: str = "live",
    published: bool = True,
    valid_from_known: bool = True,
) -> dict[str, Any]:
    return {
        "document_version_id": DOCUMENT_VERSION_ID,
        "document_id": DOCUMENT_ID,
        "source_id": SOURCE_ID,
        "content_digest": CONTENT_DIGEST,
        "blob_ref": BLOB_REF,
        "retrieval_context": {
            "request_id": REQUEST_ID,
            "request_digest": REQUEST_DIGEST,
            "mode": mode,
            "world_clock_as_of": "2026-09-08T12:00:00Z",
            "locator": "https://registry.example.test/document/42",
            "adapter_id": "registry-source",
            "adapter_version": "1.0.0",
            "ingress_port": "Source",
        },
        "published_at": "2026-09-07T09:30:00Z" if published else None,
        "published_at_unknown_reason": None if published else "source_not_dated",
        "fetched_at": "2026-09-08T10:00:00Z",
        "valid_from": "2026-09-01" if valid_from_known else None,
        "valid_to": None,
        "valid_from_unknown_reason": (
            None if valid_from_known else "source_effective_date_not_supplied"
        ),
        "recorded_from": "2026-09-08T10:00:01Z",
        "recorded_to": None,
        "media_type": "text/html",
        "charset": "utf-8",
        "byte_size": 4096,
        "parser_version": "html-parser-v1",
        "integrity": {
            "algorithm": "sha-256",
            "verified_content_digest": CONTENT_DIGEST,
            "verified_at": "2026-09-08T10:00:01Z",
            "verifier_id": "source-port-integrity-v1",
        },
    }


def _property_schema(
    parent: dict[str, Any],
    property_name: str,
) -> dict[str, Any]:
    properties = parent.get("properties")
    assert isinstance(properties, dict), "object schema must declare properties"
    child = properties.get(property_name)
    assert isinstance(child, dict), f"missing property schema: {property_name}"
    return cast(dict[str, Any], child)


def test_ctr_022_integrity_helper_handles_valid_empty_wrong_and_extra_inputs() -> None:
    assert _content_integrity_errors(None) == ["document-version:not-an-object"]
    assert _content_integrity_errors({}) == [
        "content-digest:missing-or-malformed",
        "blob-ref:missing-or-malformed",
        "integrity:not-an-object",
    ]
    wrong_typed = {
        "content_digest": 42,
        "blob_ref": [],
        "integrity": "unverified",
    }
    assert "integrity:not-an-object" in _content_integrity_errors(wrong_typed)

    malformed = _valid_document_version()
    malformed["blob_ref"] = "blob:sha256:" + "f" * 64
    assert _content_integrity_errors(malformed) == ["blob-ref:digest-mismatch"]

    valid_with_extra = _valid_document_version()
    valid_with_extra["unrelated"] = True
    assert _content_integrity_errors(valid_with_extra) == []


def test_ctr_022_temporal_helper_handles_valid_empty_wrong_and_edge_inputs() -> None:
    assert _temporal_runtime_errors(None) == ["document-version:not-an-object"]
    assert _temporal_runtime_errors({}) == ["retrieval-context:not-an-object"]
    assert _temporal_runtime_errors({"retrieval_context": "wrong"}) == [
        "retrieval-context:not-an-object"
    ]

    malformed = _valid_document_version()
    malformed["published_at"] = "not-a-timestamp"
    assert "published-at:malformed" in _temporal_runtime_errors(malformed)

    equal_interval_edges = _valid_document_version()
    equal_interval_edges["valid_to"] = equal_interval_edges["valid_from"]
    equal_interval_edges["recorded_to"] = equal_interval_edges["recorded_from"]
    equal_interval_edges["unrelated"] = True
    assert _temporal_runtime_errors(equal_interval_edges) == []

    unknown_live_document = _valid_document_version(
        published=False,
        valid_from_known=False,
    )
    assert _temporal_runtime_errors(unknown_live_document) == []


@pytest.mark.parametrize(
    "annotation",
    (None, {}, [None], [{"id": "wrong"}], [{"id": "blob-integrity"}] * 2),
)
def test_ctr_022_runtime_annotation_parser_fails_closed(annotation: object) -> None:
    with pytest.raises(AssertionError):
        _runtime_constraint(
            {RUNTIME_CONSTRAINTS_KEY: annotation},
            "blob-integrity",
        )


def test_ctr_022_runtime_annotation_parser_handles_unrelated_extra_entries() -> None:
    expected = {"id": "blob-integrity", "operation": "verify"}
    schema = {
        RUNTIME_CONSTRAINTS_KEY: [
            {"id": "unrelated", "operation": "other"},
            expected,
        ]
    }
    assert _runtime_constraint(schema, "blob-integrity") == expected


def test_ctr_022_registers_a_closed_draft_2020_12_schema() -> None:
    schema = _document_version_schema()
    assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
    assert schema.get("$id") == SCHEMA_ID
    assert schema.get("title") == "DocumentVersion"
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False
    check_schema(schema)


@pytest.mark.parametrize(
    ("published", "valid_from_known"),
    ((True, True), (False, True), (True, False), (False, False)),
)
def test_ctr_022_accepts_known_and_explicitly_unknown_source_times(
    published: bool,
    valid_from_known: bool,
) -> None:
    schema = _document_version_schema()
    _assert_valid(
        schema,
        _valid_document_version(
            published=published,
            valid_from_known=valid_from_known,
        ),
    )


@pytest.mark.parametrize("mode", ("live", "replay", "synthetic"))
def test_ctr_022_accepts_a_dated_document_in_each_source_mode(mode: str) -> None:
    schema = _document_version_schema()
    _assert_valid(schema, _valid_document_version(mode=mode))


def test_ctr_022_accepts_binary_media_and_closed_temporal_intervals() -> None:
    schema = _document_version_schema()
    document = _valid_document_version()
    document["media_type"] = "application/pdf"
    document["charset"] = None
    document["valid_to"] = "2026-09-30"
    document["recorded_to"] = "2026-09-09T00:00:00Z"
    _assert_valid(schema, document)


@pytest.mark.parametrize(
    "field",
    (
        "document_version_id",
        "document_id",
        "source_id",
        "content_digest",
        "blob_ref",
        "retrieval_context",
        "published_at",
        "published_at_unknown_reason",
        "fetched_at",
        "valid_from",
        "valid_to",
        "valid_from_unknown_reason",
        "recorded_from",
        "recorded_to",
        "media_type",
        "charset",
        "byte_size",
        "parser_version",
        "integrity",
    ),
)
def test_ctr_022_requires_identity_content_retrieval_and_four_clocks(
    field: str,
) -> None:
    schema = _document_version_schema()
    document = _valid_document_version()
    _assert_valid(schema, document)
    del document[field]
    _assert_invalid(schema, document)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    (
        ("document_version_id", "not-a-uuid"),
        ("document_id", "not-a-uuid"),
        ("source_id", "not-a-uuid"),
        ("content_digest", "sha256:ABCDEF"),
        ("blob_ref", "file:///tmp/evidence.html"),
        ("fetched_at", "2026-09-08"),
        ("valid_from", "2026-02-30"),
        ("valid_to", "tomorrow"),
        ("recorded_from", "2026-09-08"),
        ("recorded_to", "later"),
        ("media_type", "html"),
        ("charset", ""),
        ("byte_size", 0),
        ("byte_size", -1),
        ("byte_size", 1.5),
        ("parser_version", "   "),
    ),
)
def test_ctr_022_rejects_malformed_or_blank_document_metadata(
    field: str,
    bad_value: object,
) -> None:
    schema = _document_version_schema()
    document = _valid_document_version()
    _assert_valid(schema, document)
    document[field] = bad_value
    _assert_invalid(schema, document)


@pytest.mark.parametrize(
    "field",
    ("algorithm", "verified_content_digest", "verified_at", "verifier_id"),
)
def test_ctr_022_requires_complete_integrity_verification_metadata(field: str) -> None:
    schema = _document_version_schema()
    document = _valid_document_version()
    _assert_valid(schema, document)
    integrity = document["integrity"]
    assert isinstance(integrity, dict)
    del integrity[field]
    _assert_invalid(schema, document)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    (
        ("algorithm", "sha-512"),
        ("verified_content_digest", "sha256:ABCDEF"),
        ("verified_at", "2026-09-08"),
        ("verifier_id", "   "),
    ),
)
def test_ctr_022_rejects_malformed_integrity_verification_metadata(
    field: str,
    bad_value: str,
) -> None:
    schema = _document_version_schema()
    document = _valid_document_version()
    _assert_valid(schema, document)
    integrity = document["integrity"]
    assert isinstance(integrity, dict)
    integrity[field] = bad_value
    _assert_invalid(schema, document)


@pytest.mark.parametrize(
    "field",
    (
        "request_id",
        "request_digest",
        "mode",
        "world_clock_as_of",
        "locator",
        "adapter_id",
        "adapter_version",
        "ingress_port",
    ),
)
def test_ctr_022_requires_closed_retrieval_request_context_and_provenance(
    field: str,
) -> None:
    schema = _document_version_schema()
    document = _valid_document_version()
    _assert_valid(schema, document)
    retrieval = document["retrieval_context"]
    assert isinstance(retrieval, dict)
    del retrieval[field]
    _assert_invalid(schema, document)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    (
        ("request_id", "not-a-uuid"),
        ("request_digest", "md5:deadbeef"),
        ("mode", "best_effort"),
        ("world_clock_as_of", "now"),
        ("locator", ""),
        ("adapter_id", "   "),
        ("adapter_version", ""),
        ("ingress_port", "Research"),
    ),
)
def test_ctr_022_rejects_malformed_or_bypassed_retrieval_provenance(
    field: str,
    bad_value: str,
) -> None:
    schema = _document_version_schema()
    document = _valid_document_version()
    _assert_valid(schema, document)
    retrieval = document["retrieval_context"]
    assert isinstance(retrieval, dict)
    retrieval[field] = bad_value
    _assert_invalid(schema, document)


@pytest.mark.parametrize(
    ("published_at", "reason"),
    (
        (None, None),
        (None, ""),
        (None, "   "),
        ("2026-09-07T09:30:00Z", "source_not_dated"),
        ("not-a-timestamp", None),
    ),
)
def test_ctr_022_rejects_ambiguous_or_malformed_publication_time(
    published_at: str | None,
    reason: str | None,
) -> None:
    schema = _document_version_schema()
    document = _valid_document_version()
    _assert_valid(schema, document)
    document["published_at"] = published_at
    document["published_at_unknown_reason"] = reason
    _assert_invalid(schema, document)


@pytest.mark.parametrize(
    ("valid_from", "reason"),
    (
        (None, None),
        (None, ""),
        ("2026-09-01", "source_effective_date_not_supplied"),
    ),
)
def test_ctr_022_rejects_ambiguous_validity_start(
    valid_from: str | None,
    reason: str | None,
) -> None:
    schema = _document_version_schema()
    document = _valid_document_version()
    _assert_valid(schema, document)
    document["valid_from"] = valid_from
    document["valid_from_unknown_reason"] = reason
    _assert_invalid(schema, document)


@pytest.mark.parametrize(
    "mutation",
    (
        "future-published",
        "undated-replay",
        "reversed-validity",
        "reversed-recording",
        "blob-digest-mismatch",
        "verified-digest-mismatch",
    ),
)
def test_ctr_022_runtime_contract_rejects_cross_field_violations(
    mutation: str,
) -> None:
    schema = _document_version_schema()
    document = _valid_document_version()
    _assert_valid(schema, document)
    retrieval = document["retrieval_context"]
    integrity = document["integrity"]
    assert isinstance(retrieval, dict)
    assert isinstance(integrity, dict)

    if mutation == "future-published":
        document["published_at"] = "2026-09-09T00:00:00Z"
    elif mutation == "undated-replay":
        retrieval["mode"] = "replay"
        document["published_at"] = None
        document["published_at_unknown_reason"] = "source_not_dated"
    elif mutation == "reversed-validity":
        document["valid_to"] = "2026-08-31"
    elif mutation == "reversed-recording":
        document["recorded_to"] = "2026-09-08T09:59:59Z"
    elif mutation == "blob-digest-mismatch":
        document["blob_ref"] = "blob:sha256:" + "f" * 64
    else:
        integrity["verified_content_digest"] = "sha256:" + "f" * 64
    _assert_invalid(schema, document)


def test_ctr_022_declares_runtime_guards_for_uncomputable_invariants() -> None:
    schema = _document_version_schema()
    for constraint_id, expected in _expected_runtime_constraints().items():
        assert _runtime_constraint(schema, constraint_id) == expected


@pytest.mark.parametrize(
    ("container_name", "extra_field"),
    (
        ("root", "mutable_content"),
        ("retrieval_context", "raw_headers"),
        ("integrity", "unchecked"),
    ),
)
def test_ctr_022_closes_root_and_nested_objects(
    container_name: str,
    extra_field: str,
) -> None:
    schema = _document_version_schema()
    document = _valid_document_version()
    _assert_valid(schema, document)
    target = document if container_name == "root" else document[container_name]
    assert isinstance(target, dict)
    target[extra_field] = True
    _assert_invalid(schema, document)


def test_ctr_022_declares_finite_blob_locator_media_and_size_bounds() -> None:
    schema = _document_version_schema()
    blob_ref = _property_schema(schema, "blob_ref")
    media_type = _property_schema(schema, "media_type")
    charset = _property_schema(schema, "charset")
    byte_size = _property_schema(schema, "byte_size")
    retrieval = _property_schema(schema, "retrieval_context")
    locator = _property_schema(retrieval, "locator")

    for string_schema in (blob_ref, media_type, charset, locator):
        maximum_length = string_schema.get("maxLength")
        assert isinstance(maximum_length, int) and maximum_length > 0
    maximum_size = byte_size.get("maximum")
    assert isinstance(maximum_size, int) and maximum_size > 0

    document = _valid_document_version()
    document["byte_size"] = maximum_size + 1
    _assert_invalid(schema, document)
