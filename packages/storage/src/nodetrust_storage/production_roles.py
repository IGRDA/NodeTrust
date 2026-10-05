"""DSN-owned PostgreSQL ports for the three database-capable runtime roles.

The authenticated PostgreSQL role is the capability boundary.  These adapters
therefore construct the connection themselves, verify its identity and grants,
and expose only the fixed DB-002 operations for that role.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Final, Protocol, cast
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from .outbox import OutboxRecord
from .read_models import _immutable_mapping

_POSTGRESQL_MAJOR: Final = 17
_POSTGRESQL_BIGINT_MAX: Final = 2**63 - 1
_PLANNER_ROLE: Final = "nodetrust_planner"
_COMMITTER_ROLE: Final = "nodetrust_committer"
_PROJECTOR_ROLE: Final = "nodetrust_projector"

_COMMIT_FUNCTIONS: Final = (
    "public.commit_claimset(jsonb)",
    "public.prepare_knowledge_change(jsonb)",
    "public.decide_knowledge_change(uuid,text,text)",
    "public.retire_fact(uuid,jsonb)",
    "public.resolve_entity(uuid,uuid,jsonb)",
    "public.record_follow_up(jsonb,jsonb)",
)
_PROJECT_FUNCTION: Final = "public.mark_projected(bigint)"
_FACT_RELATIONS: Final = (
    "public.facts",
    "public.fact_versions",
    "public.fact_evidence",
)
_TABLE_WRITE_PRIVILEGES: Final = ("INSERT", "UPDATE", "DELETE", "TRUNCATE")


class _ExecutionResult(Protocol):
    def fetchone(self) -> object | None:
        """Return one result row, if present."""

    def fetchall(self) -> Sequence[object]:
        """Return all result rows."""


class _Connection(Protocol):
    def execute(
        self,
        query: object,
        params: object = None,
    ) -> _ExecutionResult:
        """Execute one parameterized statement."""


class _IndexableRow(Protocol):
    def __getitem__(self, key: int, /) -> object:
        """Return a cell by its stable result position."""


class _CapabilityViolation(RuntimeError):
    """A safe, credential-free capability probe failure."""


def _cell(row: object, index: int) -> object:
    try:
        return cast(_IndexableRow, row)[index]
    except (IndexError, KeyError, TypeError) as error:
        raise _CapabilityViolation("database capability probe returned an invalid row") from error


def _one_row(connection: _Connection, sql: str, params: object = None) -> object:
    row = connection.execute(sql, params).fetchone()
    if row is None:
        raise _CapabilityViolation("database capability probe returned no row")
    return row


def _privilege_value(connection: _Connection, sql: str, params: object) -> bool:
    return _cell(_one_row(connection, sql, params), 0) is True


def _has_table_privilege(
    connection: _Connection,
    relation: str,
    privilege: str,
) -> bool:
    return _privilege_value(
        connection,
        """
        SELECT COALESCE(
            has_table_privilege(pg_catalog.to_regclass(%s), %s),
            FALSE
        ) AS allowed
        """,
        (relation, privilege),
    )


def _has_function_privilege(
    connection: _Connection,
    signature: str,
) -> bool:
    return _privilege_value(
        connection,
        "SELECT has_function_privilege(%s, %s) AS allowed",
        (signature, "EXECUTE"),
    )


def _has_database_privilege(connection: _Connection, privilege: str) -> bool:
    # The first bound value is deliberately inert.  Keeping the database object
    # and privilege represented as parameters makes the probe shape auditable
    # while current_database() remains authoritative.
    return _privilege_value(
        connection,
        """
        SELECT (%s::text IS NOT NULL)
           AND has_database_privilege(session_user, current_database(), %s)
               AS allowed
        """,
        ("current_database", privilege),
    )


def _require_table_privilege(
    connection: _Connection,
    *,
    role: str,
    relation: str,
    privilege: str,
    expected: bool,
) -> None:
    actual = _has_table_privilege(connection, relation, privilege)
    if actual is not expected:
        state = "missing" if expected else "unexpected"
        raise _CapabilityViolation(
            f"{role} capability probe found {state} {privilege} privilege on {relation}"
        )


def _require_function_privilege(
    connection: _Connection,
    *,
    role: str,
    signature: str,
    expected: bool,
) -> None:
    actual = _has_function_privilege(connection, signature)
    if actual is not expected:
        state = "missing" if expected else "unexpected"
        raise _CapabilityViolation(
            f"{role} capability probe found {state} function privilege for {signature}"
        )


def _probe_identity(connection: _Connection, expected_role: str) -> None:
    row = _one_row(
        connection,
        """
        SELECT current_setting('server_version_num')::integer AS server_version_num,
               current_user AS current_user
        """,
    )
    raw_version = _cell(row, 0)
    authenticated_role = _cell(row, 1)
    if isinstance(raw_version, bool) or not isinstance(raw_version, int):
        raise _CapabilityViolation(
            f"{expected_role} capability probe could not verify PostgreSQL 17"
        )
    if raw_version // 10_000 != _POSTGRESQL_MAJOR:
        raise _CapabilityViolation(f"{expected_role} requires PostgreSQL 17")
    if authenticated_role != expected_role:
        raise _CapabilityViolation(
            f"{expected_role} capability probe rejected the authenticated role"
        )


def _require_forced_rls(connection: _Connection, relation: str) -> None:
    row = _one_row(
        connection,
        """
        SELECT relation.relrowsecurity, relation.relforcerowsecurity
        FROM pg_catalog.pg_class AS relation
        WHERE relation.oid = pg_catalog.to_regclass(%s)
        """,
        (relation,),
    )
    if _cell(row, 0) is not True or _cell(row, 1) is not True:
        raise _CapabilityViolation(
            f"{_PLANNER_ROLE} capability probe requires forced RLS on {relation}"
        )


def _require_safe_planner_view(connection: _Connection, relation: str) -> None:
    row = _one_row(
        connection,
        """
        SELECT
            COALESCE(
                'security_barrier=true' = ANY(view_relation.reloptions),
                FALSE
            ) AS security_barrier,
            COALESCE(
                'security_invoker=true' = ANY(view_relation.reloptions),
                FALSE
            ) AS security_invoker,
            view_owner.rolcanlogin AS owner_can_login,
            view_owner.rolbypassrls AS owner_bypass_rls
        FROM pg_catalog.pg_class AS view_relation
        JOIN pg_catalog.pg_roles AS view_owner
          ON view_owner.oid = view_relation.relowner
        WHERE view_relation.oid = pg_catalog.to_regclass(%s)
        """,
        (relation,),
    )
    safe = (
        _cell(row, 0) is True
        and _cell(row, 1) is False
        and _cell(row, 2) is False
        and _cell(row, 3) is False
    )
    if not safe:
        raise _CapabilityViolation(
            f"{_PLANNER_ROLE} capability probe rejected unsafe view {relation}"
        )


def _probe_planner(connection: _Connection) -> None:
    role = _PLANNER_ROLE
    planning_views = (
        "public.planner_run_status",
        "public.planner_claim_status",
    )
    for relation in planning_views:
        _require_table_privilege(
            connection,
            role=role,
            relation=relation,
            privilege="SELECT",
            expected=True,
        )
        for privilege in _TABLE_WRITE_PRIVILEGES:
            _require_table_privilege(
                connection,
                role=role,
                relation=relation,
                privilege=privilege,
                expected=False,
            )

    # DB-002 permits no direct underlying or fetched-content relation access.
    for relation in (
        "public.claims",
        "public.research_runs",
        "public.sources",
        "public.document_versions",
        "public.evidence_spans",
        "public.outbox_events",
        *_FACT_RELATIONS,
    ):
        for privilege in ("SELECT", *_TABLE_WRITE_PRIVILEGES):
            _require_table_privilege(
                connection,
                role=role,
                relation=relation,
                privilege=privilege,
                expected=False,
            )

    for signature in (*_COMMIT_FUNCTIONS, _PROJECT_FUNCTION):
        _require_function_privilege(
            connection,
            role=role,
            signature=signature,
            expected=False,
        )

    if _has_database_privilege(connection, "TEMP") or _has_database_privilege(connection, "CREATE"):
        raise _CapabilityViolation(f"{role} capability probe rejected database-level privileges")

    for relation in ("public.claims", "public.research_runs"):
        _require_forced_rls(connection, relation)
    for relation in planning_views:
        _require_safe_planner_view(connection, relation)


def _probe_committer(connection: _Connection) -> None:
    role = _COMMITTER_ROLE
    for signature in _COMMIT_FUNCTIONS:
        _require_function_privilege(
            connection,
            role=role,
            signature=signature,
            expected=True,
        )
    _require_function_privilege(
        connection,
        role=role,
        signature=_PROJECT_FUNCTION,
        expected=False,
    )
    for relation in (*_FACT_RELATIONS, "public.outbox_events"):
        for privilege in _TABLE_WRITE_PRIVILEGES:
            _require_table_privilege(
                connection,
                role=role,
                relation=relation,
                privilege=privilege,
                expected=False,
            )


def _probe_projector(connection: _Connection) -> None:
    role = _PROJECTOR_ROLE
    _require_table_privilege(
        connection,
        role=role,
        relation="public.outbox_events",
        privilege="SELECT",
        expected=True,
    )
    for privilege in _TABLE_WRITE_PRIVILEGES:
        _require_table_privilege(
            connection,
            role=role,
            relation="public.outbox_events",
            privilege=privilege,
            expected=False,
        )
    for relation in _FACT_RELATIONS:
        for privilege in ("SELECT", *_TABLE_WRITE_PRIVILEGES):
            _require_table_privilege(
                connection,
                role=role,
                relation=relation,
                privilege=privilege,
                expected=False,
            )
    _require_function_privilege(
        connection,
        role=role,
        signature=_PROJECT_FUNCTION,
        expected=True,
    )
    for signature in _COMMIT_FUNCTIONS:
        _require_function_privilege(
            connection,
            role=role,
            signature=signature,
            expected=False,
        )


def _finish(connection: object, method_name: str) -> None:
    method = getattr(connection, method_name, None)
    if callable(method):
        method()


def _cleanup(connection: object, method_name: str) -> None:
    try:
        _finish(connection, method_name)
    except Exception:
        pass


class _RoleRuntime:
    """Private connection owner shared by capability-specific public ports."""

    __slots__ = (
        "__connection_factory",
        "__probe_capabilities",
        "__role",
        "__session",
        "__target",
    )

    def __init__(
        self,
        target: str,
        connection_factory: Callable[..., object],
        role: str,
        capability_probe: Callable[[_Connection], None],
    ) -> None:
        self.__target = target
        self.__connection_factory = connection_factory
        self.__role = role
        self.__probe_capabilities = capability_probe
        self.__session: _Connection | None = None

    @property
    def role(self) -> str:
        return self.__role

    @property
    def is_ready(self) -> bool:
        return self.__session is not None

    def probe(self) -> None:
        if self.__session is not None:
            return
        try:
            raw_connection = self.__connection_factory(self.__target)
        except Exception:
            raise RuntimeError(f"{self.__role} database connection failed") from None

        connection = cast(_Connection, raw_connection)
        try:
            _probe_identity(connection, self.__role)
            self.__probe_capabilities(connection)
            _finish(raw_connection, "commit")
        except _CapabilityViolation as error:
            _cleanup(raw_connection, "rollback")
            _cleanup(raw_connection, "close")
            raise RuntimeError(str(error)) from None
        except Exception:
            _cleanup(raw_connection, "rollback")
            _cleanup(raw_connection, "close")
            raise RuntimeError(f"{self.__role} database capability probe failed") from None
        self.__session = connection

    def execute(
        self,
        sql: str,
        params: object,
        consume: Callable[[_ExecutionResult], object],
        *,
        explain_conflicts: bool = False,
    ) -> object:
        self.probe()
        connection = self.__session
        if connection is None:  # pragma: no cover - probe() either sets or raises
            raise RuntimeError(f"{self.__role} database session is unavailable")
        try:
            result = consume(connection.execute(sql, params))
            _finish(connection, "commit")
            return result
        except Exception as error:
            _cleanup(connection, "rollback")
            if (
                explain_conflicts
                and isinstance(error, psycopg.Error)
                and error.sqlstate in {"23514", "40001"}
            ):
                raise ValueError(error.diag.message_primary or "Database change conflict") from None
            raise RuntimeError(f"{self.__role} database operation failed") from None

    def close(self) -> None:
        connection = self.__session
        self.__session = None
        if connection is not None:
            _cleanup(connection, "close")

    def __del__(self) -> None:
        self.close()


def _validated_limit(limit: int) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise TypeError("limit must be an integer")
    if limit < 1 or limit > 10_000:
        raise ValueError("limit must be between 1 and 10000")
    return limit


def _validated_event_id(event_id: int, *, allow_zero: bool) -> int:
    if isinstance(event_id, bool) or not isinstance(event_id, int):
        raise TypeError("event id must be an integer")
    minimum = 0 if allow_zero else 1
    if event_id < minimum:
        qualifier = "non-negative" if allow_zero else "positive"
        raise ValueError(f"event id must be {qualifier}")
    if event_id > _POSTGRESQL_BIGINT_MAX:
        raise ValueError("event id must fit a signed PostgreSQL bigint")
    return event_id


def _rows(result: _ExecutionResult) -> object:
    return tuple(result.fetchall())


def _outbox_rows(result: _ExecutionResult) -> tuple[OutboxRecord, ...]:
    return tuple(
        OutboxRecord(
            position=cast(int, _cell(row, 0)),
            aggregate_type=cast(str, _cell(row, 1)),
            aggregate_id=cast(UUID, _cell(row, 2)),
            event_type=cast(str, _cell(row, 3)),
            payload=_immutable_mapping(_cell(row, 4), label="outbox payload"),
            recorded_at=cast(datetime, _cell(row, 5)),
            projected_at=cast(datetime | None, _cell(row, 6)),
        )
        for row in result.fetchall()
    )


def _single_value(result: _ExecutionResult) -> object:
    row = result.fetchone()
    if row is None:
        raise RuntimeError("database function returned no result")
    return _cell(row, 0)


class PlannerDatabasePort:
    """The two RLS-scoped reads available to the Planner process."""

    __slots__ = ("_runtime",)

    def __init__(self, runtime: _RoleRuntime) -> None:
        self._runtime = runtime

    def probe(self) -> None:
        self._runtime.probe()

    def read_run_status(self, *, limit: int) -> object:
        return self._runtime.execute(
            "SELECT * FROM public.planner_run_status LIMIT %s",
            (_validated_limit(limit),),
            _rows,
        )

    def read_claim_status(self, *, limit: int) -> object:
        return self._runtime.execute(
            "SELECT * FROM public.planner_claim_status LIMIT %s",
            (_validated_limit(limit),),
            _rows,
        )

    def __repr__(self) -> str:
        state = "ready" if self._runtime.is_ready else "unprobed"
        return f"PlannerDatabasePort(role={self._runtime.role!r}, state={state!r})"


class CommitterDatabasePort:
    """The DB-002 SECURITY DEFINER calls available to the Committer."""

    __slots__ = ("_runtime",)

    def __init__(self, runtime: _RoleRuntime) -> None:
        self._runtime = runtime

    def probe(self) -> None:
        self._runtime.probe()

    def commit_claimset(self, commit_batch: object) -> object:
        return self._runtime.execute(
            "SELECT public.commit_claimset(%s::jsonb)",
            (Jsonb(commit_batch),),
            _single_value,
        )

    def prepare_knowledge_change(self, commit_batch: object) -> object:
        return self._runtime.execute(
            "SELECT public.prepare_knowledge_change(%s::jsonb)",
            (Jsonb(commit_batch),),
            _single_value,
            explain_conflicts=True,
        )

    def decide_knowledge_change(self, run_id: str, batch_hash: str, action: str) -> object:
        return self._runtime.execute(
            "SELECT public.decide_knowledge_change(%s::uuid, %s, %s)",
            (str(UUID(run_id)), batch_hash, action),
            _single_value,
            explain_conflicts=True,
        )

    def retire_fact(self, fact_id: UUID, evidence: object) -> object:
        return self._runtime.execute(
            "SELECT public.retire_fact(%s::uuid, %s::jsonb)",
            (str(fact_id), Jsonb(evidence)),
            _single_value,
        )

    def resolve_entity(
        self,
        left_id: UUID,
        right_id: UUID,
        decision: object,
    ) -> object:
        return self._runtime.execute(
            "SELECT public.resolve_entity(%s::uuid, %s::uuid, %s::jsonb)",
            (str(left_id), str(right_id), Jsonb(decision)),
            _single_value,
        )

    def record_follow_up(self, decision: object, task: object) -> object:
        return self._runtime.execute(
            "SELECT public.record_follow_up(%s::jsonb, %s::jsonb)",
            (Jsonb(decision), Jsonb(task)),
            _single_value,
        )

    def entity_names(self, entity_id: str) -> list[str]:
        """The recorded names of one entity, for linking claims to an investigation's target."""
        value = self._runtime.execute(
            "SELECT public.entity_names(%s::uuid)", (str(UUID(entity_id)),), _single_value
        )
        return [str(item) for item in value] if isinstance(value, list) else []

    def fact_state(self, fact_id: str) -> dict[str, object] | None:
        """One fact's highest version number and its current accepted record, if any."""
        value = self._runtime.execute(
            "SELECT public.fact_state(%s::uuid)", (str(UUID(fact_id)),), _single_value
        )
        return dict(value) if isinstance(value, dict) else None

    def commit_gleif_seed(self, records: object) -> object:
        """Official-register companies and parent links, re-derived by the Committer."""
        return self._runtime.execute(
            "SELECT public.commit_gleif_seed(%s::jsonb)",
            (Jsonb(records),),
            _single_value,
        )

    def commit_corpus_batch(self, batch: object) -> object:
        """Source-evidenced aliases for existing entities, each with its retained span."""
        return self._runtime.execute(
            "SELECT public.commit_corpus_batch(%s::jsonb)",
            (Jsonb(batch),),
            _single_value,
        )

    def __repr__(self) -> str:
        state = "ready" if self._runtime.is_ready else "unprobed"
        return f"CommitterDatabasePort(role={self._runtime.role!r}, state={state!r})"


