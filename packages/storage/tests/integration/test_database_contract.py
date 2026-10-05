"""Executable PostgreSQL boundary contract for OPS-003/T068.

Primary-Spec: OPS-003

The database—not an application flag—owns least privilege and fact integrity. These tests
apply the production migration in a rollback-only transaction and exercise the same roles
and deliberately fail-closed function stubs that production exposes. T102 owns real commit
mutation behavior; T068 must not pretend that behavior exists.
"""

from __future__ import annotations

import ast
import os
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
MIGRATION_PATH = PACKAGE_ROOT / "migrations" / "versions" / "0001_contract_spine.sql"
DATABASE_MODULE_PATH = PACKAGE_ROOT / "src" / "nodetrust_storage" / "database.py"
T068_SURFACE = (MIGRATION_PATH, DATABASE_MODULE_PATH)

TEST_DATABASE_ENV = "NODETRUST_TEST_DATABASE_URL"
SQLSTATE_INSUFFICIENT_PRIVILEGE = "42501"
SQLSTATE_FEATURE_NOT_SUPPORTED = "0A000"

PLANNER_ROLE = "nodetrust_planner"
PLANNER_VIEW_OWNER = "nodetrust_planner_view_owner"
COMMIT_FUNCTION_OWNER = "nodetrust_commit_function_owner"
PLANNER_VIEWS = ("planner_claim_status", "planner_run_status")
PLANNER_RLS_TABLES = ("claims", "research_runs")

APPLICATION_ROLES = (
    "nodetrust_api",
    "nodetrust_committer",
    "nodetrust_judge",
    PLANNER_ROLE,
    "nodetrust_projector",
)
ABSENT_ROLES = (
    "nodetrust_extractor",
    "nodetrust_producer",
    "nodetrust_researcher",
    "nodetrust_signer",
)
PROTECTED_TABLES = ("claims", "entities", "fact_versions")
STUB_EFFECT_TABLES = ("claims", "decision_events", "fact_versions", "outbox_events")

COMMIT_FUNCTION_SIGNATURES: dict[str, tuple[str, ...]] = {
    "commit_claimset": ("jsonb",),
    "record_follow_up": ("jsonb", "jsonb"),
    "resolve_entity": ("uuid", "uuid", "jsonb"),
    "retire_fact": ("uuid", "jsonb"),
    "mark_projected": ("bigint",),
}
FUNCTION_EXECUTORS = {
    "commit_claimset": frozenset({"nodetrust_committer"}),
    "record_follow_up": frozenset({"nodetrust_committer"}),
    "resolve_entity": frozenset({"nodetrust_committer"}),
    "retire_fact": frozenset({"nodetrust_committer"}),
    "mark_projected": frozenset({"nodetrust_projector"}),
}
STUB_CALLS = (
    (
        "commit_claimset",
        "nodetrust_committer",
        "SELECT commit_claimset('{}'::jsonb)",
    ),
    (
        "record_follow_up",
        "nodetrust_committer",
        "SELECT record_follow_up('{}'::jsonb, '{}'::jsonb)",
    ),
    (
        "resolve_entity",
        "nodetrust_committer",
        "SELECT resolve_entity("
        "'00000000-0000-4000-8000-000000000001'::uuid, "
        "'00000000-0000-4000-8000-000000000002'::uuid, '{}'::jsonb)",
    ),
    (
        "retire_fact",
        "nodetrust_committer",
        "SELECT retire_fact('00000000-0000-4000-8000-000000000001'::uuid, '{}'::jsonb)",
    ),
    ("mark_projected", "nodetrust_projector", "SELECT mark_projected(1::bigint)"),
)

FACT_CHECK_CONSTRAINTS = {
    "date_unknown": ("valid_from", "date_unknown_reason"),
    "pct_range": ("percentage",),
    "pct_unknown": ("percentage", "percentage_unknown_reason"),
    "recorded_period": ("recorded_from", "recorded_to"),
    "retire_evidence": ("status", "retirement_evidence_id"),
    "valid_period": ("valid_from", "valid_to"),
}

