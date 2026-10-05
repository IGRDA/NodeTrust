"""RED contracts for the storage-owned ``nodetrust_api`` read port (T297/T353)."""

from __future__ import annotations

import importlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from types import ModuleType
from typing import Protocol, cast
from uuid import UUID

import pytest

_API_ROLE = "nodetrust_api"
_SECRET_DSN = "postgresql://api_login:do-not-disclose@private-db.internal:5432/nodetrust"
_SECRET_PARTS = (
    _SECRET_DSN,
    "api_login",
    "do-not-disclose",
    "private-db.internal",
)
_API_READ_VIEWS = (
    "public.api_absence_observations",
    "public.api_citation_chain_index",
    "public.api_fact_versions",
    "public.api_citation_paths",
    "public.api_completed_run_envelopes",
    "public.api_entity_source_coverage",
    "public.api_eligible_sources",
    "public.api_entity_run_coverage",
    "public.api_m1_artifact_assembly_bundles",
    "public.api_run_status",
)
_DIRECT_RELATIONS = (
    "public.absence_observations",
    "public.claims",
    "public.decisions",
    "public.document_versions",
    "public.evidence_spans",
    "public.fact_evidence",
    "public.fact_versions",
    "public.facts",
    "public.outbox_events",
    "public.recovery_checkpoints",
    "public.research_runs",
    "public.sources",
)
_WRITE_PRIVILEGES = ("INSERT", "UPDATE", "DELETE", "TRUNCATE")
_WRITE_FUNCTIONS = (
    "public.commit_claimset(jsonb)",
    "public.retire_fact(uuid,jsonb)",
    "public.resolve_entity(uuid,uuid,jsonb)",
    "public.record_follow_up(jsonb,jsonb)",
    "public.mark_projected(bigint)",
)
_RUN_STATUS_FIELDS = {
    "run_id",
    "state",
    "started_at",
    "completed_at",
    "checkpoint_id",
    "verification_state",
}
_CITATION_CONTENT_FIELDS = {
    "evidence_id",
    "document_version_id",
    "blob_ref",
    "content_digest",
    "media_type",
    "charset",
}


class _ExecutionResult(Protocol):
    def fetchone(self) -> object | None: ...

    def fetchall(self) -> Sequence[object]: ...


class _ConnectionLike(Protocol):
    def execute(
        self,
        query: object,
        params: object = None,
    ) -> _ExecutionResult: ...


class _ApiReadPort(Protocol):
    def verify_ready(self) -> None: ...

    def get_profile(
        self,
        entity_id: UUID,
        *,
        valid_at: date,
        recorded_at: datetime,
    ) -> object: ...

    def get_delta(
        self,
        entity_id: UUID,
        *,
        start: datetime,
        end: datetime,
        temporal_view: str,
    ) -> object: ...

    def get_latest_fact_version(self, fact_id: UUID) -> int | None: ...

    def get_citation_chain(
        self,
        fact_id: UUID,
        *,
        version_no: int,
    ) -> object | None: ...

    def get_citation_content(
        self,
        fact_id: UUID,
        *,
        version_no: int,
        evidence_id: UUID,
    ) -> object | None: ...

    def get_fact_run_status(
        self,
        fact_id: UUID,
        *,
        version_no: int,
    ) -> object | None: ...

    def get_completed_run_envelope(self, run_id: UUID) -> object | None: ...

    def get_m1_artifact_assembly_bundle(self, run_id: UUID) -> object | None: ...

    def get_completed_citation_chain(
        self,
        citation_chain_id: UUID,
    ) -> object | None: ...

    def list_completed_fact_citations(
        self,
        *,
        as_of: datetime,
        temporal_view: str,
    ) -> tuple[object, ...]: ...


class _FactRunStatusRead(Protocol):
    def __call__(
        self,
        fact_id: UUID,
        *,
        version_no: int,
    ) -> object | None: ...


class _CitationContentRead(Protocol):
    def __call__(
        self,
        fact_id: UUID,
        *,
        version_no: int,
        evidence_id: UUID,
    ) -> object | None: ...


class _M1ArtifactAssemblyBundleRead(Protocol):
    def __call__(self, run_id: UUID) -> object | None: ...


class _CompletedCitationChainRead(Protocol):
    def __call__(self, citation_chain_id: UUID) -> object | None: ...


