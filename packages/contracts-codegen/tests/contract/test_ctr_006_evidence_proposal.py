"""Executable contract for the unjudged CTR-006 Producer evidence proposal.

Primary-Spec: CTR-006

The Producer may describe an exact span and its retrieval/extraction provenance, but it
cannot attach an entailment decision. Adjudication creates the separate EvidenceSpan.
"""

from __future__ import annotations

import json
import subprocess
import sys
from copy import deepcopy
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, NoReturn, Protocol, cast
from uuid import UUID, uuid5

import pytest

JsonObject = dict[str, Any]

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_ROOT = REPOSITORY_ROOT / "contracts" / "schema"
PROPOSAL_SCHEMA_PATH = SCHEMA_ROOT / "evidence_proposal.schema.json"
CLAIMSET_SCHEMA_PATH = SCHEMA_ROOT / "claimset.schema.json"
EVIDENCE_SCHEMA_PATH = SCHEMA_ROOT / "evidence.schema.json"
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
GENERATOR_PATH = PACKAGE_ROOT / "src" / "nodetrust_contracts_codegen" / "generate.py"
PYTHON_ARTIFACT = PACKAGE_ROOT / "generated" / "python" / "nodetrust_contracts" / "__init__.py"
TYPESCRIPT_ARTIFACT = PACKAGE_ROOT / "generated" / "typescript" / "index.ts"

PROPOSAL_SCHEMA_ID = "https://nodetrust.local/schema/evidence_proposal.schema.json"
DOCUMENT_RETRIEVAL_CONTEXT_REF = (
    "https://nodetrust.local/schema/document_version.schema.json#/properties/retrieval_context"
)
RUNTIME_CONSTRAINTS_KEY = "x-nodetrust-runtime-constraints"
EVIDENCE_ID_NAMESPACE = UUID("a22d1257-f6ed-59b3-90f9-87ebda1002da")
EVIDENCE_ID_NAMESPACE_NAME = "https://nodetrust.local/identity/evidence-span-proposal/v1"
CANONICAL_UUID_V5_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"

PROPOSAL_FIELDS = frozenset(
    {
        "evidence_id",
        "document_version_id",
        "source_id",
        "start_offset",
        "end_offset",
        "offset_coordinate_system",
        "offset_interval",
        "quoted_text",
        "retrieval_context",
        "fetched_at",
        "published_at",
        "published_at_unknown_reason",
        "extractor_provider",
        "extractor_model",
        "extractor_version",
        "prompt_version",
    }
)
ADJUDICATION_FIELDS = frozenset(
    {
        "entailment",
        "verdict",
        "unsupported_qualifiers",
        "judge_provider",
        "judge_model",
        "judge_prompt_version",
        "judged_at",
        "judged_against",
        "decision_id",
        "decision",
    }
)

DOCUMENT_VERSION_ID = "50000000-0000-4000-8000-000000000001"
SOURCE_ID = "60000000-0000-4000-8000-000000000001"
REQUEST_ID = "70000000-0000-4000-8000-000000000001"
CLAIMSET_ID = "10000000-0000-4000-8000-000000000001"
RUN_ID = "20000000-0000-4000-8000-000000000001"
CLAIM_ID = "30000000-0000-4000-8000-000000000001"
SUBJECT_ID = "80000000-0000-4000-8000-000000000001"
OBJECT_ID = "90000000-0000-4000-8000-000000000001"
DOCUMENT_TEXT = "Lead 😀 Café Société owns 51% of Бета."
QUOTED_TEXT = "😀 Café Société"


class _ValidationFailure(Protocol):
    absolute_path: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> object: ...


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


def _load_json_object(path: Path) -> JsonObject:
    parsed: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise TypeError(f"{path.name} must contain a JSON object")
    return cast(JsonObject, parsed)


