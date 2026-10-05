"""T475 real PostgreSQL contract for CON-008 governed evidence deletion.

The destructive branch is intentionally opt-in: it creates an isolated database under
``NODETRUST_TEST_DATABASE_URL``, applies the production migrations, and exercises only
the public storage boundary plus the same SECURITY DEFINER function production uses.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol, cast
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

_TEST_DATABASE_ENV = "NODETRUST_TEST_DATABASE_URL"
_COMMITTER_ROLE = "nodetrust_committer"
_FUNCTION_SIGNATURE = "public.governed_delete_evidence(jsonb)"
_EVIDENCE_ID = UUID("a1000000-0000-4000-8000-000000000001")
_AUTHORITY: Mapping[str, object] = {
    "class": "binding_order",
    "reference": "ORDER-2026-09-09",
    "scope_category": "retained-source-content",
}


class _Result(Protocol):
    def fetchone(self) -> object | None: ...


class _Connection(Protocol):
    def execute(self, query: object, params: object = None) -> _Result: ...

    def close(self) -> None: ...


class _DeletionWorkflow(Protocol):
    def delete(
        self,
        evidence_id: UUID,
        authority: Mapping[str, object],
        replacement_evidence_ids: Sequence[UUID] = (),
    ) -> Mapping[str, object]: ...


_Factory = Callable[..., _DeletionWorkflow]


@dataclass(frozen=True, slots=True)
class _FakeResult:
    value: object

    def fetchone(self) -> object:
        return self.value


@dataclass(slots=True)
class _RecordingConnection:
    audit: Mapping[str, object]
    calls: list[tuple[str, object]] = field(default_factory=list)
    closed: bool = False

    def execute(self, query: object, params: object = None) -> _FakeResult:
        self.calls.append((str(query), params))
        return _FakeResult((self.audit,))

    def close(self) -> None:
        self.closed = True


@dataclass(slots=True)
class _Connector:
    connection: _RecordingConnection
    calls: list[tuple[str, dict[str, object]]] = field(default_factory=list)

    def __call__(self, dsn: str, **kwargs: object) -> _RecordingConnection:
        self.calls.append((dsn, dict(kwargs)))
        return self.connection


def _storage() -> ModuleType:
    return importlib.import_module("nodetrust_storage")


def _factory() -> _Factory:
    candidate = getattr(_storage(), "create_governed_evidence_deletion_workflow", None)
    assert callable(candidate), (
        "CON-008 requires public create_governed_evidence_deletion_workflow; "
        "callers must not compose a deletion transaction or direct DML"
    )
    return cast(_Factory, candidate)


def _audit() -> Mapping[str, object]:
    return {
        "schema_version": "1.0.0",
        "deletion_audit_id": "a3000000-0000-4000-8000-000000000003",
        "status": "completed",
        "authority": _AUTHORITY,
        "authority_validated_at": "2026-09-09T12:00:00Z",
        "requested_at": "2026-09-09T12:00:00Z",
        "completed_at": "2026-09-09T12:00:01Z",
        "dependency_set": {
            "live_store_count": 1,
            "cache_count": 0,
            "recording_count": 0,
            "recovery_copy_count": 1,
        },
        "dependency_digest": "sha256:" + "a" * 64,
        "affected_fact_ids": ["a4000000-0000-4000-8000-000000000004"],
        "replacement_evidence_ids": ["a2000000-0000-4000-8000-000000000002"],
        "re_decisions": [
            {
                "fact_id": "a4000000-0000-4000-8000-000000000004",
                "decision_id": "a5000000-0000-4000-8000-000000000005",
                "outcome": "replacement_supported",
            }
        ],
        "closed_beliefs": [],
        "audit_manifest_digest": "sha256:" + "b" * 64,
        "prohibited_content_absent": True,
        "invalidated_checkpoints": ["a6000000-0000-4000-8000-000000000006"],
        "clean_replacement_checkpoint": {
            "checkpoint_id": "a7000000-0000-4000-8000-000000000007",
            "verified_at": "2026-09-09T12:00:01Z",
            "status": "completed",
        },
        "policy_version": "deletion-v1",
        "operator_identity": "governed-deletion-worker",
    }


def test_ctr_027_workflow_is_closed_dsn_owned_and_calls_only_the_definer_function() -> None:
    connection = _RecordingConnection(audit=_audit())
    connector = _Connector(connection)
    workflow = _factory()("postgresql://test.invalid/nodetrust", connector=connector)

    result = workflow.delete(
        evidence_id=_EVIDENCE_ID,
        authority=_AUTHORITY,
        replacement_evidence_ids=(UUID("a2000000-0000-4000-8000-000000000002"),),
    )

    assert connector.calls == [("postgresql://test.invalid/nodetrust", {})]
    assert len(connection.calls) == 1
    statement, parameters = connection.calls[0]
    normalized_statement = " ".join(statement.split()).casefold()
    assert _FUNCTION_SIGNATURE in normalized_statement
    assert "%s" in normalized_statement
    assert str(_EVIDENCE_ID) not in normalized_statement
    assert isinstance(parameters, (tuple, list)) and len(parameters) == 1
    request = parameters[0]
    if isinstance(request, str):
        request = json.loads(request)
    assert isinstance(request, Mapping)
    assert set(request) == {"authority", "evidence_id", "replacement_evidence_ids"}
    assert request["authority"] == _AUTHORITY
    assert request["evidence_id"] == str(_EVIDENCE_ID)
    assert request["replacement_evidence_ids"] == ["a2000000-0000-4000-8000-000000000002"]
    assert not {"dependencies", "fact_ids", "checkpoint_ids"} & set(request)

    assert isinstance(result, Mapping)
    assert result["status"] == "completed"
    assert result["prohibited_content_absent"] is True
    assert result["dependency_set"] == _audit()["dependency_set"]
    assert result["re_decisions"] == _audit()["re_decisions"]
    assert result["invalidated_checkpoints"] == _audit()["invalidated_checkpoints"]
    assert result["clean_replacement_checkpoint"] == _audit()[
        "clean_replacement_checkpoint"
    ]
    for prohibited_content in (
        "bytes",
        "quoted_text",
        "raw_content",
        "blob_ref",
        "content_digest",
        "locator",
        "embedding",
        "ciphertext",
    ):
        assert prohibited_content not in result
    with pytest.raises((AttributeError, TypeError)):
        cast(dict[str, object], result)["status"] = "content_deleted"


def _accepted_commit_fixture() -> object:
    """Reuse the established public-commit fixture; it performs no table DML."""

    fixture_path = Path(__file__).with_name("test_m1_commit_and_recovery.py")
    fixture_name = "nodetrust_t475_commit_fixture"
    specification = spec_from_file_location(fixture_name, fixture_path)
    assert specification is not None and specification.loader is not None
    module = module_from_spec(specification)
    sys.modules[fixture_name] = module
    specification.loader.exec_module(module)
    factory = getattr(module, "_accepted_batch", None)
    assert callable(factory), "T475 requires the existing accepted commit fixture"
    return factory("t475-governed-deletion")


def _commit_accepted_fact_and_evidence(database_url: str) -> tuple[UUID, UUID]:
    fixture = _accepted_commit_fixture()
    batch = getattr(fixture, "batch", None)
    evidence_id = getattr(fixture, "evidence_id", None)
    fact_id = getattr(fixture, "fact_id", None)
    assert isinstance(batch, dict)
    assert isinstance(evidence_id, str) and isinstance(fact_id, str)
    commit_claimset = getattr(_storage(), "commit_claimset", None)
    assert callable(commit_claimset), "storage must publicly export commit_claimset"

    with psycopg.connect(database_url) as connection:
        connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(_COMMITTER_ROLE)))
        commit_claimset(connection, batch)
        connection.commit()
    return UUID(evidence_id), UUID(fact_id)


@contextmanager
def _isolated_migrated_database() -> Iterator[str]:
    base_url = os.environ.get(_TEST_DATABASE_ENV, "").strip()
    if not base_url:
        pytest.skip(f"{_TEST_DATABASE_ENV} is required for real PostgreSQL T475 coverage")

    admin_url = make_conninfo(base_url, dbname="postgres")
    database_name = f"nodetrust_t475_{uuid4().hex}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))
    database_url = make_conninfo(base_url, dbname=database_name)
    try:
        with psycopg.connect(database_url, autocommit=True) as bootstrap:
            migrator = getattr(_storage(), "apply_migrations", None)
            assert callable(migrator), "storage must publicly expose the official migrator"
            migrator(bootstrap)
        yield database_url
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database_name)))


def test_real_postgres_grants_only_the_security_definer_deletion_path() -> None:
    with _isolated_migrated_database() as database_url:
        with psycopg.connect(database_url) as connection:
            function = connection.execute(
                """
                SELECT procedure.prosecdef,
                       has_function_privilege(%s, procedure.oid, 'EXECUTE'),
                       has_table_privilege(%s, 'public.evidence_spans', 'DELETE'),
                       has_table_privilege(%s, 'public.fact_evidence', 'DELETE')
                FROM pg_catalog.pg_proc AS procedure
                JOIN pg_catalog.pg_namespace AS namespace
                  ON namespace.oid = procedure.pronamespace
                WHERE namespace.nspname = 'public'
                  AND procedure.proname = 'governed_delete_evidence'
                  AND pg_catalog.pg_get_function_identity_arguments(procedure.oid) = 'jsonb'
                """,
                (_COMMITTER_ROLE, _COMMITTER_ROLE, _COMMITTER_ROLE),
            ).fetchone()

    assert function == (True, True, False, False), (
        "CON-008 permits only the SECURITY DEFINER function; the committer must not "
        "receive direct evidence or fact-evidence DELETE authority"
    )


def test_real_postgres_deletion_redecides_storage_dependencies_before_erasure() -> None:
    with _isolated_migrated_database() as database_url:
        evidence_id, fact_id = _commit_accepted_fact_and_evidence(database_url)
        workflow = _factory()(database_url, connector=psycopg.connect)

        with pytest.raises((TypeError, ValueError), match="closure|dependenc|caller"):
            cast(Any, workflow).delete(
                evidence_id=evidence_id,
                authority=_AUTHORITY,
                dependencies={"fact_ids": [str(fact_id)]},
            )

        with pytest.raises((PermissionError, ValueError, RuntimeError)):
            workflow.delete(
                evidence_id=evidence_id,
                authority={
                    "class": "preference",
                    "reference": "not-binding",
                    "scope_category": "retained-source-content",
                },
            )

        audit = workflow.delete(evidence_id=evidence_id, authority=_AUTHORITY)

        assert audit["status"] == "completed"
        assert audit["prohibited_content_absent"] is True
        dependency_set = audit["dependency_set"]
        assert isinstance(dependency_set, Mapping)
        assert set(dependency_set) == {
            "live_store_count",
            "cache_count",
            "recording_count",
            "recovery_copy_count",
        }
        live_store_count = dependency_set["live_store_count"]
        assert isinstance(live_store_count, int) and live_store_count >= 1
        assert audit["affected_fact_ids"] == [str(fact_id)]
        re_decisions = audit["re_decisions"]
        assert isinstance(re_decisions, Sequence)
        assert all(isinstance(decision, Mapping) for decision in re_decisions)
        decisions = cast(Sequence[Mapping[str, object]], re_decisions)
        assert [decision["fact_id"] for decision in decisions] == [str(fact_id)]
        assert {decision["outcome"] for decision in decisions} <= {
            "replacement_supported",
            "closed_unsupported",
        }
        assert audit["invalidated_checkpoints"]
        clean_checkpoint = audit["clean_replacement_checkpoint"]
        assert isinstance(clean_checkpoint, Mapping)
        assert clean_checkpoint["status"] == "completed"

        citation_content = getattr(_storage(), "get_citation_content", None)
        assert callable(citation_content), (
            "the post-deletion access check must use the public storage read boundary"
        )
        with psycopg.connect(database_url) as connection:
            assert (
                citation_content(
                    connection,
                    fact_id,
                    version_no=1,
                    evidence_id=evidence_id,
                )
                is None
            )
            remaining_accepted_link = connection.execute(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM public.fact_versions AS version
                    JOIN public.fact_evidence AS support
                      ON support.fact_id = version.fact_id
                     AND support.version_no = version.version_no
                    WHERE support.evidence_id = %s
                      AND version.status = 'accepted'
                )
                """,
                (evidence_id,),
            ).fetchone()
        assert remaining_accepted_link == (False,)