class _RunStatusLike(Protocol):
    @property
    def run_id(self) -> object: ...

    @property
    def state(self) -> object: ...

    @property
    def started_at(self) -> object: ...

    @property
    def completed_at(self) -> object: ...

    @property
    def checkpoint_id(self) -> object: ...

    @property
    def verification_state(self) -> object: ...


class _CitationContentLike(Protocol):
    @property
    def evidence_id(self) -> object: ...

    @property
    def document_version_id(self) -> object: ...

    @property
    def blob_ref(self) -> object: ...

    @property
    def content_digest(self) -> object: ...

    @property
    def media_type(self) -> object: ...

    @property
    def charset(self) -> object: ...


_Factory = Callable[..., _ApiReadPort]


@dataclass(frozen=True, slots=True)
class _Result:
    one: object | None = None
    many: tuple[object, ...] = ()

    def fetchone(self) -> object | None:
        return self.one

    def fetchall(self) -> Sequence[object]:
        return self.many


@dataclass(slots=True)
class _Connection:
    server_version_num: object = 170_006
    current_user: object = _API_ROLE
    session_user: object = _API_ROLE
    latest_version: int | None = 4
    fact_run_status: tuple[object, ...] | None = None
    citation_content: tuple[object, ...] | None = None
    table_overrides: dict[tuple[str, str], bool] = field(default_factory=dict)
    function_overrides: dict[str, bool] = field(default_factory=dict)
    database_overrides: dict[str, bool] = field(default_factory=dict)
    statements: list[tuple[str, object]] = field(default_factory=list)
    table_checks: list[tuple[str, str]] = field(default_factory=list)
    function_checks: list[str] = field(default_factory=list)
    database_checks: list[str] = field(default_factory=list)
    commits: int = 0
    rollbacks: int = 0
    closed: bool = False

    def _identity_row(self, sql: str) -> tuple[object, ...]:
        fields: list[tuple[int, object]] = []
        if "server_version_num" in sql:
            fields.append((sql.index("server_version_num"), self.server_version_num))
        if "current_user" in sql:
            fields.append((sql.index("current_user"), self.current_user))
        if "session_user" in sql:
            fields.append((sql.index("session_user"), self.session_user))
        return tuple(value for _, value in sorted(fields, key=lambda item: item[0]))

    @staticmethod
    def _parameters(params: object) -> tuple[object, ...]:
        if isinstance(params, tuple):
            return params
        if isinstance(params, list):
            return tuple(params)
        return ()

    def execute(self, query: object, params: object = None) -> _Result:
        sql = " ".join(str(query).split()).lower()
        bound = self._parameters(params)
        self.statements.append((sql, params))

        if (
            "server_version_num" in sql
            or ("current_user" in sql and "has_" not in sql)
            or ("session_user" in sql and "has_database_privilege" not in sql)
        ):
            return _Result(one=self._identity_row(sql))

        if "has_table_privilege" in sql:
            relation, privilege = str(bound[-2]), str(bound[-1]).upper()
            self.table_checks.append((relation, privilege))
            default = relation in _API_READ_VIEWS and privilege == "SELECT"
            return _Result(one=(self.table_overrides.get((relation, privilege), default),))

        if "has_function_privilege" in sql:
            signature = str(bound[-2])
            self.function_checks.append(signature)
            return _Result(one=(self.function_overrides.get(signature, False),))

        if "has_database_privilege" in sql:
            privilege = str(bound[-1]).upper()
            self.database_checks.append(privilege)
            return _Result(one=(self.database_overrides.get(privilege, False),))

        if "public.api_fact_versions" in sql and "public.api_run_status" in sql:
            return _Result(one=self.fact_run_status)

        if "public.api_citation_paths" in sql and "media_type" in sql:
            return _Result(one=self.citation_content)

        if "public.api_fact_versions" in sql and "version_no" in sql:
            return _Result(one=(self.latest_version,))

        raise AssertionError(f"unexpected database statement: {sql}")

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closed = True


@dataclass(slots=True)
class _Connector:
    connection: _Connection
    fail: bool = False
    calls: list[tuple[str, dict[str, object]]] = field(default_factory=list)

    def __call__(self, dsn: str, **kwargs: object) -> _Connection:
        self.calls.append((dsn, dict(kwargs)))
        if self.fail:
            raise RuntimeError(f"driver could not connect to {dsn}")
        return self.connection


@dataclass(frozen=True, slots=True)
class _ImmutableRead:
    kind: str