def _proposal_schema() -> JsonObject:
    assert PROPOSAL_SCHEMA_PATH.is_file(), (
        "CTR-006 EvidenceSpanProposal schema is missing; adjudication cannot happen "
        "inside the Producer's ClaimSet"
    )
    return _load_json_object(PROPOSAL_SCHEMA_PATH)


def _reject_network_resolution(uri: str) -> NoReturn:
    raise AssertionError(f"CTR-006 attempted non-local schema resolution: {uri}")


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


def _validator(schema: JsonObject) -> _SchemaValidator:
    check_schema(schema)
    return cast(
        _SchemaValidator,
        validator_factory(
            schema,
            registry=_offline_registry(),
            format_checker=format_checker_factory(),
        ),
    )


def _schema_error_messages(schema: JsonObject, instance: object) -> tuple[str, ...]:
    raw_errors = _validator(schema).iter_errors(instance)
    assert hasattr(raw_errors, "__iter__")
    return tuple(sorted(cast(_ValidationFailure, error).message for error in raw_errors))


def _assert_schema_accepts(schema: JsonObject, instance: object) -> None:
    errors = _schema_error_messages(schema, instance)
    assert not errors, "Unexpected schema errors:\n" + "\n".join(errors)


def _assert_schema_rejects(schema: JsonObject, instance: object) -> None:
    assert _schema_error_messages(schema, instance), "Invalid instance was accepted"


def _runtime_constraint(schema: JsonObject, constraint_id: str) -> JsonObject:
    constraints = schema.get(RUNTIME_CONSTRAINTS_KEY)
    assert isinstance(constraints, list), (
        f"CTR-006 must declare {RUNTIME_CONSTRAINTS_KEY} as an array"
    )
    matches = [
        item for item in constraints if isinstance(item, dict) and item.get("id") == constraint_id
    ]
    assert len(matches) == 1, f"CTR-006 requires exactly one runtime constraint {constraint_id!r}"
    return cast(JsonObject, matches[0])


def _expected_runtime_constraints() -> dict[str, JsonObject]:
    return {
        "deterministic-evidence-id": {
            "id": "deterministic-evidence-id",
            "operation": "uuid_v5_over_rfc8785_projection",
            "target": "/evidence_id",
            "namespace_uuid": str(EVIDENCE_ID_NAMESPACE),
            "namespace_name": EVIDENCE_ID_NAMESPACE_NAME,
            "projection": [
                "/document_version_id",
                "/start_offset",
                "/end_offset",
            ],
            "canonicalization": "RFC8785",
            "encoding": "UTF-8",
            "enforced_by": ["producer", "committer"],
        },
        "unicode-half-open-offsets": {
            "id": "unicode-half-open-offsets",
            "operation": "bounded_half_open_range",
            "start": "/start_offset",
            "end": "/end_offset",
            "coordinate_system": "unicode_code_point",
            "interval": "half_open",
            "lower_bound": 0,
            "require_non_empty": True,
            "upper_bound": {
                "operation": "unicode_code_point_length",
                "source": "referenced_document_text",
            },
            "enforced_by": ["producer", "committer"],
        },
        "exact-surface-slice": {
            "id": "exact-surface-slice",
            "operation": "exact_unicode_code_point_slice_match",
            "document_text": "referenced_document_text",
            "start": "/start_offset",
            "end": "/end_offset",
            "quoted_text": "/quoted_text",
            "enforced_by": ["producer", "committer"],
        },
        "document-version-provenance": {
            "id": "document-version-provenance",
            "operation": "values_equal_to_referenced_document_version",
            "reference": "/document_version_id",
            "pairs": [
                {
                    "proposal": "/document_version_id",
                    "document_version": "/document_version_id",
                },
                {"proposal": "/source_id", "document_version": "/source_id"},
                {
                    "proposal": "/retrieval_context",
                    "document_version": "/retrieval_context",
                },
                {"proposal": "/fetched_at", "document_version": "/fetched_at"},
                {
                    "proposal": "/published_at",
                    "document_version": "/published_at",
                },
                {
                    "proposal": "/published_at_unknown_reason",
                    "document_version": "/published_at_unknown_reason",
                },
            ],
            "enforced_by": ["producer", "committer"],
        },
    }