DIRECT_DML_DENIAL_CASES = (
    ("claims", "INSERT INTO claims DEFAULT VALUES"),
    ("claims", "UPDATE claims SET claim_id = claim_id WHERE FALSE"),
    ("claims", "DELETE FROM claims WHERE FALSE"),
    ("entities", "INSERT INTO entities DEFAULT VALUES"),
    ("entities", "UPDATE entities SET internal_id = internal_id WHERE FALSE"),
    ("entities", "DELETE FROM entities WHERE FALSE"),
    ("fact_versions", "INSERT INTO fact_versions DEFAULT VALUES"),
    ("fact_versions", "UPDATE fact_versions SET fact_id = fact_id WHERE FALSE"),
    ("fact_versions", "DELETE FROM fact_versions WHERE FALSE"),
)


class _Cursor(Protocol):
    def fetchone(self) -> tuple[Any, ...] | None: ...

    def fetchall(self) -> list[tuple[Any, ...]]: ...


class _Connection(Protocol):
    def execute(
        self,
        query: str,
        params: Sequence[object] | None = None,
    ) -> _Cursor: ...

    def rollback(self) -> None: ...

    def close(self) -> None: ...


def _missing_t068_surface() -> list[Path]:
    return [path for path in T068_SURFACE if not path.is_file()]


def _require_t068_surface() -> None:
    missing = _missing_t068_surface()
    if missing:
        rendered = ", ".join(str(path.relative_to(REPOSITORY_ROOT)) for path in missing)
        pytest.skip(f"OPS-003 database cases await T068: {rendered}")


def _one(connection: _Connection, query: str, params: Sequence[object] = ()) -> tuple[Any, ...]:
    row = connection.execute(query, params).fetchone()
    assert row is not None, f"query returned no row: {query}"
    return row


def _rows(
    connection: _Connection,
    query: str,
    params: Sequence[object] = (),
) -> list[tuple[Any, ...]]:
    return connection.execute(query, params).fetchall()


def _normalize_sql(definition: object) -> str:
    assert isinstance(definition, str)
    return re.sub(r"\s+", " ", definition.casefold()).strip()


def _sqlstate(error: BaseException) -> str | None:
    candidate = getattr(error, "sqlstate", None)
    return candidate if isinstance(candidate, str) else None


@contextmanager
def _rollback_boundary(connection: _Connection, name: str) -> Iterator[None]:
    assert re.fullmatch(r"[a-z][a-z0-9_]+", name)
    connection.execute(f"SAVEPOINT {name}")
    try:
        yield
    finally:
        connection.execute(f"ROLLBACK TO SAVEPOINT {name}")
        connection.execute(f"RELEASE SAVEPOINT {name}")


def _relation_counts(connection: _Connection) -> dict[str, int]:
    return {
        table: cast(int, _one(connection, f'SELECT COUNT(*) FROM "{table}"')[0])
        for table in STUB_EFFECT_TABLES
    }


@pytest.fixture(scope="module")
def migrated_database() -> Iterator[_Connection]:
    _require_t068_surface()
    dsn = os.environ.get(TEST_DATABASE_ENV, "").strip()
    if not dsn:
        pytest.skip(f"set {TEST_DATABASE_ENV} to an explicit destructive-test-only PostgreSQL DSN")

    psycopg = import_module("psycopg")
    connect = cast(Any, getattr(psycopg, "connect"))
    connection = cast(_Connection, connect(dsn, autocommit=False))
    try:
        connection.execute("SET LOCAL lock_timeout = '5s'")
        connection.execute("SET LOCAL statement_timeout = '20s'")
        migration_sql = MIGRATION_PATH.read_text(encoding="utf-8")
        assert migration_sql.strip(), "T068 migration must not be empty"
        connection.execute(migration_sql)
        yield connection
    finally:
        connection.rollback()
        connection.close()


def test_ops_003_t068_migration_and_database_surface_exist() -> None:
    missing = _missing_t068_surface()
    rendered = [str(path.relative_to(REPOSITORY_ROOT)) for path in missing]
    assert not missing, (
        "OPS-003/T068 requires the production migration and database boundary; "
        f"missing: {rendered!r}"
    )