@dataclass(slots=True)
class _ReaderSpies:
    profile: object = _ImmutableRead("profile")
    delta: object = _ImmutableRead("delta")
    citation: object | None = _ImmutableRead("citation")
    run_status: object | None = _ImmutableRead("run-status")
    envelope: object | None = _ImmutableRead("envelope")
    artifact_assembly_bundle: object | None = _ImmutableRead("artifact-assembly-bundle")
    completed_citation_chain: object | None = _ImmutableRead("completed-citation-chain")
    calls: list[tuple[object, ...]] = field(default_factory=list)
    failure: Exception | None = None

    def _raise_if_needed(self) -> None:
        if self.failure is not None:
            raise self.failure

    def get_profile(
        self,
        connection: object,
        entity_id: UUID,
        *,
        valid_at: date,
        recorded_at: datetime,
    ) -> object:
        self._raise_if_needed()
        self.calls.append(("profile", connection, entity_id, valid_at, recorded_at))
        return self.profile

    def get_delta(
        self,
        connection: object,
        entity_id: UUID,
        *,
        start: datetime,
        end: datetime,
        temporal_view: str,
    ) -> object:
        self._raise_if_needed()
        self.calls.append(("delta", connection, entity_id, start, end, temporal_view))
        return self.delta

    def get_citation_chain(
        self,
        connection: object,
        fact_id: UUID,
        *,
        version_no: int,
    ) -> object | None:
        self._raise_if_needed()
        self.calls.append(("citation", connection, fact_id, version_no))
        return self.citation

    def get_fact_run_status(
        self,
        connection: object,
        fact_id: UUID,
        *,
        version_no: int,
    ) -> object | None:
        self._raise_if_needed()
        self.calls.append(("run-status", connection, fact_id, version_no))
        return self.run_status

    def get_completed_run_envelope(
        self,
        connection: object,
        run_id: UUID,
    ) -> object | None:
        self._raise_if_needed()
        self.calls.append(("envelope", connection, run_id))
        return self.envelope

    def get_m1_artifact_assembly_bundle(
        self,
        connection: object,
        run_id: UUID,
    ) -> object | None:
        self._raise_if_needed()
        self.calls.append(("artifact-assembly-bundle", connection, run_id))
        return self.artifact_assembly_bundle

    def get_completed_citation_chain(
        self,
        connection: object,
        citation_chain_id: UUID,
    ) -> object | None:
        self._raise_if_needed()
        self.calls.append(("completed-citation-chain", connection, citation_chain_id))
        return self.completed_citation_chain


def _storage_package() -> ModuleType:
    return importlib.import_module("nodetrust_storage")


def _factory() -> _Factory:
    candidate = getattr(_storage_package(), "create_api_read_port", None)
    assert callable(candidate), (
        "nodetrust_storage must publicly export the lazy create_api_read_port factory"
    )
    return cast(_Factory, candidate)


def _port(connection: _Connection | None = None) -> tuple[_ApiReadPort, _Connector]:
    connector = _Connector(connection or _Connection())
    return _factory()(_SECRET_DSN, connector=connector), connector


def _fact_run_status_operation(port: _ApiReadPort) -> _FactRunStatusRead:
    candidate = getattr(port, "get_fact_run_status", None)
    assert callable(candidate), (
        "the API read port must expose the closed get_fact_run_status operation"
    )
    return cast(_FactRunStatusRead, candidate)


def _citation_content_operation(port: _ApiReadPort) -> _CitationContentRead:
    candidate = getattr(port, "get_citation_content", None)
    assert callable(candidate), (
        "the API read port must expose the closed get_citation_content operation"
    )
    return cast(_CitationContentRead, candidate)


def _m1_artifact_assembly_bundle_operation(
    port: _ApiReadPort,
) -> _M1ArtifactAssemblyBundleRead:
    candidate = getattr(port, "get_m1_artifact_assembly_bundle", None)
    assert callable(candidate), (
        "the API read port must expose the closed "
        "get_m1_artifact_assembly_bundle completed-run operation"
    )
    return cast(_M1ArtifactAssemblyBundleRead, candidate)


def _completed_citation_chain_operation(
    port: _ApiReadPort,
) -> _CompletedCitationChainRead:
    candidate = getattr(port, "get_completed_citation_chain", None)
    assert callable(candidate), (
        "the API read port must expose the closed "
        "get_completed_citation_chain operation"
    )
    return cast(_CompletedCitationChainRead, candidate)