def _rfc8785_identity_projection(
    document_version_id: str,
    start_offset: int,
    end_offset: int,
) -> str:
    """Canonical JSON for this ASCII-keyed, integer/string-only RFC 8785 projection."""
    projection = {
        "document_version_id": document_version_id,
        "end_offset": end_offset,
        "start_offset": start_offset,
    }
    return json.dumps(
        projection,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _expected_evidence_id(
    document_version_id: str,
    start_offset: int,
    end_offset: int,
) -> str:
    name = _rfc8785_identity_projection(
        document_version_id,
        start_offset,
        end_offset,
    )
    return str(uuid5(EVIDENCE_ID_NAMESPACE, name))


def _retrieval_context() -> JsonObject:
    return {
        "request_id": REQUEST_ID,
        "request_digest": "sha256:" + "a" * 64,
        "mode": "synthetic",
        "world_clock_as_of": "2026-09-08T00:00:00Z",
        "locator": "synthetic://m1/company/50000000",
        "adapter_id": "synthetic",
        "adapter_version": "0.0.0-unimplemented",
        "ingress_port": "Source",
    }


def _authoritative_document_version(*, published: bool = True) -> JsonObject:
    return {
        "document_version_id": DOCUMENT_VERSION_ID,
        "source_id": SOURCE_ID,
        "retrieval_context": _retrieval_context(),
        "fetched_at": "2026-09-08T00:00:01Z",
        "published_at": "2026-09-07T10:30:00Z" if published else None,
        "published_at_unknown_reason": (
            None if published else "source_does_not_expose_publication_time"
        ),
    }


def _proposal(*, published: bool = True) -> JsonObject:
    start_offset = DOCUMENT_TEXT.index(QUOTED_TEXT)
    end_offset = start_offset + len(QUOTED_TEXT)
    document = _authoritative_document_version(published=published)
    return {
        "evidence_id": _expected_evidence_id(
            DOCUMENT_VERSION_ID,
            start_offset,
            end_offset,
        ),
        "document_version_id": DOCUMENT_VERSION_ID,
        "source_id": SOURCE_ID,
        "start_offset": start_offset,
        "end_offset": end_offset,
        "offset_coordinate_system": "unicode_code_point",
        "offset_interval": "half_open",
        "quoted_text": QUOTED_TEXT,
        "retrieval_context": deepcopy(document["retrieval_context"]),
        "fetched_at": document["fetched_at"],
        "published_at": document["published_at"],
        "published_at_unknown_reason": document["published_at_unknown_reason"],
        "extractor_provider": "mistral",
        "extractor_model": "m1-extractor-unimplemented",
        "extractor_version": "0.0.0-unimplemented",
        "prompt_version": None,
    }


_MISSING = object()


def _pointer(value: object, pointer: str) -> object:
    current = value
    for token in pointer.removeprefix("/").split("/"):
        if not isinstance(current, dict) or token not in current:
            return _MISSING
        current = current[token]
    return current


def _proposal_runtime_errors(
    proposal: object,
    document_text: object,
    document_version: object,
) -> tuple[str, ...]:
    """Total executable oracle for rules Draft 2020-12 cannot express."""
    if not isinstance(proposal, dict):
        return ("proposal:not-an-object",)

    errors: list[str] = []
    start = proposal.get("start_offset")
    end = proposal.get("end_offset")
    offsets_are_integers = (
        isinstance(start, int)
        and not isinstance(start, bool)
        and isinstance(end, int)
        and not isinstance(end, bool)
    )
    valid_range = False
    if not offsets_are_integers:
        errors.append("offsets:not-integers")
    elif not isinstance(document_text, str):
        errors.append("document-text:not-a-string")
    else:
        assert isinstance(start, int) and isinstance(end, int)
        valid_range = 0 <= start < end <= len(document_text)
        if not valid_range:
            errors.append("offsets:not-nonempty-half-open-range")

    quoted_text = proposal.get("quoted_text")
    if not isinstance(quoted_text, str):
        errors.append("quoted-text:not-a-string")
    elif valid_range and isinstance(document_text, str):
        assert isinstance(start, int) and isinstance(end, int)
        if quoted_text != document_text[start:end]:
            errors.append("quoted-text:slice-mismatch")

    document_version_id = proposal.get("document_version_id")
    evidence_id = proposal.get("evidence_id")
    canonical_uuid_v5 = False
    if not isinstance(evidence_id, str):
        errors.append("evidence-id:not-a-string")
    else:
        try:
            parsed_id = UUID(evidence_id)
        except ValueError:
            errors.append("evidence-id:not-canonical-uuid-v5")
        else:
            canonical_uuid_v5 = parsed_id.version == 5 and str(parsed_id) == evidence_id
            if not canonical_uuid_v5:
                errors.append("evidence-id:not-canonical-uuid-v5")

    if (
        isinstance(evidence_id, str)
        and canonical_uuid_v5
        and isinstance(document_version_id, str)
        and offsets_are_integers
    ):
        assert isinstance(start, int) and isinstance(end, int)
        expected_id = _expected_evidence_id(document_version_id, start, end)
        if evidence_id != expected_id:
            errors.append("evidence-id:not-deterministic")

    provenance_pairs = cast(
        list[JsonObject],
        _expected_runtime_constraints()["document-version-provenance"]["pairs"],
    )
    if not isinstance(document_version, dict):
        errors.append("document-version:not-an-object")
    else:
        for pair in provenance_pairs:
            proposal_pointer = pair["proposal"]
            document_pointer = pair["document_version"]
            assert isinstance(proposal_pointer, str)
            assert isinstance(document_pointer, str)
            proposed_value = _pointer(proposal, proposal_pointer)
            authoritative_value = _pointer(document_version, document_pointer)
            label = proposal_pointer.removeprefix("/").replace("/", ".")
            if proposed_value is _MISSING or authoritative_value is _MISSING:
                errors.append(f"provenance:{label}:missing")
            elif proposed_value != authoritative_value:
                errors.append(f"provenance:{label}:mismatch")

    return tuple(sorted(set(errors)))


def _valid_claimset(proposal: JsonObject) -> JsonObject:
    evidence_id = proposal["evidence_id"]
    assert isinstance(evidence_id, str)
    return {
        "envelope": {
            "protected": {
                "artifact_type": "nodetrust.claimset",
                "schema_version": 1,
                "semantic_projection_version": 1,
                "canonicalization": "RFC8785",
                "digest_algorithm": "sha-256",
                "payload_digest": "sha256:" + "b" * 64,
                "payload_size": 4096,
                "semantic_digest": "c" * 64,
                "signature_algorithm": "Ed25519",
                "key_id": "producer-signing-key-unimplemented",
                "claimset_id": CLAIMSET_ID,
                "run_id": RUN_ID,
                "recorded_from": "2026-09-08T00:00:02Z",
            },
            "signature": "A" * 86,
        },
        "payload": {
            "claimset_id": CLAIMSET_ID,
            "run_id": RUN_ID,
            "producer_id": "producer-local-v1",
            "producer_config_hash": "d" * 64,
            "as_of": "2026-09-08",
            "claims": [
                {
                    "claim_id": CLAIM_ID,
                    "subject_ref": {"kind": "resolved", "entity_id": SUBJECT_ID},
                    "predicate": "owns",
                    "object_ref": {"kind": "resolved", "entity_id": OBJECT_ID},
                    "valid_from": None,
                    "date_unknown_reason": "source_ambiguous",
                    "fact_or_inference": "fact",
                    "evidence_ids": [evidence_id],
                    "extractor_provider": "mistral",
                    "extractor_version": "0.0.0-unimplemented",
                    "extractor_model": "m1-extractor-unimplemented",
                    "prompt_version": None,
                    "run_id": RUN_ID,
                    "semantic_digest": "e" * 64,
                }
            ],
            "evidence": [proposal],
            "document_versions": [
                {"document_version_id": DOCUMENT_VERSION_ID},
            ],
        },
    }


def _claimset_evidence_items(schema: JsonObject) -> JsonObject:
    definitions = schema.get("$defs")
    assert isinstance(definitions, dict)
    payload = definitions.get("payload")
    assert isinstance(payload, dict)
    properties = payload.get("properties")
    assert isinstance(properties, dict)
    evidence = properties.get("evidence")
    assert isinstance(evidence, dict)
    items = evidence.get("items")
    assert isinstance(items, dict)
    return cast(JsonObject, items)


def test_ctr_006_proposal_is_a_closed_draft_2020_12_contract() -> None:
    schema = _proposal_schema()
    check_schema(schema)

    assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
    assert schema.get("$id") == PROPOSAL_SCHEMA_ID
    assert schema.get("title") == "EvidenceSpanProposal"
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False

    required = schema.get("required")
    properties = schema.get("properties")
    assert isinstance(required, list)
    assert isinstance(properties, dict)
    assert set(required) == PROPOSAL_FIELDS
    assert set(properties) == PROPOSAL_FIELDS
    assert not ADJUDICATION_FIELDS.intersection(properties)


def test_ctr_006_proposal_reuses_source_retrieval_context_and_fixed_coordinates() -> None:
    schema = _proposal_schema()
    properties = schema.get("properties")
    assert isinstance(properties, dict)

    retrieval_context = properties.get("retrieval_context")
    assert retrieval_context == {"$ref": DOCUMENT_RETRIEVAL_CONTEXT_REF}
    assert properties.get("offset_coordinate_system") == {"const": "unicode_code_point"}
    assert properties.get("offset_interval") == {"const": "half_open"}

    evidence_id = properties.get("evidence_id")
    assert isinstance(evidence_id, dict)
    assert evidence_id.get("format") == "uuid"
    assert evidence_id.get("pattern") == CANONICAL_UUID_V5_PATTERN
    assert evidence_id.get("readOnly") is True


def test_ctr_006_proposal_declares_exact_runtime_rules() -> None:
    schema = _proposal_schema()
    expected = _expected_runtime_constraints()
    for constraint_id, expected_constraint in expected.items():
        assert _runtime_constraint(schema, constraint_id) == expected_constraint


def test_ctr_006_accepts_known_and_explicitly_unknown_publication_time() -> None:
    schema = _proposal_schema()
    _assert_schema_accepts(schema, _proposal(published=True))
    _assert_schema_accepts(schema, _proposal(published=False))


@pytest.mark.parametrize(
    ("published_at", "unknown_reason", "delete_field"),
    [
        (None, None, None),
        (None, "", None),
        (None, "   ", None),
        ("2026-09-07T10:30:00Z", "not_disclosed", None),
        (None, "not_disclosed", "published_at"),
        (None, "not_disclosed", "published_at_unknown_reason"),
    ],
)
def test_ctr_006_publication_time_and_unknown_reason_are_exactly_one_of(
    published_at: object,
    unknown_reason: object,
    delete_field: str | None,
) -> None:
    schema = _proposal_schema()
    invalid = _proposal(published=False)
    invalid["published_at"] = published_at
    invalid["published_at_unknown_reason"] = unknown_reason
    if delete_field is not None:
        del invalid[delete_field]
    _assert_schema_rejects(schema, invalid)


@pytest.mark.parametrize("field_name", sorted(ADJUDICATION_FIELDS))
def test_ctr_006_proposal_rejects_every_adjudication_field(field_name: str) -> None:
    schema = _proposal_schema()
    invalid = _proposal()
    invalid[field_name] = "producer-must-not-decide"
    _assert_schema_rejects(schema, invalid)


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("extractor_provider", ""),
        ("extractor_provider", "   "),
        ("extractor_model", ""),
        ("extractor_model", "   "),
        ("extractor_version", ""),
        ("extractor_version", "   "),
        ("prompt_version", ""),
        ("prompt_version", "   "),
    ],
)
def test_ctr_006_rejects_blank_extraction_provenance(
    field_name: str,
    invalid_value: str,
) -> None:
    schema = _proposal_schema()
    invalid = _proposal()
    invalid[field_name] = invalid_value
    _assert_schema_rejects(schema, invalid)