def test_ops_003_test_harness_is_closed_over_t068_contract_names() -> None:
    _require_t068_surface()
    all_roles = (
        *APPLICATION_ROLES,
        *ABSENT_ROLES,
        PLANNER_VIEW_OWNER,
        COMMIT_FUNCTION_OWNER,
    )
    assert len(all_roles) == len(set(all_roles))
    assert all(re.fullmatch(r"nodetrust_[a-z_]+", role) for role in all_roles)
    assert set(FUNCTION_EXECUTORS) == set(COMMIT_FUNCTION_SIGNATURES)
    assert {name for name, _, _ in STUB_CALLS} == set(COMMIT_FUNCTION_SIGNATURES)
    assert all(executors <= set(APPLICATION_ROLES) for executors in FUNCTION_EXECUTORS.values())
    assert {table for table, _ in DIRECT_DML_DENIAL_CASES} == set(PROTECTED_TABLES)
    for table in PROTECTED_TABLES:
        statements = [sql for candidate, sql in DIRECT_DML_DENIAL_CASES if candidate == table]
        assert {statement.split(maxsplit=1)[0] for statement in statements} == {
            "DELETE",
            "INSERT",
            "UPDATE",
        }


def test_ops_003_database_module_uses_the_production_migration_without_test_bypass() -> None:
    _require_t068_surface()
    source = DATABASE_MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(DATABASE_MODULE_PATH))
    public_callables = [
        node
        for node in tree.body
        if isinstance(node, (ast.AsyncFunctionDef, ast.ClassDef, ast.FunctionDef))
        and not node.name.startswith("_")
    ]
    assert public_callables, "database.py must expose its production application boundary"

    forbidden_name = re.compile(r"(?:^|_)(?:bypass|fixture|seed|test|testing|unsafe)(?:_|$)")
    forbidden: set[str] = set()
    for node in public_callables:
        if forbidden_name.search(node.name.casefold()):
            forbidden.add(node.name)
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
            for argument in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                if forbidden_name.search(argument.arg.casefold()):
                    forbidden.add(f"{node.name}({argument.arg})")
    assert not forbidden, f"database.py exposes a test-only or bypass surface: {sorted(forbidden)}"

    sql_paths = {
        value.value
        for value in ast.walk(tree)
        if isinstance(value, ast.Constant)
        and isinstance(value.value, str)
        and value.value.casefold().endswith(".sql")
    }
    assert sql_paths == {MIGRATION_PATH.name}, (
        "tests and production must apply only the same 0001_contract_spine.sql migration"
    )


def test_ops_003_roles_are_least_privileged_and_untrusted_workers_have_no_role(
    migrated_database: _Connection,
) -> None:
    rows = _rows(
        migrated_database,
        """
        SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls
        FROM pg_catalog.pg_roles
        WHERE rolname = ANY (%s)
        ORDER BY rolname
        """,
        ([*APPLICATION_ROLES, *ABSENT_ROLES],),
    )
    by_name = {cast(str, row[0]): row[1:] for row in rows}
    assert set(APPLICATION_ROLES) <= set(by_name)
    assert not set(ABSENT_ROLES) & set(by_name), (
        "Researcher, Extractor, signer, and a generic Producer must have no PostgreSQL role"
    )
    for role in APPLICATION_ROLES:
        assert by_name[role] == (False, False, False, False, False), (
            f"{role} has a cluster-level privilege or BYPASSRLS"
        )


def test_ops_003_planner_has_exactly_two_views_only_select_grants(
    migrated_database: _Connection,
) -> None:
    schema = cast(str, _one(migrated_database, "SELECT current_schema()::text")[0])
    database_privileges = _one(
        migrated_database,
        """
        SELECT
          has_database_privilege('nodetrust_planner', current_database(), 'CONNECT'),
          has_database_privilege('nodetrust_planner', current_database(), 'CREATE'),
          has_database_privilege('nodetrust_planner', current_database(), 'TEMP')
        """,
    )
    assert database_privileges == (True, False, False)

    grants = _rows(
        migrated_database,
        """
        SELECT grants.table_schema, grants.table_name, grants.privilege_type, relation.relkind
        FROM information_schema.role_table_grants AS grants
        JOIN pg_catalog.pg_namespace AS namespace
          ON namespace.nspname = grants.table_schema
        JOIN pg_catalog.pg_class AS relation
          ON relation.relnamespace = namespace.oid
         AND relation.relname = grants.table_name
        WHERE grants.grantee = 'nodetrust_planner'
        ORDER BY grants.table_schema, grants.table_name, grants.privilege_type
        """,
    )
    assert grants == [(schema, name, "SELECT", "v") for name in PLANNER_VIEWS]


