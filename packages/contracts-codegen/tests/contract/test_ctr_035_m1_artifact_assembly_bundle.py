"""CTR-035 contract for the closed completed-run evaluation assembly snapshot.

This is the public, generated transport boundary between a completed run and the
capability-free M1 artifact assembler.  It is intentionally not a generic retained-content
or database query shape.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from collections.abc import Iterable
from copy import deepcopy
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast

import pytest

JsonObject = dict[str, Any]

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/m1_artifact_assembly_bundle.schema.json"
GENERATOR_PATH = PACKAGE_ROOT / "src/nodetrust_contracts_codegen/generate.py"
PYTHON_ARTIFACT = PACKAGE_ROOT / "generated/python/nodetrust_contracts/__init__.py"
TYPESCRIPT_ARTIFACT = PACKAGE_ROOT / "generated/typescript/index.ts"

SCHEMA_ID = "https://nodetrust.local/schema/m1_artifact_assembly_bundle.schema.json"
RUN_ENVELOPE_SCHEMA_ID = "https://nodetrust.local/schema/run_envelope.schema.json"
RUN_METRICS_SCHEMA_ID = "https://nodetrust.dev/contracts/schema/run_metrics.schema.json"

RUN_ID = "10000000-0000-4000-8000-000000000035"
CONFIG_HASH = "a" * 64
SEMANTIC_DIGEST = "b" * 64
EVIDENCE_ID = "evidence:10000000-0000-4000-8000-000000000035"
EVIDENCE_ARTIFACT_ID = "30000000-0000-4000-8000-000000000035"
EVIDENCE_RELATIVE_PATH = "evidence/30000000-0000-4000-8000-000000000035.json"
DATASET = {"dataset_id": "mil-1-public", "dataset_version": "2026-09-09"}

_FORBIDDEN_FIELD_TOKENS = frozenset(
    {
        "api_key",
        "authorization",
        "cookie",
        "credential",
        "gold",
        "password",
        "secret",
        "sealed",
        "token",
    }
)
_REQUIRED_RUNTIME_CONSTRAINTS = (
    {
        "id": "server-derived-run-envelope-digest",
        "operation": "canonical-sha256-derived-server-side",
        "source": "/run_envelope",
        "target": "/observed_status/run_envelope_digest",
        "enforced_by": "storage-committer-and-api-read",
    },
    {
        "id": "immutable-evidence-byte-closure",
        "operation": "base64-byte-size-and-sha256-match",
        "content": "/evidence_artifacts/*/content_base64",
        "digest": "/evidence_artifacts/*/digest",
        "size": "/evidence_artifacts/*/size_bytes",
        "enforced_by": "storage-committer-and-api-read",
    },
)


class _ValidationError(Protocol):
    @property
    def absolute_path(self) -> Iterable[object]: ...

    @property
    def message(self) -> str: ...


class _Validator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationError]: ...


class _GeneratedModel(Protocol):
    @classmethod
    def model_validate(cls, value: object) -> object: ...


def _descend_json_container(
    cursor: JsonObject | list[Any], part: object
) -> JsonObject | list[Any]:
    if isinstance(cursor, dict):
        assert isinstance(part, str)
        child = cursor[part]
    else:
        assert isinstance(part, int)
        child = cursor[part]
    assert isinstance(child, (dict, list))
    return child


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _load_json(path: Path) -> JsonObject:
    decoded: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(decoded, dict), f"{path.name} must contain one JSON object"
    return cast(JsonObject, decoded)


def _load_schema() -> JsonObject:
    assert SCHEMA_PATH.is_file(), (
        "CTR-035 is accepted, but "
        "contracts/schema/m1_artifact_assembly_bundle.schema.json does not exist"
    )
    return _load_json(SCHEMA_PATH)


def _validator(schema: JsonObject) -> _Validator:
    jsonschema = import_module("jsonschema")
    referencing = import_module("referencing")
    registry = getattr(referencing, "Registry")()
    resource_type = getattr(referencing, "Resource")
    for candidate in sorted((REPOSITORY_ROOT / "contracts/schema").glob("*.schema.json")):
        document = _load_json(candidate)
        identifier = document.get("$id")
        assert isinstance(identifier, str) and identifier, f"{candidate.name} needs a $id"
        registry = registry.with_resource(identifier, resource_type.from_contents(document))
    validator_type = getattr(jsonschema, "Draft202012Validator")
    validator_type.check_schema(schema)
    return cast(
        _Validator,
        validator_type(
            schema, registry=registry, format_checker=getattr(jsonschema, "FormatChecker")()
        ),
    )


def _validation_errors(schema: JsonObject, instance: object) -> tuple[_ValidationError, ...]:
    return tuple(_validator(schema).iter_errors(instance))


def _assert_valid(schema: JsonObject, instance: JsonObject) -> None:
    assert not _validation_errors(schema, instance)


def _assert_invalid(schema: JsonObject, instance: JsonObject) -> None:
    assert _validation_errors(schema, instance), f"unexpectedly accepted: {instance!r}"


def _evidence_bytes() -> bytes:
    return _canonical_bytes(
        {
            "schema_version": "1.0.0",
            "evidence_id": EVIDENCE_ID,
            "source": "public-primary-register",
            "statement": "Example Parent owns 75 percent of Example Subsidiary.",
        }
    )


def _run_envelope(evidence: bytes) -> JsonObject:
    evidence_digest = sha256(evidence).hexdigest()
    return {
        "schema_version": "1.0.0",
        "run_id": RUN_ID,
        "attempt_number": 1,
        "predecessor_run_id": None,
        "config_hash": CONFIG_HASH,
        "code_commit": "c" * 40,
        "execution": {"mode": "synthetic"},
        "state": {
            "state": "completed",
            "checkpoint_verification": {
                "checkpoint_id": "60000000-0000-4000-8000-000000000035",
                "recovery_manifest_artifact_id": "70000000-0000-4000-8000-000000000035",
                "verified_at": "2026-09-09T01:10:00Z",
                "failure_domain": "physically_distinct_encrypted_local_medium",
                "transaction_high_water_durable": True,
                "artifact_digests_verified": True,
                "postgres_archive_verified": True,
                "closed_manifest_verified": True,
                "encryption_verified": True,
                "distinct_medium_verified": True,
                "second_medium_read_back_verified": True,
                "manifest_published_last": True,
                "directory_synced": True,
            },
        },
        "semantic_projection": {
            "projection_version": "1.0.0",
            "artifact_id": "80000000-0000-4000-8000-000000000035",
            "canonicalization": "RFC8785",
            "digest_algorithm": "sha256",
            "semantic_digest": SEMANTIC_DIGEST,
        },
        "source_snapshot": {
            "snapshot_id": "mil-1-source-snapshot-2026-09-09",
            "digest_algorithm": "sha256",
            "digest": "d" * 64,
        },
        "recording_sets": {
            "source": {
                "recording_set_id": "mil-1-source-recordings-2026-09-09",
                "digest_algorithm": "sha256",
                "digest": "e" * 64,
                "recording_count": 1,
            },
            "model": {
                "recording_set_id": "mil-1-model-recordings-2026-09-09",
                "digest_algorithm": "sha256",
                "digest": "f" * 64,
                "recording_count": 1,
            },
        },
        "coverage": {
            "status": "complete",
            "scope_total": 1,
            "checked": 1,
            "failed": 0,
            "unresolved": 0,
            "open_questions": [],
        },
        "budget": {
            "limits": {
                "max_tokens_in": 1000,
                "max_tokens_out": 1000,
                "max_cost_usd": 10,
                "max_tool_calls": 10,
                "max_wall_seconds": 60,
                "max_fetches_per_source": 2,
            },
            "usage": {
                "tokens_in": 100,
                "tokens_out": 50,
                "cost_usd": 0,
                "tool_calls": 2,
                "wall_seconds": 5,
                "peak_fetches_per_source": 1,
            },
            "status": "within_budget",
            "exhausted_dimensions": [],
        },
        "artifacts": [
            {
                "artifact_type": "semantic_artifact",
                "artifact_id": "80000000-0000-4000-8000-000000000035",
                "digest_algorithm": "sha256",
                "digest": SEMANTIC_DIGEST,
                "size_bytes": 512,
            },
            {
                "artifact_type": "recovery_manifest",
                "artifact_id": "70000000-0000-4000-8000-000000000035",
                "digest_algorithm": "sha256",
                "digest": "1" * 64,
                "size_bytes": 512,
            },
            {
                "artifact_type": "evidence",
                "artifact_id": EVIDENCE_ARTIFACT_ID,
                "digest_algorithm": "sha256",
                "digest": evidence_digest,
                "size_bytes": len(evidence),
            },
        ],
        "telemetry": {
            "trace_id": "2" * 32,
            "provider_request_ids": ["provider-request-T456"],
            "measured_cost_usd": 0,
            "measured_latency_ms": 5000,
        },
        "started_at": "2026-09-09T01:00:00Z",
        "finished_at": "2026-09-09T01:09:00Z",
        "recorded_from": "2026-09-09T01:00:00Z",
        "recorded_to": "2026-09-09T01:09:00Z",
    }


def _bundle() -> JsonObject:
    evidence = _evidence_bytes()
    envelope = _run_envelope(evidence)
    return {
        "schema_version": "1.0.0",
        "run_envelope": envelope,
        "observed_status": {
            "schema_version": "1.0.0",
            "run_id": RUN_ID,
            "state": "completed",
            "config_hash": CONFIG_HASH,
            "semantic_digest": SEMANTIC_DIGEST,
            "run_envelope_digest": sha256(_canonical_bytes(envelope)).hexdigest(),
            "dataset": deepcopy(DATASET),
            "evaluation_scope": [{"tier": "T0", "quadrant": "②"}],
        },
        "public_run_records": [
            {
                "schema_version": "1.0.0",
                "record_type": "profile",
                "run_id": RUN_ID,
                "config_hash": CONFIG_HASH,
                "semantic_digest": SEMANTIC_DIGEST,
                "dataset": deepcopy(DATASET),
                "evaluation_scope": [{"tier": "T0", "quadrant": "②"}],
                "facts": [
                    {
                        "fact_id": "90000000-0000-4000-8000-000000000035",
                        "predicate": "owns",
                        "subject_id": "a0000000-0000-4000-8000-000000000035",
                        "object_id": "b0000000-0000-4000-8000-000000000035",
                        "percentage": 75,
                        "evidence_refs": [
                            {
                                "evidence_id": EVIDENCE_ID,
                                "artifact_id": EVIDENCE_ARTIFACT_ID,
                                "relative_path": EVIDENCE_RELATIVE_PATH,
                                "digest_algorithm": "sha256",
                                "digest": sha256(evidence).hexdigest(),
                                "size_bytes": len(evidence),
                            }
                        ],
                    }
                ],
            }
        ],
        "public_evaluation_records": [
            {
                "schema_version": "1.0.0",
                "run_id": RUN_ID,
                "config_hash": CONFIG_HASH,
                "dataset": deepcopy(DATASET),
                "evaluation_started_at": "2026-09-09T01:11:00Z",
                "evaluation_completed_at": "2026-09-09T01:12:00Z",
                "metrics": [
                    {
                        "metric_name": "evidence_presence_rate",
                        "metric_version": "1.0.0",
                        "tier": "T0",
                        "quadrant": "②",
                        "value": {"kind": "number", "value": 1},
                        "unit": "ratio",
                        "direction": "target",
                        "sample_count": 1,
                        "evidence_refs": [EVIDENCE_ID],
                        "artifact_refs": [],
                    }
                ],
            }
        ],
        "evidence_artifacts": [
            {
                "evidence_id": EVIDENCE_ID,
                "artifact_id": EVIDENCE_ARTIFACT_ID,
                "relative_path": EVIDENCE_RELATIVE_PATH,
                "digest_algorithm": "sha256",
                "digest": sha256(evidence).hexdigest(),
                "size_bytes": len(evidence),
                "content_base64": base64.b64encode(evidence).decode("ascii"),
            }
        ],
    }


def _properties(schema: JsonObject) -> JsonObject:
    properties = schema.get("properties")
    assert isinstance(properties, dict), "CTR-035 root must declare object properties"
    return cast(JsonObject, properties)


def _local_definition(schema: JsonObject, name: str) -> JsonObject:
    definitions = schema.get("$defs")
    assert isinstance(definitions, dict), "CTR-035 must have local bounded definitions"
    definition = definitions.get(name)
    assert isinstance(definition, dict), f"CTR-035 is missing its {name} definition"
    return cast(JsonObject, definition)


def _assert_closed_and_bounded(schema: object, *, label: str = "root") -> None:
    if not isinstance(schema, dict):
        return
    reference = schema.get("$ref")
    if isinstance(reference, str) and not reference.startswith("#/"):
        return
    if schema.get("type") == "object" or "required" in schema:
        assert schema.get("additionalProperties") is False, f"{label} must be closed"
    if schema.get("type") == "array":
        assert isinstance(schema.get("maxItems"), int), f"{label} must have maxItems"
    for key, value in schema.items():
        if key == "$ref":
            continue
        if isinstance(value, dict):
            _assert_closed_and_bounded(value, label=f"{label}/{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                _assert_closed_and_bounded(child, label=f"{label}/{key}/{index}")


@pytest.mark.skipif(not SCHEMA_PATH.is_file(), reason="CTR-035 schema is the T457 implementation")
def test_ctr_035_is_a_registered_closed_generated_response_contract() -> None:
    schema = _load_schema()
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == SCHEMA_ID
    assert schema["title"] == "M1ArtifactAssemblyBundle"
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False
    assert schema.get("x-nodetrust-response-only") is True
    assert set(schema.get("required", [])) == {
        "schema_version",
        "run_envelope",
        "observed_status",
        "public_run_records",
        "public_evaluation_records",
        "evidence_artifacts",
    }
    _assert_closed_and_bounded(schema)


def test_ctr_035_schema_creation_is_required_before_implementation() -> None:
    _load_schema()


@pytest.mark.skipif(not SCHEMA_PATH.is_file(), reason="CTR-035 schema is the T457 implementation")
def test_ctr_035_reuses_the_exact_run_envelope_and_ctr_016_metric_contracts() -> None:
    schema = _load_schema()
    properties = _properties(schema)
    run_envelope = properties.get("run_envelope")
    assert run_envelope == {"$ref": RUN_ENVELOPE_SCHEMA_ID}

    evaluation_records = properties.get("public_evaluation_records")
    assert isinstance(evaluation_records, dict)
    items = evaluation_records.get("items")
    assert isinstance(items, dict)
    all_of = items.get("allOf")
    assert isinstance(all_of, list) and all_of
    assert {item.get("$ref") for item in all_of if isinstance(item, dict)} == {
        RUN_METRICS_SCHEMA_ID
    }


@pytest.mark.skipif(not SCHEMA_PATH.is_file(), reason="CTR-035 schema is the T457 implementation")
def test_ctr_035_accepts_one_completed_bounded_public_assembly_snapshot() -> None:
    schema = _load_schema()
    _assert_valid(schema, _bundle())


@pytest.mark.skipif(not SCHEMA_PATH.is_file(), reason="CTR-035 schema is the T457 implementation")
@pytest.mark.parametrize(
    ("target", "replacement"),
    [
        (("observed_status", "state"), "running"),
        (("observed_status", "run_envelope_digest"), "A" * 64),
        (("observed_status", "run_envelope_digest"), "not-a-digest"),
        (("observed_status", "evaluation_scope"), []),
        (("evidence_artifacts", 0, "digest_algorithm"), "sha512"),
        (("evidence_artifacts", 0, "relative_path"), "/etc/passwd"),
        (("evidence_artifacts", 0, "relative_path"), "../outside.json"),
        (("evidence_artifacts", 0, "content_base64"), "not base64!"),
    ],
)
def test_ctr_035_rejects_noncompleted_noncanonical_or_unsafe_boundary_values(
    target: tuple[object, ...], replacement: object
) -> None:
    schema = _load_schema()
    invalid = _bundle()
    cursor: object = invalid
    for part in target[:-1]:
        assert isinstance(cursor, (dict, list))
        cursor = _descend_json_container(cursor, part)
    assert isinstance(cursor, dict)
    cursor[cast(str, target[-1])] = replacement
    _assert_invalid(schema, invalid)


@pytest.mark.skipif(not SCHEMA_PATH.is_file(), reason="CTR-035 schema is the T457 implementation")
@pytest.mark.parametrize(
    ("container", "field"),
    [
        ((), "api_key"),
        (("observed_status",), "caller_requested_digest"),
        (("public_run_records", 0), "gold_label"),
        (("public_evaluation_records", 0), "credential"),
        (("evidence_artifacts", 0), "absolute_path"),
        (("evidence_artifacts", 0), "content"),
    ],
)
def test_ctr_035_rejects_credentials_sealed_data_and_generic_content_or_path_fields(
    container: tuple[object, ...], field: str
) -> None:
    schema = _load_schema()
    invalid = _bundle()
    cursor: object = invalid
    for part in container:
        assert isinstance(cursor, (dict, list))
        cursor = _descend_json_container(cursor, part)
    assert isinstance(cursor, dict)
    cursor[field] = "must-not-cross-this-boundary"
    _assert_invalid(schema, invalid)


@pytest.mark.skipif(not SCHEMA_PATH.is_file(), reason="CTR-035 schema is the T457 implementation")
def test_ctr_035_declares_server_derived_digest_and_immutable_byte_closure_checks() -> None:
    schema = _load_schema()
    constraints = schema.get("x-nodetrust-runtime-constraints")
    assert isinstance(constraints, list)
    declared = [constraint for constraint in constraints if isinstance(constraint, dict)]
    for expected in _REQUIRED_RUNTIME_CONSTRAINTS:
        assert expected in declared

    observed_status = _local_definition(schema, "observedStatus")
    observed_properties = _properties(observed_status)
    digest = observed_properties.get("run_envelope_digest")
    assert isinstance(digest, dict)
    assert digest.get("readOnly") is True


@pytest.mark.skipif(not SCHEMA_PATH.is_file(), reason="CTR-035 schema is the T457 implementation")
def test_ctr_035_has_no_secret_sealed_gold_or_generic_path_surface() -> None:
    schema = _load_schema()
    serialized = json.dumps(schema, sort_keys=True).casefold()
    for forbidden in _FORBIDDEN_FIELD_TOKENS:
        assert forbidden not in serialized, f"CTR-035 must not expose {forbidden!r}"

    evidence_artifact = _local_definition(schema, "evidenceArtifact")
    properties = _properties(evidence_artifact)
    assert set(properties) == {
        "evidence_id",
        "artifact_id",
        "relative_path",
        "digest_algorithm",
        "digest",
        "size_bytes",
        "content_base64",
    }
    content_base64 = properties["content_base64"]
    assert isinstance(content_base64, dict)
    assert isinstance(content_base64.get("maxLength"), int)
    assert content_base64["maxLength"] <= 22369624


@pytest.mark.skipif(not SCHEMA_PATH.is_file(), reason="CTR-035 schema is the T457 implementation")
def test_ctr_035_generated_python_and_typescript_bindings_are_current_and_public() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(GENERATOR_PATH),
            "--schema-dir",
            str(SCHEMA_PATH.parent),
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
        "CTR-035 generated bindings drifted from the schema source. Regenerate both artifacts.\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    generated = import_module("nodetrust_contracts")
    model = getattr(generated, "M1ArtifactAssemblyBundle", None)
    assert isinstance(model, type), "CTR-035 generated Python binding is missing"
    assert callable(getattr(model, "model_validate", None)), (
        "CTR-035 generated Python binding lacks model_validate"
    )
    cast(type[_GeneratedModel], model).model_validate(_bundle())
    assert "export interface M1ArtifactAssemblyBundle {" in TYPESCRIPT_ARTIFACT.read_text(
        encoding="utf-8"
    )
