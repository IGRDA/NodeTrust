"""CTR-035 acceptance tests for the completed-run evaluation artifact route.

The route is deliberately a closed snapshot boundary.  It may ask the public
storage read port for one completed bundle, but it must never turn into a
retained-document, evaluator, or generic blob capability.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import importlib
from collections.abc import Mapping
from typing import Any, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

runtime = importlib.import_module("nodetrust_api.runtime")
api_main = importlib.import_module("nodetrust_api.main")
contracts = importlib.import_module("nodetrust_contracts")
M1ArtifactAssemblyBundle = cast(Any, getattr(contracts, "M1ArtifactAssemblyBundle"))
RunEnvelope = cast(Any, getattr(contracts, "RunEnvelope"))

RUN_ID = uuid5(NAMESPACE_URL, "T460 completed run")
ACTIVE_RUN_ID = uuid5(NAMESPACE_URL, "T460 active run")
MISSING_RUN_ID = uuid5(NAMESPACE_URL, "T460 missing run")
FACT_ID = uuid5(NAMESPACE_URL, "T460 fact")
SUBJECT_ID = uuid5(NAMESPACE_URL, "T460 subject")
OBJECT_ID = uuid5(NAMESPACE_URL, "T460 object")
EVIDENCE_ARTIFACT_ID = uuid5(NAMESPACE_URL, "T460 evidence artifact")
SEMANTIC_ARTIFACT_ID = uuid5(NAMESPACE_URL, "T460 semantic artifact")
RECOVERY_MANIFEST_ID = uuid5(NAMESPACE_URL, "T460 recovery manifest")
CHECKPOINT_ID = uuid5(NAMESPACE_URL, "T460 checkpoint")
CONFIG_HASH = "a" * 64
SEMANTIC_DIGEST = "c" * 64
EVIDENCE_BYTES = b'{"evidence":"closed T460 assembly input"}'
EVIDENCE_DIGEST = hashlib.sha256(EVIDENCE_BYTES).hexdigest()


class _RetainedContentWasRead(AssertionError):
    """Raised if this route tries to escape its closed storage snapshot."""


class _StorageReads:
    def __init__(self, bundle: object | None) -> None:
        self.bundle = bundle
        self.bundle_calls: list[UUID] = []
        self.retained_content_reads = 0

    def get_m1_artifact_assembly_bundle(self, run_id: UUID) -> object | None:
        self.bundle_calls.append(run_id)
        return self.bundle if run_id == RUN_ID else None

    def get_citation_content(self, *args: object, **kwargs: object) -> object:
        del args, kwargs
        self.retained_content_reads += 1
        raise _RetainedContentWasRead("artifact assembly must not read retained content")

    def get_completed_run_envelope(self, *args: object, **kwargs: object) -> object:
        del args, kwargs
        raise AssertionError("artifact assembly must use its closed bundle read only")


class _RunSubmissions:
    def start_run(self, request: object) -> object:
        del request
        raise AssertionError("the evaluation artifact route must not submit a run")

    def get_run(self, run_id: UUID) -> object | None:
        del run_id
        raise AssertionError("the evaluation artifact route must not inspect active runs")


class _RuntimeAdapter(Protocol):
    def get_m1_artifact_assembly_bundle(self, run_id: UUID) -> object: ...


def _hex(character: str) -> str:
    return character * 64


def _completed_envelope() -> object:
    return RunEnvelope.model_validate(
        {
            "schema_version": "1.0.0",
            "run_id": str(RUN_ID),
            "attempt_number": 1,
            "predecessor_run_id": None,
            "config_hash": CONFIG_HASH,
            "code_commit": "b" * 40,
            "execution": {"mode": "synthetic"},
            "state": {
                "state": "completed",
                "checkpoint_verification": {
                    "checkpoint_id": str(CHECKPOINT_ID),
                    "recovery_manifest_artifact_id": str(RECOVERY_MANIFEST_ID),
                    "verified_at": "2026-09-09T12:00:00Z",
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
                "canonicalization": "RFC8785",
                "digest_algorithm": "sha256",
                "semantic_digest": SEMANTIC_DIGEST,
                "artifact_id": str(SEMANTIC_ARTIFACT_ID),
            },
            "source_snapshot": {
                "snapshot_id": "t460-source-snapshot",
                "digest_algorithm": "sha256",
                "digest": _hex("d"),
            },
            "recording_sets": {
                "source": {
                    "recording_set_id": "t460-source-recordings",
                    "digest_algorithm": "sha256",
                    "digest": _hex("e"),
                    "recording_count": 0,
                },
                "model": {
                    "recording_set_id": "t460-model-recordings",
                    "digest_algorithm": "sha256",
                    "digest": _hex("f"),
                    "recording_count": 0,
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
                    "max_cost_usd": 2.0,
                    "max_tool_calls": 40,
                    "max_wall_seconds": 300.0,
                    "max_fetches_per_source": 2,
                },
                "usage": {
                    "tokens_in": 200,
                    "tokens_out": 100,
                    "cost_usd": 0.25,
                    "tool_calls": 4,
                    "wall_seconds": 12.0,
                    "peak_fetches_per_source": 1,
                },
                "status": "within_budget",
                "exhausted_dimensions": [],
            },
            "artifacts": [
                {
                    "artifact_type": "semantic_artifact",
                    "artifact_id": str(SEMANTIC_ARTIFACT_ID),
                    "digest_algorithm": "sha256",
                    "digest": SEMANTIC_DIGEST,
                    "size_bytes": 128,
                },
                {
                    "artifact_type": "recovery_manifest",
                    "artifact_id": str(RECOVERY_MANIFEST_ID),
                    "digest_algorithm": "sha256",
                    "digest": _hex("2"),
                    "size_bytes": 128,
                },
            ],
            "telemetry": {
                "trace_id": "1" * 32,
                "provider_request_ids": [],
                "measured_cost_usd": 0.25,
                "measured_latency_ms": 1200,
            },
            "started_at": "2026-09-09T11:58:00Z",
            "finished_at": "2026-09-09T12:00:00Z",
            "recorded_from": "2026-09-09T11:58:00Z",
            "recorded_to": "2026-09-09T12:00:00Z",
        }
    )


def _bundle_payload() -> dict[str, object]:
    envelope = cast(Any, _completed_envelope()).model_dump(mode="json")
    dataset = {"dataset_id": "t460-fixture", "dataset_version": "1.0.0"}
    scope = [{"tier": "T0", "quadrant": "②"}]
    evidence = {
        "evidence_id": "t460-evidence",
        "artifact_id": str(EVIDENCE_ARTIFACT_ID),
        "relative_path": "evidence/t460-accepted-span.json",
        "digest_algorithm": "sha256",
        "digest": EVIDENCE_DIGEST,
        "size_bytes": len(EVIDENCE_BYTES),
    }
    return {
        "schema_version": "1.0.0",
        "run_envelope": envelope,
        "observed_status": {
            "schema_version": "1.0.0",
            "run_id": str(RUN_ID),
            "state": "completed",
            "config_hash": CONFIG_HASH,
            "semantic_digest": SEMANTIC_DIGEST,
            "run_envelope_digest": _hex("9"),
            "dataset": dataset,
            "evaluation_scope": scope,
        },
        "public_run_records": [
            {
                "schema_version": "1.0.0",
                "record_type": "profile",
                "run_id": str(RUN_ID),
                "config_hash": CONFIG_HASH,
                "semantic_digest": SEMANTIC_DIGEST,
                "dataset": dataset,
                "evaluation_scope": scope,
                "facts": [
                    {
                        "fact_id": str(FACT_ID),
                        "predicate": "OWNS",
                        "subject_id": str(SUBJECT_ID),
                        "object_id": str(OBJECT_ID),
                        "percentage": 25.0,
                        "evidence_refs": [evidence],
                    }
                ],
            }
        ],
        "public_evaluation_records": [
            {
                "schema_version": "1.0.0",
                "run_id": str(RUN_ID),
                "config_hash": CONFIG_HASH,
                "dataset": dataset,
                "evaluation_started_at": "2026-09-09T12:01:00Z",
                "evaluation_completed_at": "2026-09-09T12:02:00Z",
                "metrics": [
                    {
                        "metric_name": "assembly_closure",
                        "metric_version": "1.0.0",
                        "tier": "T0",
                        "quadrant": "②",
                        "value": {"kind": "number", "value": 1.0},
                        "unit": "ratio",
                        "direction": "descriptive",
                        "sample_count": 1,
                        "evidence_refs": ["t460-evidence"],
                        "artifact_refs": [str(EVIDENCE_ARTIFACT_ID)],
                    }
                ],
            }
        ],
        "evidence_artifacts": [
            {
                **evidence,
                "content_base64": base64.b64encode(EVIDENCE_BYTES).decode("ascii"),
            }
        ],
    }


def _adapter(storage: _StorageReads) -> _RuntimeAdapter:
    adapter_type = getattr(runtime, "PostgresAcceptedKnowledgePorts", None)
    assert isinstance(adapter_type, type)
    return cast(
        _RuntimeAdapter,
        adapter_type(storage_read_port=storage, run_submission_port=_RunSubmissions()),
    )


def _client(storage: _StorageReads) -> TestClient:
    app = cast(FastAPI, getattr(api_main, "create_app")(_adapter(storage)))
    return TestClient(app, raise_server_exceptions=False)


def _route(app: FastAPI, path: str, method: str) -> APIRoute:
    matches = [
        route
        for route in app.routes
        if (
            isinstance(route, APIRoute)
            and route.path == path
            and route.methods is not None
            and method in route.methods
        )
    ]
    assert len(matches) == 1, f"expected exactly one {method} {path} route"
    return matches[0]


def _all_keys(value: object) -> set[str]:
    if isinstance(value, Mapping):
        return set(value).union(*( _all_keys(child) for child in value.values()))
    if isinstance(value, list):
        return set().union(*(_all_keys(child) for child in value)) if value else set()
    return set()


def test_route_is_one_unversioned_generated_completed_snapshot() -> None:
    storage = _StorageReads(_bundle_payload())
    app = cast(FastAPI, getattr(api_main, "create_app")(_adapter(storage)))

    route = _route(app, "/runs/{run_id}/evaluation-artifact-input", "GET")

    assert route.response_model is M1ArtifactAssemblyBundle
    assert not any(
        isinstance(candidate, APIRoute)
        and "evaluation-artifact-input" in candidate.path
        and candidate.path != "/runs/{run_id}/evaluation-artifact-input"
        for candidate in app.routes
    )
    assert _route(app, "/runs/{run_id}", "GET").response_model is RunEnvelope


def test_completed_bundle_comes_only_from_the_closed_public_storage_read() -> None:
    storage = _StorageReads(_bundle_payload())
    with _client(storage) as client:
        response = client.get(f"/runs/{RUN_ID}/evaluation-artifact-input")

    assert response.status_code == 200, response.text
    bundle = M1ArtifactAssemblyBundle.model_validate(response.json())
    assert bundle.observed_status.run_id == RUN_ID
    assert bundle.observed_status.state == "completed"
    assert storage.bundle_calls == [RUN_ID]
    assert storage.retained_content_reads == 0
    response_keys = _all_keys(response.json())
    assert not response_keys.intersection(
        {
            "api_key",
            "credential",
            "credentials",
            "token",
            "blob_ref",
            "generic_path",
            "sealed_case",
            "gold_label",
            "evaluator",
            "judge_prompt",
        }
    )


def test_active_and_missing_runs_are_indistinguishable_absent_completed_snapshots() -> None:
    storage = _StorageReads(_bundle_payload())
    with _client(storage) as client:
        active = client.get(f"/runs/{ACTIVE_RUN_ID}/evaluation-artifact-input")
        missing = client.get(f"/runs/{MISSING_RUN_ID}/evaluation-artifact-input")

    assert active.status_code == missing.status_code == 404
    assert active.json() == missing.json() == {"detail": {"code": "RUN_NOT_FOUND"}}
    assert storage.bundle_calls == [ACTIVE_RUN_ID, MISSING_RUN_ID]
    assert storage.retained_content_reads == 0


def test_invalid_or_oversized_closure_is_rejected_without_retained_content_access() -> None:
    for field, value in (
        ("relative_path", "../escape.json"),
        ("size_bytes", 16_777_217),
    ):
        payload = copy.deepcopy(_bundle_payload())
        artifact = cast(dict[str, object], cast(list[object], payload["evidence_artifacts"])[0])
        artifact[field] = value
        storage = _StorageReads(payload)
        with _client(storage) as client:
            response = client.get(f"/runs/{RUN_ID}/evaluation-artifact-input")

        assert response.status_code == 503, response.text
        assert response.json() == {"detail": {"code": "M1_ARTIFACT_ASSEMBLY_BUNDLE_INVALID"}}
        assert storage.bundle_calls == [RUN_ID]
        assert storage.retained_content_reads == 0