def test_ops_003_planner_views_use_unspoofable_forced_rls(
    migrated_database: _Connection,
) -> None:
    owner = _one(
        migrated_database,
        """
        SELECT rolcanlogin, rolbypassrls, rolinherit
        FROM pg_catalog.pg_roles
        WHERE rolname = 'nodetrust_planner_view_owner'
        """,
    )
    assert owner == (False, False, False), (
        "Planner view owner must be NOLOGIN, NOBYPASSRLS, and NOINHERIT"
    )
    assert (
        _one(
            migrated_database,
            "SELECT pg_has_role('nodetrust_planner', 'nodetrust_planner_view_owner', 'MEMBER')",
        )[0]
        is False
    )

    views = _rows(
        migrated_database,
        """
        SELECT relation.relname, view_owner.rolname,
               COALESCE(relation.reloptions, ARRAY[]::text[]),
               pg_get_viewdef(relation.oid, true)
        FROM pg_catalog.pg_class AS relation
        JOIN pg_catalog.pg_namespace AS namespace ON namespace.oid = relation.relnamespace
        JOIN pg_catalog.pg_roles AS view_owner ON view_owner.oid = relation.relowner
        WHERE namespace.nspname = current_schema()
          AND relation.relkind = 'v'
          AND relation.relname = ANY (%s)
        ORDER BY relation.relname
        """,
        (list(PLANNER_VIEWS),),
    )
    assert [row[0] for row in views] == list(PLANNER_VIEWS)
    for _, view_owner, raw_options, raw_definition in views:
        assert view_owner == PLANNER_VIEW_OWNER
        options = {cast(str, option).casefold() for option in cast(Sequence[object], raw_options)}
        assert {"security_barrier=true", "security_invoker=false"} <= options
        assert "current_setting" not in _normalize_sql(raw_definition)

    rls_tables = _rows(
        migrated_database,
        """
        SELECT relation.relname, relation.relrowsecurity, relation.relforcerowsecurity
        FROM pg_catalog.pg_class AS relation
        JOIN pg_catalog.pg_namespace AS namespace ON namespace.oid = relation.relnamespace
        WHERE namespace.nspname = current_schema()
          AND relation.relname = ANY (%s)
        ORDER BY relation.relname
        """,
        (list(PLANNER_RLS_TABLES),),
    )
    assert rls_tables == [(name, True, True) for name in PLANNER_RLS_TABLES]

    policies = _rows(
        migrated_database,
        """
        SELECT relation.relname, pg_get_expr(rls_policy.polqual, rls_policy.polrelid),
               ARRAY(
                 SELECT policy_role_name.rolname
                 FROM unnest(rls_policy.polroles) AS policy_role(role_oid)
                 JOIN pg_catalog.pg_roles AS policy_role_name
                   ON policy_role_name.oid = policy_role.role_oid
                 ORDER BY policy_role_name.rolname
               )
        FROM pg_catalog.pg_policy AS rls_policy
        JOIN pg_catalog.pg_class AS relation ON relation.oid = rls_policy.polrelid
        JOIN pg_catalog.pg_namespace AS namespace ON namespace.oid = relation.relnamespace
        WHERE namespace.nspname = current_schema()
          AND relation.relname = ANY (%s)
        ORDER BY relation.relname, rls_policy.polname
        """,
        (list(PLANNER_RLS_TABLES),),
    )
    assert len(policies) == 2
    by_table = {
        cast(str, table): (_normalize_sql(qualifier), tuple(cast(Sequence[str], roles)))
        for table, qualifier, roles in policies
    }
    assert set(by_table) == set(PLANNER_RLS_TABLES)
    for qualifier, roles in by_table.values():
        assert roles == (PLANNER_VIEW_OWNER,)
        assert "planner_principal" in qualifier and "session_user" in qualifier
        assert "current_setting" not in qualifier

    claim_policy = by_table["claims"][0]
    assert all(term in claim_policy for term in ("subject_ref", "kind", "resolved", "entity_id"))
    assert "is not null" in claim_policy