def _patch_immutable_readers(
    monkeypatch: pytest.MonkeyPatch,
    spies: _ReaderSpies,
) -> None:
    adapter = importlib.import_module("nodetrust_storage.api_port")
    readers = importlib.import_module("nodetrust_storage.read_models")
    replacements = {
        "get_profile": spies.get_profile,
        "get_delta": spies.get_delta,
        "get_citation_chain": spies.get_citation_chain,
        "get_fact_run_status": spies.get_fact_run_status,
        "get_completed_run_envelope": spies.get_completed_run_envelope,
        "get_m1_artifact_assembly_bundle": spies.get_m1_artifact_assembly_bundle,
        "get_completed_citation_chain": spies.get_completed_citation_chain,
    }
    originals: dict[str, object] = {}
    for name in replacements:
        candidate = getattr(readers, name, None)
        assert callable(candidate), (
            f"nodetrust_storage.read_models must provide the immutable {name} reader"
        )
        originals[name] = candidate

    # Support either module-qualified delegation or a private imported alias while
    # still requiring delegation to these accepted immutable readers.
    for attribute, value in tuple(vars(adapter).items()):
        for name, original in originals.items():
            if value is original:
                monkeypatch.setattr(adapter, attribute, replacements[name])
    for name, replacement in replacements.items():
        monkeypatch.setattr(readers, name, replacement)


def _assert_secret_free(value: object) -> None:
    rendered = str(value)
    for secret in _SECRET_PARTS:
        assert secret not in rendered


def test_api_read_factory_is_lazy_dsn_owned_and_has_no_sql_escape_hatch() -> None:
    port, connector = _port()

    assert connector.calls == []
    _assert_secret_free(repr(port))
    assert connector.calls == []

    expected_operations = {
        "verify_ready",
        "get_profile",
        "get_delta",
        "get_latest_fact_version",
        "get_citation_chain",
        "get_fact_run_status",
        "get_completed_run_envelope",
        "get_m1_artifact_assembly_bundle",
        "get_completed_citation_chain",
        "list_completed_fact_citations",
    }
    public_operations = {
        name for name in dir(port) if not name.startswith("_") and callable(getattr(port, name))
    }
    assert expected_operations <= public_operations
    assert public_operations <= expected_operations | {"close", "get_citation_content"}
    for escape_hatch in (
        "connection",
        "connect",
        "cursor",
        "database_url",
        "dsn",
        "execute",
        "query",
        "raw_connection",
        "sql",
    ):
        assert not hasattr(port, escape_hatch)
    for expanded_capability in (
        "get_artifact",
        "get_artifacts",
        "get_evaluation",
        "get_evaluation_records",
        "get_evaluator",
        "get_producer",
        "get_committer",
        "get_citation",
        "get_citations",
        "get_fact_citations",
        "list_citation_chains",
        "list_citation_content",
        "list_citations",
        "list_fact_citations",
        "list_m1_artifact_assembly_bundles",
        "record_m1_artifact_assembly_input",
        "write_m1_artifact_assembly_bundle",
    ):
        assert not hasattr(port, expanded_capability)
    port.verify_ready()
    assert connector.calls == [(_SECRET_DSN, {})]
    _assert_secret_free(repr(port))


def test_readiness_requires_postgresql_17_and_the_authenticated_api_role() -> None:
    invalid_identities = (
        _Connection(server_version_num=160_999),
        _Connection(server_version_num=180_000),
        _Connection(current_user="nodetrust_owner"),
        _Connection(session_user="nodetrust_owner"),
    )

    for connection in invalid_identities:
        port, _ = _port(connection)
        with pytest.raises(RuntimeError) as caught:
            port.verify_ready()
        _assert_secret_free(caught.value)
        assert connection.rollbacks == 1
        assert connection.closed is True


def test_readiness_probes_the_exact_api_read_capability_boundary() -> None:
    connection = _Connection()
    port, _ = _port(connection)

    port.verify_ready()

    identity_probe = " ".join(sql for sql, _ in connection.statements)
    assert "server_version_num" in identity_probe
    assert "current_user" in identity_probe
    assert "session_user" in identity_probe

    expected_table_checks = {
        *((relation, "SELECT") for relation in _API_READ_VIEWS),
        *((relation, privilege) for relation in _API_READ_VIEWS for privilege in _WRITE_PRIVILEGES),
        *(
            (relation, privilege)
            for relation in _DIRECT_RELATIONS
            for privilege in ("SELECT", *_WRITE_PRIVILEGES)
        ),
    }
    assert set(connection.table_checks) == expected_table_checks
    assert set(connection.function_checks) == set(_WRITE_FUNCTIONS)
    assert set(connection.database_checks) == {"CREATE", "TEMP"}