def test_ctr_006_prompt_version_is_explicitly_nullable() -> None:
    schema = _proposal_schema()
    proposal = _proposal()
    proposal["prompt_version"] = None
    _assert_schema_accepts(schema, proposal)

    proposal["prompt_version"] = "extract-evidence-v1"
    _assert_schema_accepts(schema, proposal)


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("evidence_id", "40000000-0000-4000-8000-000000000001"),
        ("document_version_id", "not-a-uuid"),
        ("source_id", "not-a-uuid"),
        ("start_offset", -1),
        ("start_offset", True),
        ("start_offset", 1.5),
        ("end_offset", -1),
        ("end_offset", False),
        ("end_offset", 1.5),
        ("quoted_text", ""),
        ("quoted_text", "   "),
        ("fetched_at", "yesterday"),
        ("published_at", "last Tuesday"),
        ("extractor_provider", 17),
        ("extractor_model", None),
        ("extractor_version", ["mutable"]),
        ("prompt_version", 1),
    ],
)
def test_ctr_006_rejects_malformed_span_and_provenance_fields(
    field_name: str,
    invalid_value: object,
) -> None:
    schema = _proposal_schema()
    invalid = _proposal()
    invalid[field_name] = invalid_value
    _assert_schema_rejects(schema, invalid)