def test_ops_003_caller_mutable_settings_cannot_expand_planner_reads(
    migrated_database: _Connection,
) -> None:
    with _rollback_boundary(migrated_database, "planner_spoof"):
        migrated_database.execute("SET LOCAL ROLE nodetrust_planner")
        session_identity, current_identity = _one(
            migrated_database,
            "SELECT session_user::text, current_user::text",
        )
        assert current_identity == PLANNER_ROLE
        assert session_identity != current_identity, (
            "the destructive migration DSN must authenticate independently of the Planner role"
        )

        before = _one(
            migrated_database,
            """
            SELECT
              (SELECT COUNT(*) FROM planner_claim_status),
              (SELECT COUNT(*) FROM planner_run_status)
            """,
        )
        configured = _one(
            migrated_database,
            """
            SELECT
              set_config('nodetrust.role', 'nodetrust_planner', true),
              set_config(
                'nodetrust.assigned_entities',
                '["00000000-0000-4000-8000-000000000001"]',
                true
              )
            """,
        )
        assert configured == (
            "nodetrust_planner",
            '["00000000-0000-4000-8000-000000000001"]',
        )
        after = _one(
            migrated_database,
            """
            SELECT
              (SELECT COUNT(*) FROM planner_claim_status),
              (SELECT COUNT(*) FROM planner_run_status)
            """,
        )
        assert after == before, "caller-controlled GUCs must not change the Planner read set"


def test_ops_003_commit_functions_are_hardened_security_definers_with_exact_acl(
    migrated_database: _Connection,
) -> None:
    functions = _rows(
        migrated_database,
        """
        SELECT
          db_function.oid::bigint,
          db_function.proname,
          ARRAY(
            SELECT pg_catalog.format_type(argument_type, NULL)
            FROM unnest(db_function.proargtypes)
              WITH ORDINALITY AS args(argument_type, position)
            ORDER BY position
          ),
          db_function.prosecdef,
          function_owner.rolname,
          function_owner.rolcanlogin,
          function_owner.rolsuper,
          function_owner.rolbypassrls,
          COALESCE(db_function.proconfig, ARRAY[]::text[])
        FROM pg_catalog.pg_proc AS db_function
        JOIN pg_catalog.pg_namespace AS namespace
          ON namespace.oid = db_function.pronamespace
        JOIN pg_catalog.pg_roles AS function_owner
          ON function_owner.oid = db_function.proowner
        WHERE namespace.nspname = current_schema()
          AND db_function.proname = ANY (%s)
        ORDER BY db_function.proname
        """,
        (list(COMMIT_FUNCTION_SIGNATURES),),
    )
    assert len(functions) == len(COMMIT_FUNCTION_SIGNATURES)
    by_name = {cast(str, row[1]): row for row in functions}
    assert set(by_name) == set(COMMIT_FUNCTION_SIGNATURES)

    for name, expected_arguments in COMMIT_FUNCTION_SIGNATURES.items():
        (
            oid,
            _,
            raw_arguments,
            security_definer,
            owner,
            owner_login,
            owner_superuser,
            owner_bypassrls,
            raw_settings,
        ) = by_name[name]
        assert tuple(cast(Sequence[str], raw_arguments)) == expected_arguments
        assert security_definer is True
        assert owner == COMMIT_FUNCTION_OWNER, (
            "all commit stubs need one auditable owner dedicated to this privilege boundary"
        )
        assert (owner_login, owner_superuser, owner_bypassrls) == (False, False, False)
        settings = [cast(str, value).casefold() for value in cast(Sequence[object], raw_settings)]
        search_path = [value for value in settings if value.startswith("search_path=")]
        assert len(search_path) == 1, f"{name} must pin a SECURITY DEFINER search_path"
        assert "pg_catalog" in search_path[0]
        assert "$user" not in search_path[0] and "pg_temp" not in search_path[0]

        execute_grantees = {
            cast(str, row[0])
            for row in _rows(
                migrated_database,
                """
                SELECT COALESCE(grantee.rolname, 'PUBLIC')
                FROM pg_catalog.pg_proc AS db_function
                CROSS JOIN LATERAL aclexplode(COALESCE(
                  db_function.proacl,
                  acldefault('f', db_function.proowner)
                )) AS acl
                LEFT JOIN pg_catalog.pg_roles AS grantee ON grantee.oid = acl.grantee
                WHERE db_function.oid = %s
                  AND acl.privilege_type = 'EXECUTE'
                """,
                (oid,),
            )
        }
        assert execute_grantees == {
            COMMIT_FUNCTION_OWNER,
            *FUNCTION_EXECUTORS[name],
        }, f"unexpected EXECUTE grant on {name}: {sorted(execute_grantees)!r}"


