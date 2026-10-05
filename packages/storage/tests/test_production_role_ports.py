"""Contract tests for production PostgreSQL role ports.

DB-002 makes the authenticated PostgreSQL role the security boundary.  These
tests consequently exercise a connector-shaped test double: callers provide a
DSN, while the storage package owns connection construction, role/capability
probing, SQL, and redaction.
"""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError, dataclass, field
from datetime import UTC, datetime
from importlib import import_module
from typing import Protocol, cast
from uuid import UUID

import pytest

storage = import_module("nodetrust_storage")
_production_roles = import_module("nodetrust_storage.production_roles")

# Imported, not re-declared: these three literals used to be hand-typed here (and in
# test_deployed_database_identities.py, and test_compose_application_runtime.py), fully
# independent of `production_roles.py`'s own constants of the same name. Nothing forced
# them to stay in sync.
_PLANNER_ROLE = _production_roles._PLANNER_ROLE
_COMMITTER_ROLE = _production_roles._COMMITTER_ROLE
_PROJECTOR_ROLE = _production_roles._PROJECTOR_ROLE
_PASSWORD = "correct-horse-battery-staple"


class _Factory(Protocol):
    def __call__(
        self,
        dsn: str,
        *,
        connector: object = ...,
    ) -> object: ...


class _RolePort(Protocol):
    def probe(self) -> None: ...


class _PlannerPort(_RolePort, Protocol):
    def read_run_status(self, *, limit: int) -> object: ...

    def read_claim_status(self, *, limit: int) -> object: ...


class _CommitterPort(_RolePort, Protocol):
    def commit_claimset(self, commit_batch: object) -> object: ...

    def retire_fact(self, fact_id: UUID, evidence: object) -> object: ...

    def resolve_entity(
        self,
        left_id: UUID,
        right_id: UUID,
        decision: object,
    ) -> object: ...

    def record_follow_up(self, decision: object, task: object) -> object: ...


class _ProjectorPort(_RolePort, Protocol):
    def read_outbox(
        self,
        *,
        after_event_id: int,
        limit: int,
        include_projected: bool = False,
    ) -> object: ...

    def mark_projected(self, event_id: int) -> None: ...


class _Row:
    """Small tuple-and-name compatible row for a DB-API-style fake."""

    def __init__(self, ordered: tuple[object, ...], **named: object) -> None:
        self._ordered = ordered
        self._named = named

    def __getitem__(self, key: object) -> object:
        if isinstance(key, int):
            return self._ordered[key]
        if isinstance(key, str):
            return self._named[key]
        raise TypeError(f"unsupported row key: {type(key).__name__}")

    def get(self, key: str, default: object = None) -> object:
        return self._named.get(key, default)

    def keys(self) -> object:
        return self._named.keys()

    def items(self) -> object:
        return self._named.items()

    def __iter__(self) -> object:
        return iter(self._ordered)


class _Result:
    def __init__(self, rows: list[_Row]) -> None:
        self._rows = rows

    def fetchone(self) -> _Row | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[_Row]:
        return list(self._rows)

    def __iter__(self) -> object:
        return iter(self._rows)


@dataclass
class _DatabaseProfile:
    current_user: str
    server_version_num: int = 170_006
    table_privileges: dict[tuple[str, str], bool] = field(default_factory=dict)
    function_privileges: dict[str, bool] = field(default_factory=dict)
    database_privileges: dict[str, bool] = field(default_factory=dict)
    rls: dict[str, tuple[bool, bool]] = field(default_factory=dict)
    safe_views: dict[str, bool] = field(default_factory=dict)


@dataclass(frozen=True)
class _Statement:
    sql: str
    params: object