def test_readiness_rejects_missing_or_excess_database_capabilities() -> None:
    violations = (
        _Connection(table_overrides={("public.api_fact_versions", "SELECT"): False}),
        _Connection(
            table_overrides={
                ("public.api_m1_artifact_assembly_bundles", "SELECT"): False
            }
        ),
        _Connection(table_overrides={("public.api_citation_paths", "INSERT"): True}),
        _Connection(table_overrides={("public.facts", "SELECT"): True}),
        _Connection(function_overrides={"public.commit_claimset(jsonb)": True}),
        _Connection(database_overrides={"TEMP": True}),
    )

    for connection in violations:
        port, _ = _port(connection)
        with pytest.raises(RuntimeError) as caught:
            port.verify_ready()
        _assert_secret_free(caught.value)
        assert connection.closed is True


def test_high_level_reads_delegate_to_the_accepted_immutable_readers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _Connection(latest_version=7)
    port, _ = _port(connection)
    spies = _ReaderSpies()
    _patch_immutable_readers(monkeypatch, spies)
    entity_id = UUID("10000000-0000-4000-8000-000000000001")
    fact_id = UUID("20000000-0000-4000-8000-000000000002")
    run_id = UUID("30000000-0000-4000-8000-000000000003")
    citation_chain_id = UUID("31000000-0000-4000-8000-000000000003")
    valid_at = date(2026, 9, 8)
    recorded_at = datetime(2026, 9, 8, 10, tzinfo=UTC)
    start = datetime(2026, 9, 1, tzinfo=UTC)
    end = datetime(2026, 9, 8, tzinfo=UTC)

    port.verify_ready()
    assert port.get_profile(entity_id, valid_at=valid_at, recorded_at=recorded_at) is spies.profile
    assert (
        port.get_delta(
            entity_id,
            start=start,
            end=end,
            temporal_view="belief",
        )
        is spies.delta
    )
    assert port.get_latest_fact_version(fact_id) == 7
    assert port.get_citation_chain(fact_id, version_no=7) is spies.citation
    assert _fact_run_status_operation(port)(fact_id, version_no=7) is spies.run_status
    assert port.get_completed_run_envelope(run_id) is spies.envelope
    assert _m1_artifact_assembly_bundle_operation(port)(run_id) is (
        spies.artifact_assembly_bundle
    )
    assert _completed_citation_chain_operation(port)(citation_chain_id) is (
        spies.completed_citation_chain
    )

    assert spies.calls == [
        ("profile", connection, entity_id, valid_at, recorded_at),
        ("delta", connection, entity_id, start, end, "belief"),
        ("citation", connection, fact_id, 7),
        ("run-status", connection, fact_id, 7),
        ("envelope", connection, run_id),
        ("artifact-assembly-bundle", connection, run_id),
        ("completed-citation-chain", connection, citation_chain_id),
    ]


def test_optional_completed_reads_preserve_explicit_absence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _Connection(latest_version=None)
    port, _ = _port(connection)
    spies = _ReaderSpies(
        citation=None,
        run_status=None,
        envelope=None,
        artifact_assembly_bundle=None,
        completed_citation_chain=None,
    )
    _patch_immutable_readers(monkeypatch, spies)
    fact_id = UUID("40000000-0000-4000-8000-000000000004")
    run_id = UUID("50000000-0000-4000-8000-000000000005")
    citation_chain_id = UUID("51000000-0000-4000-8000-000000000005")

    port.verify_ready()
    assert port.get_latest_fact_version(fact_id) is None
    assert port.get_citation_chain(fact_id, version_no=1) is None
    assert _fact_run_status_operation(port)(fact_id, version_no=1) is None
    assert port.get_completed_run_envelope(run_id) is None
    assert _m1_artifact_assembly_bundle_operation(port)(run_id) is None
    assert _completed_citation_chain_operation(port)(citation_chain_id) is None