def test_ops_003_outbox_exists_without_application_write_acl(
    migrated_database: _Connection,
) -> None:
    relation = _one(
        migrated_database,
        """
        SELECT relation.relkind, table_owner.rolname
        FROM pg_catalog.pg_class AS relation
        JOIN pg_catalog.pg_namespace AS namespace ON namespace.oid = relation.relnamespace
        JOIN pg_catalog.pg_roles AS table_owner ON table_owner.oid = relation.relowner
        WHERE namespace.nspname = current_schema()
          AND relation.relname = 'outbox_events'
        """,
    )
    assert relation[0] == "r"
    assert relation[1] not in APPLICATION_ROLES

    acl_rows = _rows(
        migrated_database,
        """
        SELECT COALESCE(grantee.rolname, 'PUBLIC'), acl.privilege_type
        FROM pg_catalog.pg_class AS relation
        CROSS JOIN LATERAL aclexplode(COALESCE(
          relation.relacl,
          acldefault('r', relation.relowner)
        )) AS acl
        LEFT JOIN pg_catalog.pg_roles AS grantee ON grantee.oid = acl.grantee
        JOIN pg_catalog.pg_namespace AS namespace ON namespace.oid = relation.relnamespace
        WHERE namespace.nspname = current_schema()
          AND relation.relname = 'outbox_events'
        """,
    )
    application_acl = {
        (cast(str, role), cast(str, privilege))
        for role, privilege in acl_rows
        if role == "PUBLIC" or role in APPLICATION_ROLES
    }
    assert ("nodetrust_projector", "SELECT") in application_acl
    assert not {
        entry for entry in application_acl if entry[1] in {"DELETE", "INSERT", "TRUNCATE", "UPDATE"}
    }


def test_ops_003_no_application_role_or_public_has_protected_table_dml(
    migrated_database: _Connection,
) -> None:
    acl_rows = _rows(
        migrated_database,
        """
        SELECT
          COALESCE(grantee.rolname, 'PUBLIC'),
          relation.relname,
          acl.privilege_type
        FROM pg_catalog.pg_class AS relation
        JOIN pg_catalog.pg_namespace AS namespace ON namespace.oid = relation.relnamespace
        CROSS JOIN LATERAL aclexplode(COALESCE(
          relation.relacl,
          acldefault('r', relation.relowner)
        )) AS acl
        LEFT JOIN pg_catalog.pg_roles AS grantee ON grantee.oid = acl.grantee
        WHERE namespace.nspname = current_schema()
          AND relation.relname = ANY (%s)
          AND acl.privilege_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')
          AND (acl.grantee = 0 OR grantee.rolname = ANY (%s))
        ORDER BY relation.relname, acl.privilege_type
        """,
        (list(PROTECTED_TABLES), list(APPLICATION_ROLES)),
    )
    assert not acl_rows, f"protected table DML leaked through ACLs: {acl_rows!r}"


@pytest.mark.parametrize(
    ("table", "statement"),
    DIRECT_DML_DENIAL_CASES,
    ids=[
        f"{table}-{statement.split(maxsplit=1)[0].casefold()}"
        for table, statement in DIRECT_DML_DENIAL_CASES
    ],
)
def test_ops_003_committer_cannot_bypass_functions_with_direct_table_dml(
    migrated_database: _Connection,
    table: str,
    statement: str,
) -> None:
    with _rollback_boundary(migrated_database, f"deny_{table}_{statement.split()[0].casefold()}"):
        migrated_database.execute("SET LOCAL ROLE nodetrust_committer")
        with pytest.raises(Exception) as raised:
            migrated_database.execute(statement)
        assert _sqlstate(raised.value) == SQLSTATE_INSUFFICIENT_PRIVILEGE