class _FakeConnection:
    def __init__(
        self,
        profile: _DatabaseProfile,
        statements: list[_Statement],
    ) -> None:
        self._profile = profile
        self._statements = statements

    def __enter__(self) -> _FakeConnection:
        return self

    def __exit__(self, *_error: object) -> None:
        return None

    def close(self) -> None:
        return None

    def execute(self, query: object, params: object = None) -> _Result:
        sql = " ".join(str(query).split())
        normalized = sql.casefold()
        self._statements.append(_Statement(sql=sql, params=params))

        if "planner_run_status" in normalized and "has_table_privilege" not in normalized:
            return _Result(
                [
                    _Row(
                        ("00000000-0000-0000-0000-000000000101", "running"),
                        run_id="00000000-0000-0000-0000-000000000101",
                        state="running",
                    )
                ]
            )
        if "planner_claim_status" in normalized and "has_table_privilege" not in normalized:
            return _Result(
                [
                    _Row(
                        ("00000000-0000-0000-0000-000000000201", "resolved"),
                        claim_id="00000000-0000-0000-0000-000000000201",
                        subject_state="resolved",
                    )
                ]
            )
        if "commit_claimset" in normalized and "has_function_privilege" not in normalized:
            return _Result([_Row(({"outcome": "accepted"},), outcome="accepted")])
        if "retire_fact" in normalized and "has_function_privilege" not in normalized:
            return _Result([_Row(({"status": "retired"},), status="retired")])
        if "resolve_entity" in normalized and "has_function_privilege" not in normalized:
            return _Result([_Row(({"outcome": "distinct"},), outcome="distinct")])
        if "record_follow_up" in normalized and "has_function_privilege" not in normalized:
            return _Result([_Row(({"state": "queued"},), state="queued")])
        if "mark_projected" in normalized and "has_function_privilege" not in normalized:
            return _Result([])
        if "outbox_events" in normalized and "has_table_privilege" not in normalized:
            projected_at = datetime(2026, 9, 8, 12, 1, tzinfo=UTC)
            rows = [
                _Row(
                    (
                        41,
                        "fact",
                        UUID("00000000-0000-0000-0000-000000000401"),
                        "fact.accepted",
                        {"fact_id": "00000000-0000-0000-0000-000000000401"},
                        datetime(2026, 9, 8, 12, 0, tzinfo=UTC),
                        projected_at,
                    ),
                    position=41,
                    event_id=41,
                    aggregate_type="fact",
                    aggregate_id=UUID("00000000-0000-0000-0000-000000000401"),
                    event_type="fact.accepted",
                    payload={"fact_id": "00000000-0000-0000-0000-000000000401"},
                    recorded_at=datetime(2026, 9, 8, 12, 0, tzinfo=UTC),
                    projected_at=projected_at,
                ),
                _Row(
                    (
                        42,
                        "fact",
                        UUID("00000000-0000-0000-0000-000000000402"),
                        "fact.retired",
                        {"fact_id": "00000000-0000-0000-0000-000000000402"},
                        datetime(2026, 9, 8, 12, 2, tzinfo=UTC),
                        None,
                    ),
                    position=42,
                    event_id=42,
                    aggregate_type="fact",
                    aggregate_id=UUID("00000000-0000-0000-0000-000000000402"),
                    event_type="fact.retired",
                    payload={"fact_id": "00000000-0000-0000-0000-000000000402"},
                    recorded_at=datetime(2026, 9, 8, 12, 2, tzinfo=UTC),
                    projected_at=None,
                ),
            ]
            if "projected_at is null" in normalized:
                rows = [row for row in rows if row["projected_at"] is None]
            return _Result(rows)

        if "current_setting" in normalized and "server_version_num" in normalized:
            if "current_user" in normalized:
                return _Result(
                    [
                        _Row(
                            (self._profile.server_version_num, self._profile.current_user),
                            server_version_num=self._profile.server_version_num,
                            current_user=self._profile.current_user,
                        )
                    ]
                )
            return _Result(
                [
                    _Row(
                        (self._profile.server_version_num,),
                        server_version_num=self._profile.server_version_num,
                    )
                ]
            )
        if "current_user" in normalized:
            return _Result(
                [
                    _Row(
                        (self._profile.current_user,),
                        current_user=self._profile.current_user,
                    )
                ]
            )
        if "has_table_privilege" in normalized:
            object_name, privilege = _privilege_arguments(params)
            allowed = self._profile.table_privileges.get(
                (_unqualified(object_name), privilege.upper()),
                False,
            )
            return _Result([_Row((allowed,), allowed=allowed)])
        if "has_function_privilege" in normalized:
            object_name, _privilege = _privilege_arguments(params)
            allowed = self._profile.function_privileges.get(
                _function_name(object_name),
                False,
            )
            return _Result([_Row((allowed,), allowed=allowed)])
        if "has_database_privilege" in normalized:
            _object_name, privilege = _privilege_arguments(params)
            allowed = self._profile.database_privileges.get(privilege.upper(), False)
            return _Result([_Row((allowed,), allowed=allowed)])
        if "relrowsecurity" in normalized or "relforcerowsecurity" in normalized:
            relation = _relation_argument(params)
            enabled, forced = self._profile.rls.get(relation, (False, False))
            return _Result(
                [
                    _Row(
                        (enabled, forced),
                        relrowsecurity=enabled,
                        relforcerowsecurity=forced,
                    )
                ]
            )
        if (
            "security_barrier" in normalized
            or "security_invoker" in normalized
            or "reloptions" in normalized
        ):
            relation = _relation_argument(params)
            safe = self._profile.safe_views.get(relation, False)
            return _Result(
                [
                    _Row(
                        (safe, False, False, False),
                        security_barrier=safe,
                        security_invoker=False,
                        owner_can_login=False,
                        owner_bypass_rls=False,
                    )
                ]
            )
        raise AssertionError(f"unexpected SQL from production role port: {sql}")