class ProjectorDatabasePort:
    """Ordered outbox reads and function-only acknowledgements for projection."""

    __slots__ = ("_runtime",)

    def __init__(self, runtime: _RoleRuntime) -> None:
        self._runtime = runtime

    def probe(self) -> None:
        self._runtime.probe()

    def read_outbox(
        self,
        *,
        after_event_id: int,
        limit: int,
        include_projected: bool = False,
    ) -> tuple[OutboxRecord, ...]:
        if type(include_projected) is not bool:
            raise TypeError("include_projected must be a boolean")
        cursor = _validated_event_id(after_event_id, allow_zero=True)
        page_limit = _validated_limit(limit)
        if include_projected:
            query = """
                SELECT event_id, aggregate_type, aggregate_id, event_type, payload,
                       occurred_at, projected_at
                FROM public.outbox_events
                WHERE event_id > %s
                ORDER BY event_id ASC
                LIMIT %s
            """
        else:
            query = """
                SELECT event_id, aggregate_type, aggregate_id, event_type, payload,
                       occurred_at, projected_at
                FROM public.outbox_events
                WHERE event_id > %s
                  AND projected_at IS NULL
                ORDER BY event_id ASC
                LIMIT %s
            """
        return cast(
            tuple[OutboxRecord, ...],
            self._runtime.execute(
                query,
                (cursor, page_limit),
                _outbox_rows,
            ),
        )

    def mark_projected(self, event_id: int) -> None:
        self._runtime.execute(
            "SELECT public.mark_projected(%s::bigint)",
            (_validated_event_id(event_id, allow_zero=False),),
            lambda _result: None,
        )

    def __repr__(self) -> str:
        state = "ready" if self._runtime.is_ready else "unprobed"
        return f"ProjectorDatabasePort(role={self._runtime.role!r}, state={state!r})"


