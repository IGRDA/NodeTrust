"""CTR-035/ADR-0056 acceptance tests for the closed scorer-input storage boundary.

The public bundle is deliberately a completed-run projection, not a mutable report
or a retained-blob query surface.  These tests use the production commit and
completion transitions before exercising the new SECURITY DEFINER write path.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import importlib
from collections.abc import Callable
from typing import Any, Protocol, cast
from uuid import UUID

import psycopg
import pytest
from psycopg import Connection

JsonObject = dict[str, Any]

storage = importlib.import_module("nodetrust_storage")
generated = importlib.import_module("nodetrust_contracts")
completed = importlib.import_module(
    "packages.storage.tests.integration.test_completed_run_citation_projection"
)
read_fixture = importlib.import_module("packages.storage.tests.integration.test_m1_read_models")

_COMMITTER = "nodetrust_committer"
_API = "nodetrust_api"
_ASSEMBLY_TABLE = "public.m1_artifact_assembly_inputs"
_API_VIEW = "public.api_m1_artifact_assembly_bundles"
_WRITE_FUNCTION = "public.record_m1_artifact_assembly_input(jsonb)"
_NON_COMMITTER_ROLES = (
    "nodetrust_api",
    "nodetrust_planner",
    "nodetrust_projector",
    "nodetrust_judge",
)
_NO_PRODUCER_OR_EVALUATOR_ROLES = (
    "nodetrust_producer",
    "nodetrust_researcher",
    "nodetrust_extractor",
    "nodetrust_signer",
    "nodetrust_evaluator",
    "nodetrust_scorer",
)


class _GeneratedInstance(Protocol):
    def model_dump(self, *, mode: str, by_alias: bool) -> dict[str, object]: ...


class _GeneratedModel(Protocol):
    def model_validate(
        self, value: object, *, from_attributes: bool = False
    ) -> _GeneratedInstance: ...


class _StorageSurface(Protocol):
    def record_m1_artifact_assembly_input(
        self, connection: Connection[Any], artifact_input: JsonObject
    ) -> object: ...

    def get_m1_artifact_assembly_bundle(
        self, connection: Connection[Any], run_id: UUID
    ) -> object | None: ...


def _surface() -> _StorageSurface:
    required = (
        "record_m1_artifact_assembly_input",
        "get_m1_artifact_assembly_bundle",
    )
    missing = [name for name in required if not callable(getattr(storage, name, None))]
    assert not missing, (
        "T458 requires a public committer-only record operation and a separate completed-only "
        "API read operation; missing: " + ", ".join(missing)
    )
    return cast(_StorageSurface, storage)


def _canonical(value: object) -> bytes:
    canonicalize = cast(Callable[[object], bytes], getattr(completed, "_canonical"))
    return canonicalize(value)


def _digest(value: object) -> str:
    payload = value if isinstance(value, bytes) else _canonical(value)
    return hashlib.sha256(payload).hexdigest()


def _model(name: str) -> _GeneratedModel:
    candidate = getattr(generated, name, None)
    assert isinstance(candidate, type), f"generated contract model {name} is missing"
    return cast(_GeneratedModel, candidate)


def _validated_bundle(value: object) -> JsonObject:
    try:
        model = _model("M1ArtifactAssemblyBundle")
        return cast(
            JsonObject,
            model.model_validate(value, from_attributes=True).model_dump(mode="json", by_alias=True),
        )
    except Exception as error:
        pytest.fail(f"the public storage projection must be CTR-035 exactly: {error}")


def _assembly_input(run_envelope: JsonObject) -> JsonObject:
    """Return a valid write input; the server must add the response-only digest."""

    semantic_projection = cast(JsonObject, run_envelope["semantic_projection"])
    config_hash = cast(str, run_envelope["config_hash"])
    semantic_digest = cast(str, semantic_projection["semantic_digest"])
    evidence_id = read_fixture.ACCEPTED_EVIDENCE_ID
    evidence_artifact_id = evidence_id
    evidence_bytes = b'{"evidence":"T458 immutable retained closure"}'
    evidence_digest = _digest(evidence_bytes)
    dataset: JsonObject = {"dataset_id": "m1-contract-fixture", "dataset_version": "1.0.0"}
    evaluation_scope = [{"tier": "T0", "quadrant": "②"}]
    evidence_reference: JsonObject = {
        "evidence_id": str(evidence_id),
        "artifact_id": str(evidence_artifact_id),
        "relative_path": "evidence/accepted-span.json",
        "digest_algorithm": "sha256",
        "digest": evidence_digest,
        "size_bytes": len(evidence_bytes),
    }
    return {
        "schema_version": "1.0.0",
        "run_envelope": copy.deepcopy(run_envelope),
        "observed_status": {
            "schema_version": "1.0.0",
            "run_id": str(read_fixture.RUN_ID),
            "state": "completed",
            "config_hash": config_hash,
            "semantic_digest": semantic_digest,
            "dataset": dataset,
            "evaluation_scope": evaluation_scope,
        },
        "public_run_records": [
            {
                "schema_version": "1.0.0",
                "record_type": "profile",
                "run_id": str(read_fixture.RUN_ID),
                "config_hash": config_hash,
                "semantic_digest": semantic_digest,
                "dataset": dataset,
                "evaluation_scope": evaluation_scope,
                "facts": [
                    {
                        "fact_id": str(read_fixture.FACT_ID),
                        "predicate": "OWNS",
                        "subject_id": str(read_fixture.SUBJECT_ID),
                        "object_id": str(read_fixture.OBJECT_ID),
                        "percentage": 25.0,
                        "evidence_refs": [evidence_reference],
                    }
                ],
            }
        ],
        "public_evaluation_records": [
            {
                "schema_version": "1.0.0",
                "run_id": str(read_fixture.RUN_ID),
                "config_hash": config_hash,
                "dataset": dataset,
                "evaluation_started_at": "2026-07-08T09:31:01Z",
                "evaluation_completed_at": "2026-07-08T09:31:02Z",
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
                        "evidence_refs": [str(evidence_id)],
                        "artifact_refs": [str(evidence_artifact_id)],
                    }
                ],
            }
        ],
        "evidence_artifacts": [
            {
                **evidence_reference,
                "content_base64": base64.b64encode(evidence_bytes).decode("ascii"),
            }
        ],
    }


def _record(
    surface: _StorageSurface, database_url: str, artifact_input: JsonObject
) -> None:
    with read_fixture._role_connection(database_url, _COMMITTER) as committer:
        surface.record_m1_artifact_assembly_input(committer, artifact_input)
        committer.commit()


def _rejected_record(
    surface: _StorageSurface, database_url: str, artifact_input: JsonObject
) -> None:
    with read_fixture._role_connection(database_url, _COMMITTER) as committer:
        with pytest.raises(psycopg.Error):
            surface.record_m1_artifact_assembly_input(committer, artifact_input)
        committer.rollback()


def test_storage_publicly_exposes_the_closed_committer_write_and_api_read_operations() -> None:
    _surface()


def test_artifact_input_is_append_only_completed_only_and_projects_a_server_derived_bundle() -> None:
    surface = _surface()
    with completed._checkpointing_scenario() as scenario:
        artifact_input = _assembly_input(scenario.expected_envelope)
        with read_fixture._role_connection(scenario.database_url, _API) as api:
            assert surface.get_m1_artifact_assembly_bundle(api, read_fixture.RUN_ID) is None

        completed._complete(scenario.database_url, scenario.checkpoint)
        _record(surface, scenario.database_url, artifact_input)

        with read_fixture._role_connection(scenario.database_url, _API) as api:
            first = surface.get_m1_artifact_assembly_bundle(api, read_fixture.RUN_ID)
            repeated = surface.get_m1_artifact_assembly_bundle(api, read_fixture.RUN_ID)

        replacement = copy.deepcopy(artifact_input)
        replacement["evidence_artifacts"][0]["content_base64"] = base64.b64encode(
            b'{"evidence":"replacement is forbidden"}'
        ).decode("ascii")
        _rejected_record(surface, scenario.database_url, replacement)

    assert first is not None
    assert repeated is not None
    actual = _validated_bundle(first)
    assert _validated_bundle(repeated) == actual
    expected = copy.deepcopy(artifact_input)
    observed_status = cast(JsonObject, expected["observed_status"])
    observed_status["run_envelope_digest"] = _digest(expected["run_envelope"])
    assert actual == expected
    assert actual["observed_status"]["run_envelope_digest"] == _digest(
        actual["run_envelope"]
    )
    assert "run_envelope_digest" not in artifact_input["observed_status"], (
        "the response-only envelope digest must be derived by storage, never supplied by a caller"
    )


@pytest.mark.parametrize(
    ("defect", "mutate"),
    [
        (
            "non-completed run",
            lambda payload: cast(JsonObject, payload["observed_status"]).__setitem__(
                "state", "checkpointing"
            ),
        ),
        (
            "wrong frozen config identity",
            lambda payload: cast(JsonObject, payload["observed_status"]).__setitem__(
                "config_hash", _digest(b"wrong config")
            ),
        ),
        (
            "wrong frozen semantic identity",
            lambda payload: cast(JsonObject, payload["observed_status"]).__setitem__(
                "semantic_digest", _digest(b"wrong semantic")
            ),
        ),
        (
            "caller supplied envelope digest",
            lambda payload: cast(JsonObject, payload["observed_status"]).__setitem__(
                "run_envelope_digest", _digest(b"caller controlled digest")
            ),
        ),
        (
            "metric outside the observed scope",
            lambda payload: cast(list[JsonObject], payload["public_evaluation_records"])[0][
                "metrics"
            ][0].__setitem__("quadrant", "④"),
        ),
        (
            "evidence relative-path traversal",
            lambda payload: cast(list[JsonObject], payload["evidence_artifacts"])[0].__setitem__(
                "relative_path", "../outside.json"
            ),
        ),
        (
            "evidence byte digest mismatch",
            lambda payload: cast(list[JsonObject], payload["evidence_artifacts"])[0].__setitem__(
                "digest", _digest(b"wrong retained bytes")
            ),
        ),
        (
            "evidence byte size mismatch",
            lambda payload: cast(list[JsonObject], payload["evidence_artifacts"])[0].__setitem__(
                "size_bytes", 1
            ),
        ),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_committer_rejects_every_unfrozen_or_invalid_artifact_closure(
    defect: str, mutate: Callable[[JsonObject], None]
) -> None:
    surface = _surface()
    with completed._checkpointing_scenario() as scenario:
        completed._complete(scenario.database_url, scenario.checkpoint)
        artifact_input = _assembly_input(scenario.expected_envelope)
        mutate(artifact_input)
        _rejected_record(surface, scenario.database_url, artifact_input)
        with read_fixture._role_connection(scenario.database_url, _API) as api:
            assert surface.get_m1_artifact_assembly_bundle(api, read_fixture.RUN_ID) is None, defect


def test_database_roles_make_the_bundle_a_committer_write_and_closed_api_read_boundary() -> None:
    _surface()
    with read_fixture._isolated_database(cast(object, storage)) as database_url:
        with psycopg.connect(database_url) as bootstrap:
            security_barrier = bootstrap.execute(
                "SELECT reloptions FROM pg_catalog.pg_class "
                "WHERE oid = pg_catalog.to_regclass(%s)",
                (_API_VIEW,),
            ).fetchone()
            assert security_barrier is not None, "T458 must create the closed API bundle view"
            assert "security_barrier=true" in cast(list[str], security_barrier[0])

            assert bootstrap.execute(
                "SELECT pg_catalog.has_function_privilege(%s, %s, 'EXECUTE')",
                (_COMMITTER, _WRITE_FUNCTION),
            ).fetchone() == (True,)
            for role in _NON_COMMITTER_ROLES:
                assert bootstrap.execute(
                    "SELECT pg_catalog.has_function_privilege(%s, %s, 'EXECUTE')",
                    (role, _WRITE_FUNCTION),
                ).fetchone() == (False,), role
                assert bootstrap.execute(
                    "SELECT pg_catalog.has_table_privilege(%s, %s, 'SELECT')",
                    (role, _ASSEMBLY_TABLE),
                ).fetchone() == (False,), role

            assert bootstrap.execute(
                "SELECT pg_catalog.has_table_privilege(%s, %s, 'SELECT')",
                (_API, _API_VIEW),
            ).fetchone() == (True,)
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert bootstrap.execute(
                    "SELECT pg_catalog.has_table_privilege(%s, %s, %s)",
                    (_COMMITTER, _ASSEMBLY_TABLE, privilege),
                ).fetchone() == (False,), privilege

            for role in _NO_PRODUCER_OR_EVALUATOR_ROLES:
                assert bootstrap.execute("SELECT pg_catalog.to_regrole(%s)", (role,)).fetchone() == (
                    None,
                ), role