class _FakeConnector:
    def __init__(
        self,
        profile: _DatabaseProfile,
        *,
        fail_to_connect: bool = False,
    ) -> None:
        self.profile = profile
        self.fail_to_connect = fail_to_connect
        self.calls: list[str] = []
        self.statements: list[_Statement] = []

    def __call__(self, dsn: str, **_kwargs: object) -> _FakeConnection:
        self.calls.append(dsn)
        if self.fail_to_connect:
            raise RuntimeError(f"driver could not connect to {dsn}")
        return _FakeConnection(self.profile, self.statements)


def _privilege_arguments(params: object) -> tuple[str, str]:
    values = _parameter_values(params)
    if len(values) < 2:
        raise AssertionError("privilege probes must parameterize object and privilege")
    return str(values[-2]), str(values[-1])


def _relation_argument(params: object) -> str:
    values = _parameter_values(params)
    if not values:
        raise AssertionError("catalog probes must parameterize the relation name")
    return _unqualified(str(values[-1]))


def _parameter_values(params: object) -> tuple[object, ...]:
    if params is None:
        return ()
    if isinstance(params, dict):
        return tuple(params.values())
    if isinstance(params, (list, tuple)):
        return tuple(params)
    return (params,)


def _unqualified(name: str) -> str:
    return name.rsplit(".", maxsplit=1)[-1].strip('"')


def _function_name(signature: str) -> str:
    return _unqualified(signature.split("(", maxsplit=1)[0])


def _valid_profile(role: str) -> _DatabaseProfile:
    profile = _DatabaseProfile(current_user=role)
    if role == _PLANNER_ROLE:
        profile.table_privileges.update(
            {
                ("planner_claim_status", "SELECT"): True,
                ("planner_run_status", "SELECT"): True,
            }
        )
        profile.rls.update(
            {
                "claims": (True, True),
                "research_runs": (True, True),
            }
        )
        profile.safe_views.update(
            {
                "planner_claim_status": True,
                "planner_run_status": True,
            }
        )
    elif role == _COMMITTER_ROLE:
        profile.function_privileges.update(
            {
                "commit_claimset": True,
                "prepare_knowledge_change": True,
                "decide_knowledge_change": True,
                "retire_fact": True,
                "resolve_entity": True,
                "record_follow_up": True,
            }
        )
    elif role == _PROJECTOR_ROLE:
        profile.table_privileges[("outbox_events", "SELECT")] = True
        profile.function_privileges["mark_projected"] = True
    else:
        raise AssertionError(f"unknown test role: {role}")
    return profile


