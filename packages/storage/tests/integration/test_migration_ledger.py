"""T301 RED contract for exact, resumable PostgreSQL migration identity."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, cast
from uuid import uuid4

import psycopg
import pytest
from psycopg import Connection, sql
from psycopg.conninfo import make_conninfo

_LEDGER = "public.nodetrust_schema_migrations"
_REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
_M1_CONFIGS = (
    _REPOSITORY_ROOT / "experiments/configs/m1-synthetic.json",
    _REPOSITORY_ROOT / "experiments/configs/m1-live.json",
)
_APPLICATION_ROLES = (
    "nodetrust_api",
    "nodetrust_committer",
    "nodetrust_planner",
    "nodetrust_projector",
)
_OWNER_ROLES = (
    "nodetrust_commit_function_owner",
    "nodetrust_planner_view_owner",
)


class _MigrationReport(Protocol):
    applied_versions: Sequence[str]
    existing_versions: Sequence[str]
    current: bool


class _StorageSurface(Protocol):
    MigrationError: type[Exception]

    def apply_migrations(self, target: str | Connection[Any]) -> _MigrationReport: ...


@dataclass(frozen=True, slots=True)
class _MigrationIdentity:
    version: str
    sha256: str
    path: Path


def _surface() -> _StorageSurface:
    package = importlib.import_module("nodetrust_storage")
    missing = [name for name in ("apply_migrations",) if not hasattr(package, name)]
    assert not missing, "T301 requires a public migration surface: " + ", ".join(missing)
    return cast(_StorageSurface, package)


def _identities(surface: _StorageSurface) -> tuple[_MigrationIdentity, ...]:
    del surface
    repository = importlib.import_module("nodetrust_storage.repositories")
    migration_paths = getattr(repository, "migration_paths", None)
    assert callable(migration_paths), "T301 requires deterministic storage migration discovery"
    paths = tuple(cast(Sequence[Path], migration_paths()))
    assert paths
    assert paths == tuple(sorted(paths, key=lambda path: path.name))
    assert len({path.name for path in paths}) == len(paths)
    return tuple(
        _MigrationIdentity(
            version=path.name,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            path=path,
        )
        for path in paths
    )


@contextmanager
def _isolated_database() -> Iterator[str]:
    base_url = os.environ.get("NODETRUST_TEST_DATABASE_URL", "").strip()
    if not base_url:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for T301 PostgreSQL tests")
    admin_url = make_conninfo(base_url, dbname="postgres")
    database_name = f"nodetrust_t301_{uuid4().hex}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))
    database_url = make_conninfo(base_url, dbname=database_name)
    try:
        yield database_url
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database_name))
            )


def _ledger_rows(database_url: str) -> tuple[tuple[str, str], ...]:
    with psycopg.connect(database_url) as connection:
        rows = connection.execute(
            f"SELECT version, sha256 FROM {_LEDGER} ORDER BY version"
        ).fetchall()
    return tuple((cast(str, row[0]), cast(str, row[1])) for row in rows)


def _assert_report(
    report: _MigrationReport,
    *,
    applied: Sequence[str],
    existing: Sequence[str],
) -> None:
    assert tuple(report.applied_versions) == tuple(applied)
    assert tuple(report.existing_versions) == tuple(existing)
    assert report.current is True
    with pytest.raises((AttributeError, TypeError)):
        setattr(report, "current", False)


def test_ops_003_t301_fresh_install_records_every_exact_migration_digest_in_order() -> None:
    surface = _surface()
    identities = _identities(surface)
    expected = tuple((item.version, item.sha256) for item in identities)

    with _isolated_database() as database_url:
        report = surface.apply_migrations(database_url)

        assert _ledger_rows(database_url) == expected
        _assert_report(
            report,
            applied=tuple(item.version for item in identities),
            existing=(),
        )


def test_ops_004_t301_repeat_application_is_an_exact_reported_no_op() -> None:
    surface = _surface()
    identities = _identities(surface)
    versions = tuple(item.version for item in identities)

    with _isolated_database() as database_url:
        first = surface.apply_migrations(database_url)
        before = _ledger_rows(database_url)
        second = surface.apply_migrations(database_url)

        assert _ledger_rows(database_url) == before
        _assert_report(first, applied=versions, existing=())
        _assert_report(second, applied=(), existing=versions)


def test_ops_004_t301_closed_configs_name_the_latest_ordered_migration() -> None:
    identities = _identities(_surface())
    expected_version = identities[-1].path.stem.replace("_", "-")

    for config_path in _M1_CONFIGS:
        config = json.loads(config_path.read_text(encoding="utf-8"))
        assert config["storage"]["migration_version"] == expected_version, (
            f"{config_path.relative_to(_REPOSITORY_ROOT)} must identify the latest "
            "migration applied by nodetrust_storage"
        )


def test_ops_003_t301_changed_applied_migration_is_refused_without_advancing() -> None:
    surface = _surface()
    identities = _identities(surface)

    with _isolated_database() as database_url:
        surface.apply_migrations(database_url)
        with psycopg.connect(database_url) as connection:
            connection.execute(
                f"UPDATE {_LEDGER} SET sha256 = %s WHERE version = %s",
                ("0" * 64, identities[0].version),
            )

        with pytest.raises(surface.MigrationError, match="^migration-checksum-drift$"):
            surface.apply_migrations(database_url)

        rows = _ledger_rows(database_url)
        assert rows[0] == (identities[0].version, "0" * 64)
        assert tuple(version for version, _ in rows) == tuple(item.version for item in identities)


def test_ops_003_t301_an_interrupted_exact_prefix_resumes_only_the_suffix() -> None:
    surface = _surface()
    identities = _identities(surface)
    split = max(1, len(identities) // 2)
    prefix = identities[:split]
    suffix = identities[split:]

    with _isolated_database() as database_url:
        with psycopg.connect(database_url) as connection:
            _create_ledger(connection)
            for item in prefix:
                connection.execute(item.path.read_text(encoding="utf-8"))
                connection.execute(
                    f"INSERT INTO {_LEDGER} (version, sha256) VALUES (%s, %s)",
                    (item.version, item.sha256),
                )

        report = surface.apply_migrations(database_url)

        assert _ledger_rows(database_url) == tuple(
            (item.version, item.sha256) for item in identities
        )
        _assert_report(
            report,
            applied=tuple(item.version for item in suffix),
            existing=tuple(item.version for item in prefix),
        )


def test_ops_003_t301_non_prefix_or_unknown_history_is_refused() -> None:
    surface = _surface()
    identities = _identities(surface)
    assert len(identities) >= 2

    with _isolated_database() as database_url:
        with psycopg.connect(database_url) as connection:
            _create_ledger(connection)
            connection.execute(
                f"INSERT INTO {_LEDGER} (version, sha256) VALUES (%s, %s)",
                (identities[1].version, identities[1].sha256),
            )

        with pytest.raises(surface.MigrationError, match="^migration-history-not-prefix$"):
            surface.apply_migrations(database_url)

        assert _ledger_rows(database_url) == ((identities[1].version, identities[1].sha256),)


def test_ops_003_t301_existing_application_logins_survive_owner_bootstrap() -> None:
    surface = _surface()
    all_roles = (*_APPLICATION_ROLES, *_OWNER_ROLES)
    base_url = os.environ.get("NODETRUST_TEST_DATABASE_URL", "").strip()
    if not base_url:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for T301 PostgreSQL tests")
    admin_url = make_conninfo(base_url, dbname="postgres")
    original = _role_login_states(admin_url, all_roles)
    assert set(original) == set(all_roles), "T301 prerequisites must create canonical roles"

    try:
        with _isolated_database() as database_url:
            with psycopg.connect(database_url) as connection:
                for role in all_roles:
                    connection.execute(sql.SQL("ALTER ROLE {} LOGIN").format(sql.Identifier(role)))
                surface.apply_migrations(connection)
                observed = _role_login_states(connection, all_roles)
                assert all(observed[role] for role in _APPLICATION_ROLES)
                assert all(not observed[role] for role in _OWNER_ROLES)
                connection.rollback()
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            for role, can_login in original.items():
                state = sql.SQL("LOGIN") if can_login else sql.SQL("NOLOGIN")
                admin.execute(sql.SQL("ALTER ROLE {} {}").format(sql.Identifier(role), state))


def _create_ledger(connection: Connection[Any]) -> None:
    connection.execute(
        f"""
        CREATE TABLE {_LEDGER} (
            version text PRIMARY KEY,
            sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{{64}}$'),
            applied_at timestamp with time zone NOT NULL DEFAULT statement_timestamp()
        )
        """
    )


def _role_login_states(
    target: str | Connection[Any],
    roles: Sequence[str],
) -> dict[str, bool]:
    if isinstance(target, str):
        with psycopg.connect(target) as connection:
            return _role_login_states(connection, roles)
    rows = target.execute(
        "SELECT rolname, rolcanlogin FROM pg_catalog.pg_roles WHERE rolname = ANY(%s)",
        (list(roles),),
    ).fetchall()
    return {cast(str, row[0]): cast(bool, row[1]) for row in rows}