@pytest.mark.parametrize(
    ("function_name", "authorized_role", "statement"),
    STUB_CALLS,
    ids=[name for name, _, _ in STUB_CALLS],
)
def test_ops_003_authorized_function_stubs_fail_closed_without_side_effects(
    migrated_database: _Connection,
    function_name: str,
    authorized_role: str,
    statement: str,
) -> None:
    before = _relation_counts(migrated_database)
    with _rollback_boundary(migrated_database, f"stub_{function_name}"):
        migrated_database.execute(f"SET LOCAL ROLE {authorized_role}")
        with pytest.raises(Exception) as raised:
            migrated_database.execute(statement)
        assert _sqlstate(raised.value) == SQLSTATE_FEATURE_NOT_SUPPORTED, (
            f"{function_name} must deliberately fail closed until T102 implements behavior"
        )
    assert _relation_counts(migrated_database) == before


def test_ops_003_fact_and_evidence_constraints_are_database_enforced(
    migrated_database: _Connection,
) -> None:
    constraint_rows = _rows(
        migrated_database,
        """
        SELECT relation.relname, db_constraint.conname, db_constraint.contype,
               pg_get_constraintdef(db_constraint.oid, true)
        FROM pg_catalog.pg_constraint AS db_constraint
        JOIN pg_catalog.pg_class AS relation ON relation.oid = db_constraint.conrelid
        JOIN pg_catalog.pg_namespace AS namespace ON namespace.oid = relation.relnamespace
        WHERE namespace.nspname = current_schema()
          AND relation.relname IN ('fact_versions', 'evidence_spans')
        ORDER BY relation.relname, db_constraint.conname
        """,
    )
    constraints = {
        (cast(str, table), cast(str, name)): (cast(str, kind), _normalize_sql(definition))
        for table, name, kind, definition in constraint_rows
    }
    for name, required_terms in FACT_CHECK_CONSTRAINTS.items():
        kind, definition = constraints[("fact_versions", name)]
        assert kind == "c"
        assert all(term in definition for term in required_terms)

    exclusion_kind, exclusion = constraints[("fact_versions", "no_overlapping_belief")]
    assert exclusion_kind == "x"
    assert "fact_id" in exclusion
    assert "tstzrange" in exclusion and "&&" in exclusion

    span_kind, span_order = constraints[("evidence_spans", "span_order")]
    assert span_kind == "c"
    assert "end_offset" in span_order and "start_offset" in span_order
    assert ">" in span_order

    translated_checks = [
        definition
        for (table, _), (kind, definition) in constraints.items()
        if table == "evidence_spans" and kind == "c" and "translated_text" in definition
    ]
    assert translated_checks, (
        "INV-035 requires translated evidence to retain original language/script/text provenance"
    )
    translated_definition = " ".join(translated_checks)
    for required in (
        "original_language",
        "original_script",
        "translated_text",
        "translation_provenance",
    ):
        assert required in translated_definition

    fact_evidence_junctions = _rows(
        migrated_database,
        """
        SELECT
          source.relname,
          BOOL_AND(
            CASE WHEN target.relname = 'evidence_spans'
              THEN db_constraint.confdeltype = 'r'
              ELSE TRUE
            END
          ),
          ARRAY_AGG(DISTINCT target.relname ORDER BY target.relname)
        FROM pg_catalog.pg_constraint AS db_constraint
        JOIN pg_catalog.pg_class AS source ON source.oid = db_constraint.conrelid
        JOIN pg_catalog.pg_class AS target ON target.oid = db_constraint.confrelid
        JOIN pg_catalog.pg_namespace AS namespace ON namespace.oid = source.relnamespace
        WHERE namespace.nspname = current_schema()
          AND db_constraint.contype = 'f'
          AND source.relname = 'fact_evidence'
          AND target.relname IN ('evidence_spans', 'fact_versions')
        GROUP BY source.relname
        HAVING COUNT(DISTINCT target.relname) = 2
        ORDER BY source.relname
        """,
    )
    assert len(fact_evidence_junctions) == 1, (
        "facts require one explicit fact-version/evidence junction"
    )
    _, evidence_delete_restricted, targets = fact_evidence_junctions[0]
    assert evidence_delete_restricted is True
    assert tuple(cast(Sequence[str], targets)) == ("evidence_spans", "fact_versions")