def test_fact_run_status_distinguishes_checkpointing_from_missing_completed_lineage() -> None:
    fact_id = UUID("81000000-0000-4000-8000-000000000008")
    run_id = UUID("82000000-0000-4000-8000-000000000008")
    checkpoint_id = UUID("83000000-0000-4000-8000-000000000008")
    started_at = datetime(2026, 9, 8, 9, tzinfo=UTC)
    connection = _Connection(
        fact_run_status=(
            run_id,
            "checkpointing",
            started_at,
            None,
            checkpoint_id,
            "pending",
        )
    )
    port, _ = _port(connection)

    port.verify_ready()
    before = len(connection.statements)
    status = _fact_run_status_operation(port)(fact_id, version_no=3)
    operation_statements = connection.statements[before:]

    assert status is not None
    status_type = getattr(_storage_package(), "RunStatusRecord", None)
    assert isinstance(status_type, type), (
        "nodetrust_storage must publicly export the immutable RunStatusRecord"
    )
    assert isinstance(status, status_type)
    assert set(getattr(status_type, "__annotations__", {})) == _RUN_STATUS_FIELDS
    record = cast(_RunStatusLike, status)
    assert record.run_id == run_id
    assert record.state == "checkpointing"
    assert record.started_at == started_at
    assert record.completed_at is None
    assert record.checkpoint_id == checkpoint_id
    assert record.verification_state == "pending"
    with pytest.raises((AttributeError, TypeError, ValueError)):
        setattr(record, "state", "completed")

    assert len(operation_statements) == 1
    sql, params = operation_statements[0]
    assert "public.api_fact_versions" in sql
    assert "public.api_run_status" in sql
    assert "status" in sql and "accepted" in sql
    for field_name in _RUN_STATUS_FIELDS:
        assert field_name in sql
    assert str(fact_id) not in sql
    assert params == (fact_id, 3)
    for relation in _DIRECT_RELATIONS:
        assert relation not in sql


def test_fact_run_status_preserves_absence_and_rejects_invalid_versions() -> None:
    fact_id = UUID("84000000-0000-4000-8000-000000000008")
    connection = _Connection(fact_run_status=None)
    port, _ = _port(connection)

    port.verify_ready()
    before = len(connection.statements)
    operation = _fact_run_status_operation(port)
    assert operation(fact_id, version_no=1) is None
    sql, params = connection.statements[before]
    assert "public.api_fact_versions" in sql
    assert "public.api_run_status" in sql
    assert params == (fact_id, 1)

    before_invalid = len(connection.statements)
    for invalid_version in (0, -1):
        with pytest.raises(ValueError, match="version_no"):
            operation(fact_id, version_no=invalid_version)
    assert connection.statements[before_invalid:] == []


def test_latest_fact_version_is_an_accepted_parameterized_read() -> None:
    connection = _Connection(latest_version=11)
    port, _ = _port(connection)
    fact_id = UUID("60000000-0000-4000-8000-000000000006")

    port.verify_ready()
    before = len(connection.statements)
    assert port.get_latest_fact_version(fact_id) == 11
    operation_statements = connection.statements[before:]

    assert len(operation_statements) == 1
    sql, params = operation_statements[0]
    assert "public.api_fact_versions" in sql
    assert "status" in sql and "accepted" in sql
    assert "version_no" in sql
    assert str(fact_id) not in sql
    assert params == (fact_id,)


def test_db_002_citation_content_is_a_closed_immutable_exact_path_read() -> None:
    fact_id = UUID("86000000-0000-4000-8000-000000000008")
    evidence_id = UUID("87000000-0000-4000-8000-000000000008")
    document_version_id = UUID("88000000-0000-4000-8000-000000000008")
    digest_hex = "8" * 64
    connection = _Connection(
        citation_content=(
            evidence_id,
            document_version_id,
            f"blob:sha256:{digest_hex}",
            f"sha256:{digest_hex}",
            "text/html",
            "utf-8",
        )
    )
    port, _ = _port(connection)

    for broad_content_capability in (
        "get_blob",
        "get_document",
        "get_document_content",
        "get_document_version",
        "list_documents",
        "read_blob",
    ):
        assert not hasattr(port, broad_content_capability)

    port.verify_ready()
    before = len(connection.statements)
    record = _citation_content_operation(port)(
        fact_id,
        version_no=3,
        evidence_id=evidence_id,
    )
    operation_statements = connection.statements[before:]

    assert record is not None
    record_type = getattr(_storage_package(), "CitationContentRecord", None)
    assert isinstance(record_type, type), (
        "nodetrust_storage must publicly export the immutable CitationContentRecord"
    )
    assert isinstance(record, record_type)
    assert set(getattr(record_type, "__annotations__", {})) == _CITATION_CONTENT_FIELDS
    content = cast(_CitationContentLike, record)
    assert content.evidence_id == evidence_id
    assert content.document_version_id == document_version_id
    assert content.blob_ref == f"blob:sha256:{digest_hex}"
    assert content.content_digest == f"sha256:{digest_hex}"
    assert content.media_type == "text/html"
    assert content.charset == "utf-8"
    with pytest.raises((AttributeError, TypeError, ValueError)):
        setattr(content, "blob_ref", f"blob:sha256:{'0' * 64}")

    assert len(operation_statements) == 1
    sql, params = operation_statements[0]
    assert "public.api_citation_paths" in sql
    for field_name in _CITATION_CONTENT_FIELDS:
        assert field_name in sql
    assert str(fact_id) not in sql
    assert str(evidence_id) not in sql
    assert params == (fact_id, 3, evidence_id)
    for relation in _DIRECT_RELATIONS:
        assert relation not in sql


