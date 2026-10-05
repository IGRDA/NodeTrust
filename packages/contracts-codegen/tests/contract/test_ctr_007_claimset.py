"""Executable contract tests for the CTR-007 signed ClaimSet boundary."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterable
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, NoReturn, Protocol, cast

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_ROOT = REPOSITORY_ROOT / "contracts" / "schema"
CLAIMSET_SCHEMA_PATH = SCHEMA_ROOT / "claimset.schema.json"
EVIDENCE_PROPOSAL_SCHEMA_ID = "https://nodetrust.local/schema/evidence_proposal.schema.json"

CLAIMSET_ID = "10000000-0000-4000-8000-000000000001"
RUN_ID = "20000000-0000-4000-8000-000000000001"
CLAIM_IDS = (
    "30000000-0000-4000-8000-000000000001",
    "30000000-0000-4000-8000-000000000002",
)
EVIDENCE_IDS = (
    "0c450532-22a5-5ba9-85b4-8da333ed1950",
    "4163f0ba-3c09-5586-b9ab-a15e02c4db9c",
)
DOCUMENT_VERSION_IDS = (
    "50000000-0000-4000-8000-000000000001",
    "50000000-0000-4000-8000-000000000002",
)
SOURCE_IDS = (
    "51000000-0000-4000-8000-000000000001",
    "51000000-0000-4000-8000-000000000002",
)
REQUEST_IDS = (
    "52000000-0000-4000-8000-000000000001",
    "52000000-0000-4000-8000-000000000002",
)
SUBJECT_ID = "60000000-0000-4000-8000-000000000001"
OBJECT_ID = "70000000-0000-4000-8000-000000000001"
PRODUCER_CONFIG_HASH = "a" * 64
SEMANTIC_DIGEST = "b" * 64
PAYLOAD_DIGEST = "sha256:" + "c" * 64
SIGNATURE_BYTES = bytes(range(64))
ENCODED_SIGNATURE = base64.urlsafe_b64encode(SIGNATURE_BYTES).rstrip(b"=").decode()

SIGNED_PROJECTION_KEY = "x-nodetrust-signed-projection"
RUNTIME_CONSTRAINTS_KEY = "x-nodetrust-runtime-constraints"
SIGNED_PROJECTION_FIELDS = (
    "artifact_type",
    "schema_version",
    "semantic_projection_version",
    "canonicalization",
    "digest_algorithm",
    "payload_digest",
    "payload_size",
    "semantic_digest",
    "signature_algorithm",
    "key_id",
    "claimset_id",
    "run_id",
    "recorded_from",
)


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


def _claimset_schema() -> dict[str, Any]:
    assert CLAIMSET_SCHEMA_PATH.is_file(), "CTR-007 ClaimSet schema is missing"
    return _load_json_object(CLAIMSET_SCHEMA_PATH)


def _reject_network_resolution(uri: str) -> NoReturn:
    raise AssertionError(f"CTR-007 attempted non-local schema resolution: {uri}")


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
        f"CTR-007 must declare {RUNTIME_CONSTRAINTS_KEY} as an array"
    )
    matches = [
        constraint
        for constraint in constraints
        if isinstance(constraint, dict) and constraint.get("id") == constraint_id
    ]
    assert len(matches) == 1, f"CTR-007 requires exactly one runtime constraint {constraint_id!r}"
    return cast(dict[str, Any], matches[0])


def _signed_projection(schema: dict[str, Any]) -> dict[str, Any]:
    projection = schema.get(SIGNED_PROJECTION_KEY)
    assert isinstance(projection, dict), (
        f"CTR-007 must declare {SIGNED_PROJECTION_KEY} as an object"
    )
    return cast(dict[str, Any], projection)


def _expected_runtime_constraints() -> dict[str, dict[str, Any]]:
    return {
        "payload-integrity": {
            "id": "payload-integrity",
            "operation": "digest_and_size_match",
            "source": "/payload",
            "digest": "/envelope/protected/payload_digest",
            "size": "/envelope/protected/payload_size",
            "algorithm": "/envelope/protected/digest_algorithm",
            "canonicalization": "/envelope/protected/canonicalization",
        },
        "semantic-integrity": {
            "id": "semantic-integrity",
            "operation": "semantic_digest_matches",
            "source": "/payload",
            "digest": "/envelope/protected/semantic_digest",
            "algorithm": "/envelope/protected/digest_algorithm",
            "canonicalization": "/envelope/protected/canonicalization",
            "projection_version": ("/envelope/protected/semantic_projection_version"),
        },
        "reference-closure": {
            "id": "reference-closure",
            "operation": "exact_ordered_reference_closure",
            "collections": {
                "claims": {
                    "pointer": "/payload/claims",
                    "identity": "claim_id",
                },
                "evidence": {
                    "pointer": "/payload/evidence",
                    "identity": "evidence_id",
                },
                "document_versions": {
                    "pointer": "/payload/document_versions",
                    "identity": "document_version_id",
                },
            },
            "edges": [
                {
                    "from": "/payload/claims/*/evidence_ids",
                    "to": "/payload/evidence",
                    "target_identity": "evidence_id",
                },
                {
                    "from": "/payload/evidence/*/document_version_id",
                    "to": "/payload/document_versions",
                    "target_identity": "document_version_id",
                },
            ],
        },
        "identity-bindings": {
            "id": "identity-bindings",
            "operation": "values_equal",
            "pairs": [
                ["/envelope/protected/claimset_id", "/payload/claimset_id"],
                ["/envelope/protected/run_id", "/payload/run_id"],
                ["/payload/run_id", "/payload/claims/*/run_id"],
            ],
        },
    }


def _assert_runtime_annotations(schema: dict[str, Any]) -> None:
    expected_projection = {
        "source": "/envelope/protected",
        "fields": list(SIGNED_PROJECTION_FIELDS),
        "excluded": ["/envelope/signature"],
        "canonicalization": "RFC8785",
        "encoding": "UTF-8",
    }
    assert _signed_projection(schema) == expected_projection

    for constraint_id, expected in _expected_runtime_constraints().items():
        assert _runtime_constraint(schema, constraint_id) == expected


def _object_list(
    payload: dict[str, Any],
    field: str,
    errors: list[str],
) -> list[dict[str, Any]]:
    value = payload.get(field)
    if not isinstance(value, list):
        errors.append(f"{field}:not-an-array")
        return []
    objects: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            errors.append(f"{field}[{index}]:not-an-object")
        else:
            objects.append(cast(dict[str, Any], item))
    return objects


def _identities(
    objects: list[dict[str, Any]],
    identity_field: str,
    collection_name: str,
    errors: list[str],
) -> list[str]:
    identities: list[str] = []
    for index, item in enumerate(objects):
        identity = item.get(identity_field)
        if not isinstance(identity, str):
            errors.append(f"{collection_name}[{index}]:missing-{identity_field}")
        else:
            identities.append(identity)
    if len(identities) != len(set(identities)):
        errors.append(f"{collection_name}:duplicate-identity")
    if identities != sorted(identities):
        errors.append(f"{collection_name}:not-ordered")
    return identities


def _string_references(
    objects: list[dict[str, Any]],
    reference_field: str,
    collection_name: str,
    errors: list[str],
) -> list[str]:
    references: list[str] = []
    for index, item in enumerate(objects):
        value = item.get(reference_field)
        if isinstance(value, str):
            references.append(value)
        elif isinstance(value, list) and all(isinstance(entry, str) for entry in value):
            references.extend(cast(list[str], value))
        else:
            errors.append(f"{collection_name}[{index}]:malformed-{reference_field}")
    return references


def _reference_closure_errors(instance: object) -> list[str]:
    if not isinstance(instance, dict):
        return ["claimset:not-an-object"]
    payload_value = instance.get("payload")
    if not isinstance(payload_value, dict):
        return ["payload:not-an-object"]
    payload = cast(dict[str, Any], payload_value)
    errors: list[str] = []

    claims = _object_list(payload, "claims", errors)
    evidence = _object_list(payload, "evidence", errors)
    documents = _object_list(payload, "document_versions", errors)

    claim_ids = _identities(claims, "claim_id", "claims", errors)
    evidence_ids = _identities(evidence, "evidence_id", "evidence", errors)
    document_ids = _identities(
        documents,
        "document_version_id",
        "document_versions",
        errors,
    )

    claim_evidence_refs = _string_references(
        claims,
        "evidence_ids",
        "claims",
        errors,
    )
    evidence_document_refs = _string_references(
        evidence,
        "document_version_id",
        "evidence",
        errors,
    )

    if set(claim_evidence_refs) != set(evidence_ids):
        errors.append("claims:evidence-closure")
    if set(evidence_document_refs) != set(document_ids):
        errors.append("evidence:document-version-closure")

    run_id = payload.get("run_id")
    if not isinstance(run_id, str):
        errors.append("payload:missing-run-id")
    elif any(claim.get("run_id") != run_id for claim in claims):
        errors.append("claims:run-id-mismatch")

    if len(claim_ids) != len(claims):
        errors.append("claims:identity-closure")
    return errors


def _identity_binding_errors(instance: object) -> list[str]:
    if not isinstance(instance, dict):
        return ["claimset:not-an-object"]
    envelope = instance.get("envelope")
    payload = instance.get("payload")
    if not isinstance(envelope, dict) or not isinstance(payload, dict):
        return ["identity-bindings:missing-container"]
    protected = envelope.get("protected")
    if not isinstance(protected, dict):
        return ["identity-bindings:missing-protected"]

    errors: list[str] = []
    for field in ("claimset_id", "run_id"):
        if protected.get(field) != payload.get(field):
            errors.append(f"identity-bindings:{field}-mismatch")
    return errors


def _runtime_errors(schema: dict[str, Any], instance: object) -> list[str]:
    _assert_runtime_annotations(schema)
    return _reference_closure_errors(instance) + _identity_binding_errors(instance)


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
    assert runtime_errors, "CTR-007 accepted an invalid or contradictory ClaimSet"


def _valid_claim(index: int) -> dict[str, Any]:
    return {
        "claim_id": CLAIM_IDS[index],
        "subject_ref": {"kind": "resolved", "entity_id": SUBJECT_ID},
        "predicate": "owns",
        "object_ref": {"kind": "resolved", "entity_id": OBJECT_ID},
        "valid_from": "2026-09-08",
        "date_unknown_reason": None,
        "fact_or_inference": "fact",
        "evidence_ids": [EVIDENCE_IDS[index]],
        "extractor_provider": "openai",
        "extractor_version": "extractor-v1",
        "extractor_model": "gpt-5-mini",
        "prompt_version": "claim-v1",
        "run_id": RUN_ID,
        "semantic_digest": f"{index + 1:x}" * 64,
    }


def _valid_evidence_proposal(index: int) -> dict[str, Any]:
    return {
        "evidence_id": EVIDENCE_IDS[index],
        "document_version_id": DOCUMENT_VERSION_IDS[index],
        "source_id": SOURCE_IDS[index],
        "start_offset": 0,
        "end_offset": 4,
        "offset_coordinate_system": "unicode_code_point",
        "offset_interval": "half_open",
        "quoted_text": "ACME",
        "retrieval_context": {
            "request_id": REQUEST_IDS[index],
            "request_digest": "sha256:" + f"{index + 1:x}" * 64,
            "mode": "synthetic",
            "world_clock_as_of": "2026-09-08T00:00:00Z",
            "locator": f"synthetic://m1/document/{index + 1}",
            "adapter_id": "synthetic",
            "adapter_version": "0.0.0-unimplemented",
            "ingress_port": "Source",
        },
        "fetched_at": f"2026-09-08T00:00:0{index + 1}Z",
        "published_at": "2026-09-07T10:30:00Z" if index == 0 else None,
        "published_at_unknown_reason": (
            None if index == 0 else "source_does_not_expose_publication_time"
        ),
        "extractor_provider": "openai",
        "extractor_model": "gpt-5-mini",
        "extractor_version": "extractor-v1",
        "prompt_version": "claim-v1" if index == 0 else None,
    }


def _judged_evidence(index: int) -> dict[str, Any]:
    return {
        "evidence_id": EVIDENCE_IDS[index],
        "document_version_id": DOCUMENT_VERSION_IDS[index],
        "start_offset": 0,
        "end_offset": 4,
        "quoted_text": "ACME",
        "entailment": {
            "verdict": "entailed",
            "judge_provider": "google",
            "judge_model": "gemini-2.5-flash",
            "judge_prompt_version": "entailment-v1",
            "judged_at": "2026-09-08T00:00:00Z",
            "judged_against": "original",
        },
        "independence_group": f"official-register:{index + 1}",
    }


def _valid_claimset() -> dict[str, Any]:
    return {
        "envelope": {
            "protected": {
                "artifact_type": "nodetrust.claimset",
                "schema_version": 1,
                "semantic_projection_version": 1,
                "canonicalization": "RFC8785",
                "digest_algorithm": "sha-256",
                "payload_digest": PAYLOAD_DIGEST,
                "payload_size": 4096,
                "semantic_digest": SEMANTIC_DIGEST,
                "signature_algorithm": "Ed25519",
                "key_id": "producer-signing-key-2026-09",
                "claimset_id": CLAIMSET_ID,
                "run_id": RUN_ID,
                "recorded_from": "2026-09-08T00:00:00Z",
            },
            "signature": ENCODED_SIGNATURE,
        },
        "payload": {
            "claimset_id": CLAIMSET_ID,
            "run_id": RUN_ID,
            "producer_id": "producer-local-v1",
            "producer_config_hash": PRODUCER_CONFIG_HASH,
            "as_of": "2026-09-08",
            "claims": [_valid_claim(0), _valid_claim(1)],
            "evidence": [
                _valid_evidence_proposal(0),
                _valid_evidence_proposal(1),
            ],
            "document_versions": [
                {"document_version_id": DOCUMENT_VERSION_IDS[0]},
                {"document_version_id": DOCUMENT_VERSION_IDS[1]},
            ],
        },
    }


def _local_ref_target(
    root_schema: dict[str, Any],
    node: dict[str, Any],
) -> dict[str, Any]:
    current = node
    seen: set[str] = set()
    while isinstance(current.get("$ref"), str):
        reference = cast(str, current["$ref"])
        assert reference.startswith("#/"), f"expected a local schema reference, got {reference!r}"
        assert reference not in seen, f"cyclic local schema reference: {reference}"
        seen.add(reference)
        target: object = root_schema
        for raw_token in reference[2:].split("/"):
            token = raw_token.replace("~1", "/").replace("~0", "~")
            assert isinstance(target, dict) and token in target, (
                f"unresolved local schema reference: {reference}"
            )
            target = target[token]
        assert isinstance(target, dict), f"schema reference is not an object: {reference}"
        current = cast(dict[str, Any], target)
    return current


def _property_schema(
    root_schema: dict[str, Any],
    parent: dict[str, Any],
    property_name: str,
) -> dict[str, Any]:
    resolved_parent = _local_ref_target(root_schema, parent)
    properties = resolved_parent.get("properties")
    assert isinstance(properties, dict), "object schema must declare properties"
    child = properties.get(property_name)
    assert isinstance(child, dict), f"missing property schema: {property_name}"
    return _local_ref_target(root_schema, cast(dict[str, Any], child))


def test_ctr_007_helper_rejects_malformed_reference_graphs_without_crashing() -> None:
    assert _reference_closure_errors(None) == ["claimset:not-an-object"]
    assert _reference_closure_errors({}) == ["payload:not-an-object"]
    assert _reference_closure_errors({"payload": "wrong-type"}) == ["payload:not-an-object"]
    malformed: dict[str, Any] = {
        "payload": {
            "run_id": RUN_ID,
            "claims": [None],
            "evidence": "wrong-type",
            "document_versions": [{}],
        }
    }
    errors = _reference_closure_errors(malformed)
    assert "claims[0]:not-an-object" in errors
    assert "evidence:not-an-array" in errors
    assert "document_versions[0]:missing-document_version_id" in errors

    valid_with_irrelevant_extra = _valid_claimset()
    valid_with_irrelevant_extra["schema-only-extra"] = True
    assert _reference_closure_errors(valid_with_irrelevant_extra) == []


@pytest.mark.parametrize(
    "annotation",
    (None, {}, [None], [{"id": "wrong"}], [{"id": "payload-integrity"}] * 2),
)
def test_ctr_007_runtime_annotation_parser_fails_closed(annotation: object) -> None:
    synthetic_schema = {RUNTIME_CONSTRAINTS_KEY: annotation}
    with pytest.raises(AssertionError):
        _runtime_constraint(synthetic_schema, "payload-integrity")


def test_ctr_007_runtime_annotation_parser_ignores_unrelated_constraints() -> None:
    expected = {"id": "payload-integrity", "operation": "digest_and_size_match"}
    synthetic_schema = {
        RUNTIME_CONSTRAINTS_KEY: [
            {"id": "unrelated", "operation": "other"},
            expected,
        ]
    }
    assert _runtime_constraint(synthetic_schema, "payload-integrity") == expected


@pytest.mark.parametrize("annotation", (None, [], "RFC8785"))
def test_ctr_007_signed_projection_parser_fails_closed(annotation: object) -> None:
    with pytest.raises(AssertionError):
        _signed_projection({SIGNED_PROJECTION_KEY: annotation})


def test_ctr_007_signed_projection_parser_handles_empty_and_extra_objects() -> None:
    assert _signed_projection({SIGNED_PROJECTION_KEY: {}}) == {}
    projection = {
        "source": "/envelope/protected",
        "canonicalization": "RFC8785",
        "unexpected": True,
    }
    assert _signed_projection({SIGNED_PROJECTION_KEY: projection}) == projection


def test_ctr_007_payload_carries_only_unjudged_evidence_proposals() -> None:
    schema = _claimset_schema()
    root = _local_ref_target(schema, schema)
    payload_schema = _property_schema(schema, root, "payload")
    evidence_collection = _property_schema(schema, payload_schema, "evidence")
    item_schema = evidence_collection.get("items")
    assert item_schema == {"$ref": EVIDENCE_PROPOSAL_SCHEMA_ID}

    claimset = _valid_claimset()
    payload = claimset["payload"]
    assert isinstance(payload, dict)
    proposals = payload["evidence"]
    assert isinstance(proposals, list)
    adjudication_fields = {
        "entailment",
        "verdict",
        "judge_provider",
        "judge_model",
        "judge_prompt_version",
        "judged_at",
        "judged_against",
        "decision",
        "decision_id",
    }
    for proposal in proposals:
        assert isinstance(proposal, dict)
        assert not adjudication_fields.intersection(proposal)


def test_ctr_007_accepts_a_closed_detached_signed_claimset() -> None:
    schema = _claimset_schema()
    _assert_valid(schema, _valid_claimset())


def test_ctr_007_rejects_judged_evidence_spans_in_a_producer_claimset() -> None:
    schema = _claimset_schema()
    claimset = _valid_claimset()
    payload = claimset["payload"]
    assert isinstance(payload, dict)
    payload["evidence"] = [_judged_evidence(0), _judged_evidence(1)]
    _assert_invalid(schema, claimset)


def test_ctr_007_declares_the_exact_signed_projection() -> None:
    schema = _claimset_schema()
    projection = _signed_projection(schema)
    assert projection == {
        "source": "/envelope/protected",
        "fields": list(SIGNED_PROJECTION_FIELDS),
        "excluded": ["/envelope/signature"],
        "canonicalization": "RFC8785",
        "encoding": "UTF-8",
    }
    assert "signature" not in projection["fields"]


def test_ctr_007_declares_digest_canonicalization_and_reference_checks() -> None:
    schema = _claimset_schema()
    for constraint_id, expected in _expected_runtime_constraints().items():
        assert _runtime_constraint(schema, constraint_id) == expected


@pytest.mark.parametrize(
    ("field", "bad_value"),
    (
        ("artifact_type", "nodetrust.other-artifact"),
        ("schema_version", 2),
        ("semantic_projection_version", 2),
        ("canonicalization", "json.dumps-sort-keys"),
        ("canonicalization", "rfc8785"),
        ("digest_algorithm", "sha-1"),
        ("signature_algorithm", "RSA-PSS"),
        ("signature_algorithm", "ed25519"),
    ),
)
def test_ctr_007_rejects_unknown_versions_and_algorithm_confusion(
    field: str,
    bad_value: object,
) -> None:
    schema = _claimset_schema()
    claimset = _valid_claimset()
    _assert_valid(schema, claimset)
    protected = claimset["envelope"]["protected"]
    assert isinstance(protected, dict)
    protected[field] = bad_value
    _assert_invalid(schema, claimset)


@pytest.mark.parametrize(
    ("container", "field"),
    (
        ("root", "envelope"),
        ("root", "payload"),
        ("envelope", "protected"),
        ("envelope", "signature"),
        ("protected", "artifact_type"),
        ("protected", "schema_version"),
        ("protected", "semantic_projection_version"),
        ("protected", "canonicalization"),
        ("protected", "digest_algorithm"),
        ("protected", "payload_size"),
        ("protected", "signature_algorithm"),
        ("protected", "key_id"),
        ("protected", "payload_digest"),
        ("protected", "semantic_digest"),
        ("protected", "claimset_id"),
        ("protected", "run_id"),
        ("protected", "recorded_from"),
        ("payload", "claimset_id"),
        ("payload", "producer_id"),
        ("payload", "producer_config_hash"),
        ("payload", "run_id"),
        ("payload", "as_of"),
        ("payload", "claims"),
        ("payload", "evidence"),
        ("payload", "document_versions"),
    ),
)
def test_ctr_007_requires_signing_and_producer_identity(
    container: str,
    field: str,
) -> None:
    schema = _claimset_schema()
    claimset = _valid_claimset()
    _assert_valid(schema, claimset)
    if container == "root":
        target = claimset
    elif container == "envelope":
        target = claimset["envelope"]
    elif container == "protected":
        target = claimset["envelope"]["protected"]
    else:
        target = claimset["payload"]
    assert isinstance(target, dict)
    del target[field]
    _assert_invalid(schema, claimset)


@pytest.mark.parametrize(
    ("container", "field", "bad_value"),
    (
        ("protected", "claimset_id", "not-a-uuid"),
        ("protected", "run_id", "not-a-uuid"),
        ("protected", "recorded_from", "yesterday"),
        ("protected", "key_id", "   "),
        ("protected", "payload_digest", "sha256:ABCDEF"),
        ("protected", "semantic_digest", "not-a-sha256-digest"),
        ("payload", "producer_id", ""),
        ("payload", "producer_config_hash", "abc123"),
        ("payload", "as_of", "2026-02-30"),
    ),
)
def test_ctr_007_rejects_malformed_signing_and_producer_identity(
    container: str,
    field: str,
    bad_value: object,
) -> None:
    schema = _claimset_schema()
    claimset = _valid_claimset()
    _assert_valid(schema, claimset)
    target = claimset["envelope"]["protected"] if container == "protected" else claimset["payload"]
    assert isinstance(target, dict)
    target[field] = bad_value
    _assert_invalid(schema, claimset)


@pytest.mark.parametrize(
    "bad_signature",
    (
        "",
        ENCODED_SIGNATURE[:-1],
        ENCODED_SIGNATURE + "=",
        "+" + ENCODED_SIGNATURE[1:],
        ENCODED_SIGNATURE + "A",
    ),
)
def test_ctr_007_rejects_malformed_or_ambiguously_encoded_signature_bytes(
    bad_signature: str,
) -> None:
    schema = _claimset_schema()
    claimset = _valid_claimset()
    _assert_valid(schema, claimset)
    envelope = claimset["envelope"]
    assert isinstance(envelope, dict)
    envelope["signature"] = bad_signature
    _assert_invalid(schema, claimset)


@pytest.mark.parametrize(
    ("container_path", "extra_field"),
    (
        ((), "loose_envelope_bytes"),
        (("envelope",), "unsigned_metadata"),
        (("envelope", "protected"), "algorithm_parameters"),
        (("payload",), "uncontracted_payload"),
        (("payload", "document_versions", 0), "source_url"),
        (("payload", "claims", 0), "accepted"),
        (("payload", "evidence", 0), "judge_notes"),
    ),
)
def test_ctr_007_closes_every_claimset_boundary_object(
    container_path: tuple[str | int, ...],
    extra_field: str,
) -> None:
    schema = _claimset_schema()
    claimset = _valid_claimset()
    _assert_valid(schema, claimset)
    target: object = claimset
    for segment in container_path:
        if isinstance(segment, int):
            assert isinstance(target, list)
            target = target[segment]
        else:
            assert isinstance(target, dict)
            target = target[segment]
    assert isinstance(target, dict)
    target[extra_field] = "must-not-pass"
    _assert_invalid(schema, claimset)


def test_ctr_007_declares_finite_payload_and_collection_bounds() -> None:
    schema = _claimset_schema()
    root = _local_ref_target(schema, schema)
    envelope = _property_schema(schema, root, "envelope")
    protected = _property_schema(schema, envelope, "protected")
    payload_size = _property_schema(schema, protected, "payload_size")
    maximum_bytes = payload_size.get("maximum")
    assert isinstance(maximum_bytes, int) and maximum_bytes > 0

    payload = _property_schema(schema, root, "payload")
    for field in ("claims", "evidence", "document_versions"):
        collection = _property_schema(schema, payload, field)
        maximum_items = collection.get("maxItems")
        assert isinstance(maximum_items, int) and maximum_items > 0

    signature = _property_schema(schema, envelope, "signature")
    assert signature.get("minLength") == 86
    assert signature.get("maxLength") == 86

    claimset = _valid_claimset()
    protected_instance = claimset["envelope"]["protected"]
    assert isinstance(protected_instance, dict)
    protected_instance["payload_size"] = maximum_bytes + 1
    _assert_invalid(schema, claimset)


@pytest.mark.parametrize(
    "mutation",
    (
        "dangling-evidence",
        "orphan-evidence",
        "dangling-document",
        "orphan-document",
        "claim-run-mismatch",
        "envelope-run-mismatch",
        "envelope-claimset-mismatch",
    ),
)
def test_ctr_007_rejects_non_closed_reference_graphs(mutation: str) -> None:
    schema = _claimset_schema()
    claimset = _valid_claimset()
    _assert_valid(schema, claimset)
    payload = claimset["payload"]
    protected = claimset["envelope"]["protected"]
    assert isinstance(payload, dict)
    assert isinstance(protected, dict)
    claims = payload["claims"]
    evidence = payload["evidence"]
    documents = payload["document_versions"]
    assert isinstance(claims, list)
    assert isinstance(evidence, list)
    assert isinstance(documents, list)

    if mutation == "dangling-evidence":
        claims[0]["evidence_ids"] = ["80000000-0000-4000-8000-000000000001"]
    elif mutation == "orphan-evidence":
        claims[1]["evidence_ids"] = [EVIDENCE_IDS[0]]
    elif mutation == "dangling-document":
        evidence[0]["document_version_id"] = "90000000-0000-4000-8000-000000000001"
    elif mutation == "orphan-document":
        evidence[1]["document_version_id"] = DOCUMENT_VERSION_IDS[0]
    elif mutation == "claim-run-mismatch":
        claims[0]["run_id"] = "90000000-0000-4000-8000-000000000002"
    elif mutation == "envelope-run-mismatch":
        protected["run_id"] = "90000000-0000-4000-8000-000000000003"
    else:
        protected["claimset_id"] = "90000000-0000-4000-8000-000000000004"
    _assert_invalid(schema, claimset)


@pytest.mark.parametrize("collection", ("claims", "evidence", "document_versions"))
@pytest.mark.parametrize("mutation", ("duplicate-identity", "reverse-order"))
def test_ctr_007_rejects_duplicate_or_unordered_references(
    collection: str,
    mutation: str,
) -> None:
    schema = _claimset_schema()
    claimset = _valid_claimset()
    _assert_valid(schema, claimset)
    payload = claimset["payload"]
    assert isinstance(payload, dict)
    values = payload[collection]
    assert isinstance(values, list)
    if mutation == "reverse-order":
        values.reverse()
    else:
        identity_field = {
            "claims": "claim_id",
            "evidence": "evidence_id",
            "document_versions": "document_version_id",
        }[collection]
        assert isinstance(values[0], dict)
        assert isinstance(values[1], dict)
        values[1][identity_field] = values[0][identity_field]
    _assert_invalid(schema, claimset)