def test_ctr_006_retrieval_provenance_remains_closed_source_port_provenance() -> None:
    schema = _proposal_schema()
    invalid = _proposal()
    retrieval_context = invalid["retrieval_context"]
    assert isinstance(retrieval_context, dict)
    retrieval_context["direct_model_url"] = "https://example.invalid/bypass"
    _assert_schema_rejects(schema, invalid)


def test_ctr_006_unicode_offsets_slice_and_identity_are_deterministic() -> None:
    proposal = _proposal()
    document = _authoritative_document_version()

    assert len(QUOTED_TEXT.encode("utf-8")) != len(QUOTED_TEXT)
    assert _proposal_runtime_errors(proposal, DOCUMENT_TEXT, document) == ()
    assert (
        proposal["quoted_text"]
        == DOCUMENT_TEXT[cast(int, proposal["start_offset"]) : cast(int, proposal["end_offset"])]
    )
    assert proposal["evidence_id"] == _expected_evidence_id(
        DOCUMENT_VERSION_ID,
        cast(int, proposal["start_offset"]),
        cast(int, proposal["end_offset"]),
    )


@pytest.mark.parametrize(
    ("mutation", "expected_error"),
    [
        ({"start_offset": -1}, "offsets:not-nonempty-half-open-range"),
        ({"end_offset": 0}, "offsets:not-nonempty-half-open-range"),
        ({"end_offset": len(DOCUMENT_TEXT) + 1}, "offsets:not-nonempty-half-open-range"),
        ({"quoted_text": "different"}, "quoted-text:slice-mismatch"),
        (
            {"evidence_id": "40000000-0000-4000-8000-000000000001"},
            "evidence-id:not-canonical-uuid-v5",
        ),
        ({"source_id": "ffffffff-ffff-4fff-8fff-ffffffffffff"}, "provenance:source_id:mismatch"),
        (
            {"fetched_at": "2026-09-08T00:00:03Z"},
            "provenance:fetched_at:mismatch",
        ),
    ],
)
def test_ctr_006_runtime_oracle_rejects_broken_span_or_linkage(
    mutation: JsonObject,
    expected_error: str,
) -> None:
    invalid = _proposal()
    invalid.update(mutation)
    assert expected_error in _proposal_runtime_errors(
        invalid,
        DOCUMENT_TEXT,
        _authoritative_document_version(),
    )