def _dsn(role: str) -> str:
    return f"postgresql://{role}:{_PASSWORD}@db.internal.example/nodetrust"


def _public_factory(name: str) -> _Factory:
    candidate = getattr(storage, name, None)
    assert callable(candidate), f"nodetrust_storage must publicly export {name}"
    assert candidate.__module__.startswith("nodetrust_storage")
    signature = inspect.signature(candidate)
    assert "dsn" in signature.parameters
    connector = signature.parameters.get("connector")
    assert connector is not None, f"{name} must expose an injectable connector seam"
    assert connector.default is not inspect.Parameter.empty, (
        f"{name} must own its production connector so apps only supply a DSN"
    )
    return cast(_Factory, candidate)


def _port(
    factory_name: str,
    role: str,
    connector: _FakeConnector,
) -> object:
    return _public_factory(factory_name)(_dsn(role), connector=connector)


def _assert_redacted(value: object) -> None:
    rendered = f"{value!s} {value!r}"
    assert _PASSWORD not in rendered
    assert _dsn(_PLANNER_ROLE) not in rendered
    assert _dsn(_COMMITTER_ROLE) not in rendered
    assert _dsn(_PROJECTOR_ROLE) not in rendered


def _sql_since(connector: _FakeConnector, offset: int) -> list[str]:
    return [statement.sql.casefold() for statement in connector.statements[offset:]]


def _assert_no_generic_database_surface(port: object) -> None:
    for forbidden in (
        "connect",
        "connection",
        "connector",
        "cursor",
        "delete_fact",
        "dsn",
        "execute",
        "fetch_url",
        "insert_fact",
        "query",
        "raw_connection",
        "search",
        "update_fact",
    ):
        assert not hasattr(port, forbidden), f"role port leaked {forbidden!r}"


@pytest.mark.parametrize(
    ("factory_name", "role"),
    [
        ("create_planner_database_port", _PLANNER_ROLE),
        ("create_committer_database_port", _COMMITTER_ROLE),
        ("create_projector_database_port", _PROJECTOR_ROLE),
    ],
)
def test_public_factories_are_lazy_probe_exact_role_and_redact_credentials(
    factory_name: str,
    role: str,
) -> None:
    connector = _FakeConnector(_valid_profile(role))

    raw_port = _port(factory_name, role, connector)

    assert connector.calls == [], "construction must not touch PostgreSQL"
    _assert_redacted(raw_port)
    _assert_no_generic_database_surface(raw_port)

    port = cast(_RolePort, raw_port)
    port.probe()

    assert connector.calls == [_dsn(role)]
    probe_sql = " ".join(_sql_since(connector, 0))
    assert "server_version_num" in probe_sql
    assert "current_user" in probe_sql
    assert "has_table_privilege" in probe_sql
    assert "has_function_privilege" in probe_sql
    _assert_redacted(raw_port)


@pytest.mark.parametrize(
    ("factory_name", "expected_role", "actual_role"),
    [
        ("create_planner_database_port", _PLANNER_ROLE, _COMMITTER_ROLE),
        ("create_committer_database_port", _COMMITTER_ROLE, _PLANNER_ROLE),
        ("create_projector_database_port", _PROJECTOR_ROLE, _COMMITTER_ROLE),
    ],
)
def test_probe_rejects_wrong_authenticated_role_without_leaking_credentials(
    factory_name: str,
    expected_role: str,
    actual_role: str,
) -> None:
    connector = _FakeConnector(_valid_profile(actual_role))
    port = cast(_RolePort, _port(factory_name, expected_role, connector))

    with pytest.raises(RuntimeError) as caught:
        port.probe()

    _assert_redacted(caught.value)