def _runtime(
    dsn: str,
    connector: object,
    *,
    role: str,
    capability_probe: Callable[[_Connection], None],
) -> _RoleRuntime:
    if not isinstance(dsn, str) or not dsn.strip():
        raise ValueError("database DSN must be a non-empty string")
    if not callable(connector):
        raise TypeError("connector must be callable")
    return _RoleRuntime(dsn, cast(Callable[..., object], connector), role, capability_probe)


def create_planner_database_port(
    dsn: str,
    *,
    connector: object = psycopg.connect,
) -> PlannerDatabasePort:
    """Create a lazy, DSN-owned Planner database port."""

    return PlannerDatabasePort(
        _runtime(dsn, connector, role=_PLANNER_ROLE, capability_probe=_probe_planner)
    )


def create_committer_database_port(
    dsn: str,
    *,
    connector: object = psycopg.connect,
) -> CommitterDatabasePort:
    """Create a lazy, DSN-owned Committer database port."""

    return CommitterDatabasePort(
        _runtime(dsn, connector, role=_COMMITTER_ROLE, capability_probe=_probe_committer)
    )


def create_projector_database_port(
    dsn: str,
    *,
    connector: object = psycopg.connect,
) -> ProjectorDatabasePort:
    """Create a lazy, DSN-owned projector database port."""

    return ProjectorDatabasePort(
        _runtime(dsn, connector, role=_PROJECTOR_ROLE, capability_probe=_probe_projector)
    )


__all__ = [
    "create_committer_database_port",
    "create_planner_database_port",
    "create_projector_database_port",
]
