"""Deployment parity for the accepted PostgreSQL capability identities."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import psycopg
from nodetrust_storage import api_port, production_roles
from psycopg import sql

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
COMPOSE_PATH = REPOSITORY_ROOT / "compose.yaml"
API_DATABASE_SECRET = "nodetrust_api_database_password"
API_RUNTIME_ENTRYPOINT_PATH = (
    REPOSITORY_ROOT / "infra/containers/python-service/runtime-entrypoint.sh"
)

# Imported, not re-declared — see test_production_role_ports.py's matching comment.
SERVICE_DATABASE_ROLES = {
    "api": api_port._API_ROLE,
    "committer": production_roles._COMMITTER_ROLE,
    "planner": production_roles._PLANNER_ROLE,
    "projector": production_roles._PROJECTOR_ROLE,
}
ACCEPTED_RUNTIME_ROLES = {
    *SERVICE_DATABASE_ROLES.values(),
    "nodetrust_judge",
}
BOOTSTRAP_ROLE = "nodetrust_bootstrap"
FORBIDDEN_DATABASE_ROLES = {
    "nodetrust_extractor",
    "nodetrust_planner_read_only",
    "nodetrust_producer",
    "nodetrust_research_worker",
    "nodetrust_researcher",
    "nodetrust_signer",
}
DATABASELESS_PROCESS_NAMES = {
    "claimset-signer",
    "extractor",
    "producer",
    "research-worker",
    "researcher",
    "signer",
}
DATABASE_ENVIRONMENT_KEY = re.compile(
    r"(?:^|_)(?:DATABASE|DB|PG|POSTGRES)(?:_|$)|DATABASE_URL|DSN", re.IGNORECASE
)
DATABASE_SECRET_NAME = re.compile(r"(?:database|postgres|db).*(?:password|dsn|url)", re.IGNORECASE)
POSTGRES_URL = re.compile(r"^postgres(?:ql)?://", re.IGNORECASE)
POSTGRES_URL_IDENTITY = re.compile(r"^postgres(?:ql)?://(?P<role>[^:/@?#]+)", re.IGNORECASE)
INFRA_ENTRY_POINT = re.compile(r"(?P<path>infra/postgres/[A-Za-z0-9_./-]+)")
SQL_LITERAL_PASSWORD = re.compile(r"\bPASSWORD\s+['\"][^'$:][^'\"]+['\"]", re.IGNORECASE)
PROVISIONER_MARKER = re.compile(
    r"(?:provision[^\s]{0,40}role|role[^\s]{0,40}provision|"
    r"(?:database|postgres)[-_ ]role[-_ ]bootstrap)",
    re.IGNORECASE,
)


def _compose_config() -> dict[str, Any]:
    command = [
        "docker",
        "compose",
        "--project-directory",
        str(REPOSITORY_ROOT),
        "-f",
        str(COMPOSE_PATH),
        "config",
        "--format",
        "json",
        "--no-interpolate",
    ]
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as error:
        raise AssertionError("Docker Compose is required to verify compose.yaml") from error
    assert completed.returncode == 0, (
        "compose.yaml must render without credentials or interpolation:\n" + completed.stderr
    )
    try:
        document = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise AssertionError("Docker Compose did not return its normalized JSON model") from error
    assert isinstance(document, dict), "the normalized Compose model must be an object"
    return cast(dict[str, Any], document)


def _mapping(value: object, label: str) -> Mapping[str, Any]:
    assert isinstance(value, Mapping), f"{label} must be a mapping"
    return value


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, Mapping):
        for key, child in value.items():
            yield str(key)
            yield from _strings(child)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for child in value:
            yield from _strings(child)
    elif isinstance(value, str):
        yield value


def _service_execution_text(service_name: object, service: Mapping[str, Any]) -> str:
    execution_surface = {
        "name": service_name,
        "command": service.get("command"),
        "entrypoint": service.get("entrypoint"),
        "image": service.get("image"),
        "build": service.get("build"),
    }
    return " ".join(_strings(execution_surface))


def _environment(service: Mapping[str, Any]) -> Mapping[str, Any]:
    environment = service.get("environment", {})
    assert isinstance(environment, Mapping), "service environment must be a mapping"
    return environment


def _database_identities(service: Mapping[str, Any]) -> set[str]:
    identities: set[str] = set()
    for key, raw_value in _environment(service).items():
        if not isinstance(raw_value, str):
            continue
        if key in {"NODETRUST_DATABASE_ROLE", "POSTGRES_USER"}:
            identities.add(raw_value)
        if DATABASE_ENVIRONMENT_KEY.search(str(key)) and POSTGRES_URL.match(raw_value):
            match = POSTGRES_URL_IDENTITY.match(raw_value)
            if match is not None:
                identities.add(match.group("role"))
    return identities


def _service_role(service_name: str, service: Mapping[str, Any]) -> str:
    raw_role = _environment(service).get("NODETRUST_ROLE", service_name)
    return str(raw_role).strip().casefold().replace("_", "-")


def _depends_on(service: Mapping[str, Any]) -> Mapping[str, Any]:
    dependencies = service.get("depends_on", {})
    assert isinstance(dependencies, Mapping), "depends_on must use the long mapping form"
    return dependencies


def _mounted_secret_names(service: Mapping[str, Any]) -> set[str]:
    raw_secrets = service.get("secrets", [])
    if isinstance(raw_secrets, Mapping):
        return {str(name) for name in raw_secrets}
    if not isinstance(raw_secrets, Sequence) or isinstance(raw_secrets, (str, bytes, bytearray)):
        return set()
    names: set[str] = set()
    for item in raw_secrets:
        if isinstance(item, str):
            names.add(item)
        elif isinstance(item, Mapping) and isinstance(item.get("source"), str):
            names.add(str(item["source"]))
    return names


def _required_test_dsn() -> str:
    dsn = os.environ.get("NODETRUST_TEST_DATABASE_URL", "").strip()
    assert dsn, (
        "NODETRUST_TEST_DATABASE_URL is required for the non-skippable PG17 "
        "deployment-identity and Planner RLS proof"
    )
    return dsn


def _assert_postgres_17(connection: psycopg.Connection[Any]) -> None:
    version = connection.execute("SHOW server_version_num").fetchone()
    assert version is not None
    major = int(version[0]) // 10_000
    assert major == 17, f"deployment parity requires PostgreSQL 17, found major {major}"


def _assert_migrations_present(connection: psycopg.Connection[Any]) -> None:
    rows = connection.execute(
        """
        SELECT name, to_regclass('public.' || name) IS NOT NULL
        FROM unnest(ARRAY[
            'claims', 'research_runs', 'planner_claim_status', 'planner_run_status'
        ]) AS required(name)
        """
    ).fetchall()
    missing = [str(name) for name, present in rows if not present]
    assert not missing, (
        "NODETRUST_TEST_DATABASE_URL must identify a database with completed migrations; "
        f"missing relations: {missing}"
    )


def _view_count(connection: psycopg.Connection[Any], view_name: str) -> int:
    row = connection.execute(
        sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(view_name))
    ).fetchone()
    assert row is not None
    return int(row[0])


def test_compose_uses_only_canonical_database_roles_and_keeps_producers_handle_free() -> None:
    compose = _compose_config()
    services = _mapping(compose.get("services"), "services")
    problems: list[str] = []

    for service_name, raw_service in services.items():
        service = _mapping(raw_service, f"services.{service_name}")
        identities = _database_identities(service)
        service_role = _service_role(str(service_name), service)

        if service_role in DATABASELESS_PROCESS_NAMES:
            forbidden_env = [
                str(key)
                for key in _environment(service)
                if DATABASE_ENVIRONMENT_KEY.search(str(key))
            ]
            forbidden_secrets = [
                name for name in _mounted_secret_names(service) if DATABASE_SECRET_NAME.search(name)
            ]
            networks = service.get("networks", {})
            network_names = set(networks) if isinstance(networks, Mapping) else set(networks or [])
            dependencies = set(_depends_on(service))
            if identities or forbidden_env or forbidden_secrets:
                problems.append(f"{service_name} is provisioned a database handle")
            if "postgres-data" in network_names or "postgres" in dependencies:
                problems.append(f"{service_name} can reach or depends on PostgreSQL")

        observability_roles: set[str] = set()
        if service_name in {"langfuse", "langfuse-worker", "langfuse-postgres"}:
            assert set(service.get("networks", [])) == {"observability-egress"}
            assert "postgres" not in _depends_on(service)
            observability_roles = {"langfuse"}
        unknown = identities - ACCEPTED_RUNTIME_ROLES - {BOOTSTRAP_ROLE} - observability_roles
        if unknown:
            problems.append(f"{service_name} names non-contract database roles: {sorted(unknown)}")
        forbidden = identities & FORBIDDEN_DATABASE_ROLES
        if forbidden:
            problems.append(f"{service_name} names forbidden database roles: {sorted(forbidden)}")
        if BOOTSTRAP_ROLE in identities and service_name not in {
            "postgres",
            "database-migrations",
            "database-role-provisioner",
        }:
            problems.append(f"{service_name} receives the deployment bootstrap identity")

    for service_name, expected_role in SERVICE_DATABASE_ROLES.items():
        raw_service = services.get(service_name)
        if not isinstance(raw_service, Mapping):
            problems.append(f"missing required {service_name} service")
            continue
        actual = _database_identities(raw_service)
        if service_name == "api":
            api_environment = _environment(raw_service)
            if actual:
                problems.append(
                    "api must not expose its process-local database DSN through Compose"
                )
            if _mounted_secret_names(raw_service) != {API_DATABASE_SECRET}:
                problems.append("api must mount exactly the shared API database password secret")
            if any(
                key in api_environment
                for key in (
                    "NODETRUST_API_DATABASE_URL",
                    "NODETRUST_DATABASE_URL",
                    "NODETRUST_API_DATABASE_PASSWORD",
                )
            ):
                problems.append("api must not receive a legacy or independent database environment")
            entrypoint = API_RUNTIME_ENTRYPOINT_PATH.read_text(encoding="utf-8")
            if (
                "/run/secrets/nodetrust_api_database_password" not in entrypoint
                or "postgresql://nodetrust_api:" not in entrypoint
            ):
                problems.append(
                    "api identity must derive process-locally from its shared secret as nodetrust_api"
                )
            continue
        if actual != {expected_role}:
            problems.append(
                f"{service_name} must authenticate only as {expected_role}, found {sorted(actual)}"
            )

    assert not problems, "Compose database identity contract failed:\n- " + "\n- ".join(problems)


def test_compose_provisions_secret_backed_logins_after_migrations_idempotently() -> None:
    compose = _compose_config()
    services = _mapping(compose.get("services"), "services")
    top_level_secrets = _mapping(compose.get("secrets", {}), "secrets")

    migration_services = {
        str(name)
        for name, raw_service in services.items()
        if isinstance(raw_service, Mapping)
        and "migrat" in _service_execution_text(name, raw_service).casefold()
    }
    provisioners = {
        str(name): _mapping(raw_service, f"services.{name}")
        for name, raw_service in services.items()
        if isinstance(raw_service, Mapping)
        and PROVISIONER_MARKER.search(_service_execution_text(name, raw_service)) is not None
    }

    assert len(migration_services) == 1, (
        "Compose must declare one finite database migration service before role provisioning"
    )
    assert len(provisioners) == 1, (
        "Compose must declare one finite post-migration database-role provisioner"
    )
    provisioner_name, provisioner = next(iter(provisioners.items()))
    migration_name = next(iter(migration_services))

    dependency = _depends_on(provisioner).get(migration_name)
    assert isinstance(dependency, Mapping), (
        f"{provisioner_name} must depend on {migration_name} using the long form"
    )
    assert dependency.get("condition") == "service_completed_successfully", (
        "database role LOGIN provisioning must run only after successful migrations"
    )

    mounted_secrets = _mounted_secret_names(provisioner)
    assert mounted_secrets, "the database role provisioner must mount Compose secrets"
    assert mounted_secrets <= set(top_level_secrets), (
        "every provisioner secret must be declared by Compose"
    )
    for service_name in SERVICE_DATABASE_ROLES:
        matching = {
            name
            for name in mounted_secrets
            if service_name in name.casefold() and "password" in name.casefold()
        }
        assert len(matching) == 1, (
            f"{service_name} must have one dedicated password secret mounted in the provisioner"
        )

    provisioner_text = " ".join(_strings(provisioner))
    entry_points = {
        match.group("path").rstrip("'\",:]")
        for match in INFRA_ENTRY_POINT.finditer(provisioner_text)
    }
    assert len(entry_points) == 1, (
        "the provisioner command must name one owner-scoped entry point under infra/postgres/"
    )
    entry_point = REPOSITORY_ROOT / next(iter(entry_points))
    assert entry_point.is_file(), f"database role provisioner entry point is missing: {entry_point}"

    bootstrap_assets = {entry_point} | {
        path
        for path in entry_point.parent.rglob("*")
        if path.is_file() and path.suffix in {".py", ".sh", ".sql"}
    }
    bootstrap_text = "\n".join(
        path.read_text(encoding="utf-8") for path in sorted(bootstrap_assets)
    )
    normalized_bootstrap = bootstrap_text.casefold()
    assert "/run/secrets" in bootstrap_text, (
        "runtime-role passwords must be read from mounted secret files"
    )
    assert "alter role" in normalized_bootstrap and "login" in normalized_bootstrap, (
        "provisioning must idempotently ALTER the migration-created roles to LOGIN"
    )
    for role in SERVICE_DATABASE_ROLES.values():
        assert role in bootstrap_text, f"provisioner does not name canonical role {role}"
    assert SQL_LITERAL_PASSWORD.search(bootstrap_text) is None, (
        "the database role provisioner must not embed a SQL password literal"
    )

    for service_name in SERVICE_DATABASE_ROLES:
        runtime_service = _mapping(services.get(service_name), f"services.{service_name}")
        runtime_dependency = _depends_on(runtime_service).get(provisioner_name)
        assert isinstance(runtime_dependency, Mapping), (
            f"{service_name} must wait for successful runtime-role provisioning"
        )
        assert runtime_dependency.get("condition") == "service_completed_successfully"


def test_live_pg17_has_secret_provisioned_canonical_login_roles() -> None:
    dsn = _required_test_dsn()

    with psycopg.connect(dsn, autocommit=True) as connection:
        _assert_postgres_17(connection)
        _assert_migrations_present(connection)
        rows = connection.execute(
            """
            SELECT rolname, rolcanlogin, rolpassword IS NOT NULL
            FROM pg_catalog.pg_authid
            WHERE rolname = ANY(%s)
            ORDER BY rolname
            """,
            (list(SERVICE_DATABASE_ROLES.values()),),
        ).fetchall()

    observed = {
        str(name): (bool(can_login), bool(has_password)) for name, can_login, has_password in rows
    }
    assert set(observed) == set(SERVICE_DATABASE_ROLES.values()), (
        "every canonical Compose database role must exist after migrations and provisioning"
    )
    unusable = {role: state for role, state in observed.items() if state != (True, True)}
    assert not unusable, (
        f"canonical Compose roles must be secret-backed LOGIN principals; invalid roles: {unusable}"
    )


def test_live_planner_rls_uses_session_user_and_ignores_caller_settings() -> None:
    dsn = _required_test_dsn()
    planner_role = SERVICE_DATABASE_ROLES["planner"]

    with psycopg.connect(dsn, autocommit=True) as admin:
        _assert_postgres_17(admin)
        _assert_migrations_present(admin)
        planner_state = admin.execute(
            "SELECT rolcanlogin, rolbypassrls, rolsuper FROM pg_roles WHERE rolname = %s",
            (planner_role,),
        ).fetchone()
        owner_state = admin.execute(
            """
            SELECT rolcanlogin, rolbypassrls, rolsuper
            FROM pg_roles
            WHERE rolname = 'nodetrust_planner_view_owner'
            """
        ).fetchone()
        assert owner_state == (False, False, False), (
            "the Planner view owner must be NOLOGIN, NOBYPASSRLS, and non-superuser"
        )

        table_security: dict[str, tuple[bool, bool]] = {
            str(name): (bool(row_security), bool(force_row_security))
            for name, row_security, force_row_security in admin.execute(
                """
                SELECT relname, relrowsecurity, relforcerowsecurity
                FROM pg_class
                WHERE relname IN ('claims', 'research_runs')
                """
            ).fetchall()
        }
        assert table_security == {
            "claims": (True, True),
            "research_runs": (True, True),
        }, "Planner base relations must enable and force row-level security"

        policies = admin.execute(
            """
            SELECT tablename, roles, qual
            FROM pg_policies
            WHERE tablename IN ('claims', 'research_runs')
              AND 'nodetrust_planner_view_owner' = ANY(roles)
            ORDER BY tablename, policyname
            """
        ).fetchall()
        assert {str(row[0]) for row in policies} == {"claims", "research_runs"}
        for table_name, policy_roles, qualification in policies:
            normalized = str(qualification).casefold()
            assert "nodetrust_planner_view_owner" in list(policy_roles), (
                f"{table_name} RLS policy must apply to the constrained view owner"
            )
            assert "session_user" in normalized, (
                f"{table_name} RLS policy must authorize with immutable session_user"
            )
            assert "current_setting" not in normalized and "current_user" not in normalized, (
                f"{table_name} RLS policy must not trust caller-mutable identity inputs"
            )

        view_rows = admin.execute(
            """
            SELECT c.relname, r.rolname, c.reloptions
            FROM pg_class AS c
            JOIN pg_roles AS r ON r.oid = c.relowner
            WHERE c.relname IN ('planner_claim_status', 'planner_run_status')
              AND c.relkind = 'v'
            """
        ).fetchall()
        assert len(view_rows) == 2
        for view_name, owner, raw_options in view_rows:
            options = set(raw_options or [])
            assert owner == "nodetrust_planner_view_owner"
            assert "security_barrier=true" in options
            assert "security_invoker=false" in options, (
                f"{view_name} must use its forced-RLS, non-login owner"
            )

        admin.execute(sql.SQL("SET SESSION AUTHORIZATION {}").format(sql.Identifier(planner_role)))
        try:
            before = tuple(
                _view_count(admin, view) for view in ("planner_claim_status", "planner_run_status")
            )
            spoofed_principal = "nodetrust_planner_view_owner"
            admin.execute(
                "SELECT set_config('nodetrust.planner_principal', %s, false)",
                (spoofed_principal,),
            )
            identity = admin.execute(
                """
                SELECT session_user, current_user,
                       current_setting('nodetrust.planner_principal', true)
                """
            ).fetchone()
            assert identity == (planner_role, planner_role, spoofed_principal), (
                "a caller setting may change, but cannot spoof PostgreSQL session_user"
            )
            after = tuple(
                _view_count(admin, view) for view in ("planner_claim_status", "planner_run_status")
            )
            assert after == before, "caller-set identity data must not change Planner-visible rows"
        finally:
            admin.execute("RESET SESSION AUTHORIZATION")

        assert planner_state == (True, False, False), (
            "nodetrust_planner must be a LOGIN role without superuser or BYPASSRLS"
        )