@pytest.mark.parametrize(
    ("factory_name", "role", "server_version_num"),
    [
        ("create_planner_database_port", _PLANNER_ROLE, 160_999),
        ("create_committer_database_port", _COMMITTER_ROLE, 180_000),
        ("create_projector_database_port", _PROJECTOR_ROLE, 150_014),
    ],
)
def test_probe_requires_postgresql_17(
    factory_name: str,
    role: str,
    server_version_num: int,
) -> None:
    profile = _valid_profile(role)
    profile.server_version_num = server_version_num
    port = cast(_RolePort, _port(factory_name, role, _FakeConnector(profile)))

    with pytest.raises(RuntimeError, match="17"):
        port.probe()


@pytest.mark.parametrize(
    "violation",
    [
        "base_table_select",
        "rls_not_forced",
        "unsafe_view",
        "temporary_tables",
        "commit_function",
    ],
)
def test_planner_probe_fails_closed_on_capability_violation(violation: str) -> None:
    profile = _valid_profile(_PLANNER_ROLE)
    if violation == "base_table_select":
        profile.table_privileges[("claims", "SELECT")] = True
    elif violation == "rls_not_forced":
        profile.rls["claims"] = (True, False)
    elif violation == "unsafe_view":
        profile.safe_views["planner_claim_status"] = False
    elif violation == "temporary_tables":
        profile.database_privileges["TEMP"] = True
    elif violation == "commit_function":
        profile.function_privileges["commit_claimset"] = True
    else:
        raise AssertionError(f"unknown Planner violation: {violation}")
    port = cast(
        _RolePort,
        _port(
            "create_planner_database_port",
            _PLANNER_ROLE,
            _FakeConnector(profile),
        ),
    )

    with pytest.raises(
        RuntimeError,
        match="(?i)planner|capabilit|rls|view|privilege",
    ):
        port.probe()


@pytest.mark.parametrize(
    "violation",
    [
        "direct_fact_dml",
        "missing_commit_function",
        "projector_function",
    ],
)
def test_committer_probe_fails_closed_on_capability_violation(violation: str) -> None:
    profile = _valid_profile(_COMMITTER_ROLE)
    if violation == "direct_fact_dml":
        profile.table_privileges[("fact_versions", "INSERT")] = True
    elif violation == "missing_commit_function":
        profile.function_privileges["record_follow_up"] = False
    elif violation == "projector_function":
        profile.function_privileges["mark_projected"] = True
    else:
        raise AssertionError(f"unknown Committer violation: {violation}")
    port = cast(
        _RolePort,
        _port(
            "create_committer_database_port",
            _COMMITTER_ROLE,
            _FakeConnector(profile),
        ),
    )

    with pytest.raises(
        RuntimeError,
        match="(?i)committer|capabilit|fact|dml|function|privilege",
    ):
        port.probe()


@pytest.mark.parametrize(
    "violation",
    [
        "direct_fact_dml",
        "missing_outbox_read",
        "missing_ack_function",
        "commit_function",
    ],
)
def test_projector_probe_fails_closed_on_capability_violation(violation: str) -> None:
    profile = _valid_profile(_PROJECTOR_ROLE)
    if violation == "direct_fact_dml":
        profile.table_privileges[("fact_versions", "UPDATE")] = True
    elif violation == "missing_outbox_read":
        profile.table_privileges[("outbox_events", "SELECT")] = False
    elif violation == "missing_ack_function":
        profile.function_privileges["mark_projected"] = False
    elif violation == "commit_function":
        profile.function_privileges["commit_claimset"] = True
    else:
        raise AssertionError(f"unknown projector violation: {violation}")
    port = cast(
        _RolePort,
        _port(
            "create_projector_database_port",
            _PROJECTOR_ROLE,
            _FakeConnector(profile),
        ),
    )

    with pytest.raises(
        RuntimeError,
        match="(?i)projector|capabilit|fact|dml|function|privilege|outbox",
    ):
        port.probe()