def test_db_002_citation_content_preserves_absence_and_rejects_invalid_versions() -> None:
    fact_id = UUID("89000000-0000-4000-8000-000000000008")
    evidence_id = UUID("8a000000-0000-4000-8000-000000000008")
    connection = _Connection(citation_content=None)
    port, _ = _port(connection)

    port.verify_ready()
    operation = _citation_content_operation(port)
    before = len(connection.statements)
    assert operation(fact_id, version_no=1, evidence_id=evidence_id) is None
    sql, params = connection.statements[before]
    assert "public.api_citation_paths" in sql
    assert params == (fact_id, 1, evidence_id)

    before_invalid = len(connection.statements)
    for invalid_version in (0, -1):
        with pytest.raises(ValueError, match="version_no"):
            operation(
                fact_id,
                version_no=invalid_version,
                evidence_id=evidence_id,
            )
    assert connection.statements[before_invalid:] == []


def test_db_002_citation_content_reader_failures_never_disclose_the_dsn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = importlib.import_module("nodetrust_storage.api_port")
    readers = importlib.import_module("nodetrust_storage.read_models")
    original = getattr(readers, "get_citation_content", None)
    assert callable(original), (
        "nodetrust_storage.read_models must provide the immutable get_citation_content reader"
    )

    def fail_with_driver_detail(*args: object, **kwargs: object) -> object:
        del args, kwargs
        raise RuntimeError(f"driver operation failed for {_SECRET_DSN}")

    for attribute, value in tuple(vars(adapter).items()):
        if value is original:
            monkeypatch.setattr(adapter, attribute, fail_with_driver_detail)
    monkeypatch.setattr(readers, "get_citation_content", fail_with_driver_detail)

    port, _ = _port()
    port.verify_ready()
    with pytest.raises(RuntimeError) as caught:
        _citation_content_operation(port)(
            UUID("8b000000-0000-4000-8000-000000000008"),
            version_no=1,
            evidence_id=UUID("8c000000-0000-4000-8000-000000000008"),
        )
    _assert_secret_free(caught.value)


def test_connection_and_reader_failures_never_disclose_the_dsn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failed_connector = _Connector(_Connection(), fail=True)
    failed_port = _factory()(_SECRET_DSN, connector=failed_connector)

    with pytest.raises(RuntimeError) as connection_failure:
        failed_port.verify_ready()
    _assert_secret_free(connection_failure.value)
    _assert_secret_free(repr(failed_port))

    connection = _Connection()
    port, _ = _port(connection)
    spies = _ReaderSpies(failure=RuntimeError(f"driver operation failed for {_SECRET_DSN}"))
    _patch_immutable_readers(monkeypatch, spies)
    port.verify_ready()

    with pytest.raises(RuntimeError) as reader_failure:
        port.get_profile(
            UUID("70000000-0000-4000-8000-000000000007"),
            valid_at=date(2026, 9, 8),
            recorded_at=datetime(2026, 9, 8, tzinfo=UTC),
        )
    _assert_secret_free(reader_failure.value)

    with pytest.raises(RuntimeError) as run_status_failure:
        _fact_run_status_operation(port)(
            UUID("85000000-0000-4000-8000-000000000008"),
            version_no=1,
        )
    _assert_secret_free(run_status_failure.value)

    assert connection.rollbacks >= 1