def test_ctr_006_runtime_oracle_is_total_for_hostile_shapes() -> None:
    assert _proposal_runtime_errors(None, DOCUMENT_TEXT, {}) == ("proposal:not-an-object",)
    errors = _proposal_runtime_errors({}, None, None)
    assert "offsets:not-integers" in errors
    assert "quoted-text:not-a-string" in errors
    assert "evidence-id:not-a-string" in errors
    assert "document-version:not-an-object" in errors

    malformed = _proposal()
    malformed["start_offset"] = True
    malformed["retrieval_context"] = ["not", "an", "object"]
    errors = _proposal_runtime_errors(
        malformed,
        DOCUMENT_TEXT,
        _authoritative_document_version(),
    )
    assert "offsets:not-integers" in errors
    assert "provenance:retrieval_context:mismatch" in errors


def test_ctr_006_claimset_carries_proposals_and_preserves_reference_identity() -> None:
    claimset_schema = _load_json_object(CLAIMSET_SCHEMA_PATH)
    items = _claimset_evidence_items(claimset_schema)
    assert items == {"$ref": PROPOSAL_SCHEMA_ID}

    constraints = claimset_schema.get(RUNTIME_CONSTRAINTS_KEY)
    assert isinstance(constraints, list)
    reference_closure = [
        constraint
        for constraint in constraints
        if isinstance(constraint, dict) and constraint.get("id") == "reference-closure"
    ]
    assert len(reference_closure) == 1
    collections = reference_closure[0].get("collections")
    assert isinstance(collections, dict)
    evidence_collection = collections.get("evidence")
    assert evidence_collection == {
        "pointer": "/payload/evidence",
        "identity": "evidence_id",
    }

    _assert_schema_accepts(claimset_schema, _valid_claimset(_proposal()))