def test_planner_exposes_only_parameterized_rls_scoped_reads() -> None:
    connector = _FakeConnector(_valid_profile(_PLANNER_ROLE))
    raw_port = _port("create_planner_database_port", _PLANNER_ROLE, connector)
    port = cast(_PlannerPort, raw_port)
    port.probe()
    offset = len(connector.statements)

    run_rows = port.read_run_status(limit=7)
    claim_rows = port.read_claim_status(limit=11)

    assert run_rows
    assert claim_rows
    operation_sql = _sql_since(connector, offset)
    assert len(operation_sql) == 2
    assert "planner_run_status" in operation_sql[0]
    assert "planner_claim_status" in operation_sql[1]
    for statement in connector.statements[offset:]:
        normalized = statement.sql.casefold().lstrip()
        assert normalized.startswith("select")
        assert not any(
            token in normalized
            for token in (" insert ", " update ", " delete ", " truncate ", " alter ")
        )
        assert _PASSWORD not in statement.sql
        assert statement.params is not None, "limits must be SQL parameters"
    for forbidden in (
        "commit_claimset",
        "mark_projected",
        "read_outbox",
        "record_follow_up",
        "resolve_entity",
        "retire_fact",
    ):
        assert not hasattr(raw_port, forbidden)


def test_committer_exposes_only_fixed_security_definer_operations() -> None:
    connector = _FakeConnector(_valid_profile(_COMMITTER_ROLE))
    raw_port = _port("create_committer_database_port", _COMMITTER_ROLE, connector)
    port = cast(_CommitterPort, raw_port)
    port.probe()
    offset = len(connector.statements)
    marker = "must-travel-as-a-bound-parameter"
    left_id = UUID("00000000-0000-0000-0000-000000000301")
    right_id = UUID("00000000-0000-0000-0000-000000000302")

    port.commit_claimset({"marker": marker})
    port.retire_fact(left_id, {"retirement_evidence_id": marker})
    port.resolve_entity(left_id, right_id, {"outcome": "distinct", "marker": marker})
    port.record_follow_up({"outcome": "follow_up", "marker": marker}, {"task": marker})

    operation_sql = _sql_since(connector, offset)
    assert len(operation_sql) == 4
    assert "commit_claimset" in operation_sql[0]
    assert "retire_fact" in operation_sql[1]
    assert "resolve_entity" in operation_sql[2]
    assert "record_follow_up" in operation_sql[3]
    for statement in connector.statements[offset:]:
        normalized = statement.sql.casefold()
        assert normalized.lstrip().startswith("select")
        assert marker not in statement.sql
        assert statement.params is not None
        assert not any(
            token in normalized
            for token in ("insert into", "update fact", "delete from", "truncate", "alter ")
        )
    for forbidden in (
        "mark_projected",
        "read_claim_status",
        "read_outbox",
        "read_run_status",
    ):
        assert not hasattr(raw_port, forbidden)


def test_projector_default_drain_returns_only_typed_unprojected_events() -> None:
    connector = _FakeConnector(_valid_profile(_PROJECTOR_ROLE))
    raw_port = _port("create_projector_database_port", _PROJECTOR_ROLE, connector)
    port = cast(_ProjectorPort, raw_port)
    port.probe()
    offset = len(connector.statements)

    incremental = port.read_outbox(after_event_id=40, limit=2)

    assert isinstance(incremental, (list, tuple))
    assert incremental
    assert all(type(row) is storage.OutboxRecord for row in incremental)
    assert [row.position for row in incremental] == [42]
    assert all(row.projected_at is None for row in incremental)

    operation_statements = connector.statements[offset:]
    operation_sql = _sql_since(connector, offset)
    assert len(operation_sql) == 1
    assert "outbox_events" in operation_sql[0]
    assert "event_id" in operation_sql[0]
    assert "order by" in operation_sql[0]
    assert "asc" in operation_sql[0]
    assert "projected_at is null" in operation_sql[0]
    assert "limit" in operation_sql[0]
    assert operation_statements[0].params is not None
    page_parameters = _parameter_values(operation_statements[0].params)
    assert 40 in page_parameters
    assert 2 in page_parameters


def test_projector_explicit_event_zero_read_includes_projected_authoritative_events() -> None:
    connector = _FakeConnector(_valid_profile(_PROJECTOR_ROLE))
    raw_port = _port("create_projector_database_port", _PROJECTOR_ROLE, connector)
    port = cast(_ProjectorPort, raw_port)
    port.probe()
    offset = len(connector.statements)

    authoritative = port.read_outbox(
        after_event_id=40,
        limit=2,
        include_projected=True,
    )
    port.mark_projected(41)

    assert isinstance(authoritative, (list, tuple))
    assert authoritative
    assert all(type(row) is storage.OutboxRecord for row in authoritative)
    assert [row.position for row in authoritative] == [41, 42]
    assert authoritative[0].projected_at == datetime(
        2026,
        9,
        8,
        12,
        1,
        tzinfo=UTC,
    )
    assert [row.position for row in authoritative] == sorted(row.position for row in authoritative)
    with pytest.raises(FrozenInstanceError):
        setattr(authoritative[0], "position", 99)

    operation_statements = connector.statements[offset:]
    operation_sql = _sql_since(connector, offset)
    assert len(operation_sql) == 2
    assert "outbox_events" in operation_sql[0]
    assert "event_id" in operation_sql[0]
    assert "order by" in operation_sql[0]
    assert "asc" in operation_sql[0]
    assert "projected_at is null" not in operation_sql[0]
    assert "limit" in operation_sql[0]
    assert operation_statements[0].params is not None
    page_parameters = _parameter_values(operation_statements[0].params)
    assert 40 in page_parameters
    assert 2 in page_parameters
    assert "mark_projected" in operation_sql[1]
    assert operation_sql[1].lstrip().startswith("select")
    assert operation_statements[1].params is not None
    assert _parameter_values(operation_statements[1].params) == (41,)
    assert not any(
        token in " ".join(operation_sql)
        for token in ("insert into", "update outbox", "delete from", "truncate", "alter ")
    )
    for forbidden in (
        "commit_claimset",
        "read_claim_status",
        "read_run_status",
        "record_follow_up",
        "resolve_entity",
        "retire_fact",
    ):
        assert not hasattr(raw_port, forbidden)


@pytest.mark.parametrize(
    ("after_event_id", "limit"),
    [
        (-1, 1),
        (2**63, 1),
        (cast(int, True), 1),
        (0, 0),
        (0, 10_001),
        (0, cast(int, True)),
    ],
)
def test_projector_outbox_page_validation_is_bounded_and_fails_closed(
    after_event_id: int,
    limit: int,
) -> None:
    connector = _FakeConnector(_valid_profile(_PROJECTOR_ROLE))
    port = cast(
        _ProjectorPort,
        _port("create_projector_database_port", _PROJECTOR_ROLE, connector),
    )

    with pytest.raises((TypeError, ValueError)):
        port.read_outbox(
            after_event_id=after_event_id,
            limit=limit,
        )

    assert connector.calls == []
    assert connector.statements == []


def test_projector_rejects_a_non_boolean_rebuild_selection_without_database_access() -> None:
    connector = _FakeConnector(_valid_profile(_PROJECTOR_ROLE))
    port = cast(
        _ProjectorPort,
        _port("create_projector_database_port", _PROJECTOR_ROLE, connector),
    )

    with pytest.raises((TypeError, ValueError)):
        port.read_outbox(
            after_event_id=0,
            limit=1,
            include_projected=cast(bool, 1),
        )

    assert connector.calls == []
    assert connector.statements == []


@pytest.mark.parametrize(
    ("factory_name", "role"),
    [
        ("create_planner_database_port", _PLANNER_ROLE),
        ("create_committer_database_port", _COMMITTER_ROLE),
        ("create_projector_database_port", _PROJECTOR_ROLE),
    ],
)
def test_connector_errors_are_sanitized_and_construction_remains_lazy(
    factory_name: str,
    role: str,
) -> None:
    connector = _FakeConnector(_valid_profile(role), fail_to_connect=True)
    raw_port = _port(factory_name, role, connector)
    assert connector.calls == []

    with pytest.raises(RuntimeError) as caught:
        cast(_RolePort, raw_port).probe()

    assert connector.calls == [_dsn(role)]
    _assert_redacted(caught.value)
    _assert_redacted(raw_port)