def test_ctr_006_judged_evidence_remains_a_distinct_entailment_contract() -> None:
    judged_schema = _load_json_object(EVIDENCE_SCHEMA_PATH)
    required = judged_schema.get("required")
    properties = judged_schema.get("properties")
    assert judged_schema.get("title") == "EvidenceSpan"
    assert isinstance(required, list)
    assert isinstance(properties, dict)
    assert "entailment" in required
    assert "entailment" in properties

    _assert_schema_rejects(judged_schema, _proposal())


def test_ctr_006_generated_bindings_expose_proposal_not_judgement_in_claimset() -> None:
    python_source = PYTHON_ARTIFACT.read_text(encoding="utf-8")
    typescript_source = TYPESCRIPT_ARTIFACT.read_text(encoding="utf-8")

    assert "class EvidenceSpanProposal(BaseModel):" in python_source
    assert "evidence: list[EvidenceSpanProposal]" in python_source
    assert "export interface EvidenceSpanProposal {" in typescript_source
    assert "readonly evidence: ReadonlyArray<EvidenceSpanProposal>;" in typescript_source


def test_ctr_006_generated_bindings_are_current_with_contracts() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(GENERATOR_PATH),
            "--schema-dir",
            str(SCHEMA_ROOT),
            "--python-out",
            str(PYTHON_ARTIFACT),
            "--typescript-out",
            str(TYPESCRIPT_ARTIFACT),
            "--check",
        ],
        cwd=REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, (
        "CTR-006 generated bindings drifted from the schema source. Regenerate both "
        f"artifacts.\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
