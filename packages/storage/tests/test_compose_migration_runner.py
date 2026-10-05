"""T303 RED contract for the deployed PostgreSQL migration runner.

The Compose image supplies ``psql`` while the host test environment supplies
``psycopg``.  The small shim below implements only the psql control statements
used by the deployment entrypoint, so these tests exercise the real shell
runner and real PostgreSQL transactions without requiring a host psql binary.
"""

from __future__ import annotations

import hashlib
import importlib
import os
import re
import shutil
import subprocess
import textwrap
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import psycopg
import pytest
from psycopg import Connection, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_RUNNER = _REPOSITORY_ROOT / "infra/postgres/apply-migrations.sh"
_LEDGER = "public.nodetrust_schema_migrations"


def _migration_paths() -> tuple[Path, ...]:
    repository = importlib.import_module("nodetrust_storage.repositories")
    operation = getattr(repository, "migration_paths", None)
    assert callable(operation), "T303 requires the accepted ordered migration identity"
    paths = tuple(cast(Sequence[Path], operation()))
    assert paths
    return paths


def _migration_identities() -> tuple[tuple[str, str], ...]:
    paths = _migration_paths()
    assert paths == tuple(sorted(paths, key=lambda path: path.name))
    return tuple((path.name, hashlib.sha256(path.read_bytes()).hexdigest()) for path in paths)


def test_ops_005_compose_runner_exactly_locks_the_public_migration_chain() -> None:
    """Compose must apply the same closed chain as the public storage repository."""
    script = _RUNNER.read_text(encoding="utf-8")
    identities = _migration_identities()
    expected = tuple(
        (index, name, digest, f"migration_{name[:4]}_sha", f"apply_{name[:4]}")
        for index, (name, digest) in enumerate(identities, start=1)
    )

    assert tuple(name for _, name, _, _, _ in expected)[-1] == "0014_experiment_registry.sql"
    assert f'if [ "$actual_migration_count" -ne {len(expected)} ]; then' in script

    variable_rows = tuple(
        re.findall(r"^(migration_\d{4}_sha)=([0-9a-f]{64})$", script, flags=re.MULTILINE)
    )
    assert variable_rows == tuple((variable, digest) for _, _, digest, variable, _ in expected)

    case_rows = tuple(
        re.findall(
            r"^        (\d{4}_[a-z0-9_]+\.sql)\) expected_sha256=\$(migration_\d{4}_sha) ;;$",
            script,
            flags=re.MULTILINE,
        )
    )
    assert case_rows == tuple((name, variable) for _, name, _, variable, _ in expected)

    ledger_rows = tuple(
        (
            int(ordinal),
            name,
            variable,
        )
        for ordinal, name, variable in re.findall(
            r"""^    printf '%s\\n' "    \((\d+), '([^']+)', '\$(migration_\d{4}_sha)'\)[,;]"$""",
            script,
            flags=re.MULTILINE,
        )
    )
    assert ledger_rows == tuple((ordinal, name, variable) for ordinal, name, _, variable, _ in expected)

    prefix_rows = tuple(
        (int(ordinal), flag)
        for ordinal, flag in re.findall(
            r"^    printf '%s\\n' '       applied_count < (\d+) AS (apply_\d{4})[,]?'$",
            script,
            flags=re.MULTILINE,
        )
    )
    assert prefix_rows == tuple((ordinal, flag) for ordinal, _, _, _, flag in expected)

    emitted_rows = tuple(
        re.findall(
            r'^    emit_migration (apply_\d{4}) (\d{4}_[a-z0-9_]+\.sql) "\$(migration_\d{4}_sha)"$',
            script,
            flags=re.MULTILINE,
        )
    )
    assert emitted_rows == tuple((flag, name, variable) for _, name, _, variable, flag in expected)

    assert 'for migration_path in "$migrations_dir"/*.sql; do' in script
    assert 'if [ ! -f "$migration_path" ]; then' in script
    assert "accepted SQL migration set is incomplete" in script
    assert "unapproved SQL migration: $migration_name" in script
    assert 'migration_sha256=$(sha256sum "$migration_path")' in script
    assert 'if [ "$migration_sha256" != "$expected_sha256" ]; then' in script
    assert "migration identity mismatch: $migration_name" in script
    assert "row_number() OVER (ORDER BY version)::integer AS ordinal" in script
    assert "OR actual.version <> expected.version" in script
    assert "OR actual.sha256 <> expected.sha256" in script


@contextmanager
def _isolated_database() -> Iterator[str]:
    base_url = os.environ.get("NODETRUST_TEST_DATABASE_URL", "").strip()
    if not base_url:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for T303 PostgreSQL tests")
    admin_url = make_conninfo(base_url, dbname="postgres")
    database_name = f"nodetrust_t303_{uuid4().hex}"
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
        exists = connection.execute("SELECT pg_catalog.to_regclass(%s)", (_LEDGER,)).fetchone()
        if exists is None or exists[0] is None:
            return ()
        rows = connection.execute(
            f"SELECT version, sha256 FROM {_LEDGER} ORDER BY version"
        ).fetchall()
    return tuple((cast(str, row[0]), cast(str, row[1])) for row in rows)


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


_PSQL_SHIM = r"""#!/usr/bin/env python3
from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg


class Quit(Exception):
    def __init__(self, code: int) -> None:
        self.code = code


def truthy(value: object) -> bool:
    return str(value).strip().casefold() in {"1", "on", "t", "true", "yes"}


def main() -> int:
    required_options = {"--no-psqlrc", "--single-transaction"}
    if not required_options.issubset(sys.argv[1:]):
        print("required psql safety options are absent", file=sys.stderr)
        return 64
    database_url = os.environ["NODETRUST_TEST_PSQL_DSN"]
    trace_path = Path(os.environ["NODETRUST_TEST_PSQL_IR_TRACE"])
    trace_path.write_text("", encoding="utf-8")
    connection = psycopg.connect(database_url)
    variables: dict[str, object] = {}
    active = [True]
    conditions: list[bool] = []
    statement: list[str] = []
    on_error_stop = False

    def execute(sql_text: str, *, capture: bool = False) -> None:
        cursor = connection.execute(sql_text)
        if not capture:
            return
        row = cursor.fetchone()
        if row is None or cursor.description is None:
            raise RuntimeError("gset query returned no row")
        variables.update(
            {column.name: value for column, value in zip(cursor.description, row, strict=True)}
        )

    try:
        for raw_line in sys.stdin:
            stripped = raw_line.strip()
            if not stripped:
                continue
            if stripped.startswith("\\if "):
                name = stripped.removeprefix("\\if ").strip().removeprefix(":")
                condition = truthy(variables.get(name, False))
                conditions.append(condition)
                active.append(active[-1] and condition)
                continue
            if stripped == "\\else":
                if not conditions or len(active) < 2:
                    raise RuntimeError("unmatched else")
                active[-1] = active[-2] and not conditions[-1]
                continue
            if stripped == "\\endif":
                if not conditions or len(active) < 2:
                    raise RuntimeError("unmatched endif")
                conditions.pop()
                active.pop()
                continue
            if stripped.startswith("\\set "):
                if stripped == "\\set ON_ERROR_STOP on":
                    on_error_stop = True
                continue
            if stripped.startswith("\\echo "):
                if active[-1]:
                    print(stripped.removeprefix("\\echo "))
                continue
            if stripped.startswith("\\quit"):
                if active[-1]:
                    fields = stripped.split()
                    raise Quit(int(fields[1]) if len(fields) == 2 else 0)
                continue
            if stripped.startswith("\\ir "):
                if active[-1]:
                    migration_path = Path(stripped.removeprefix("\\ir "))
                    with trace_path.open("a", encoding="utf-8") as trace:
                        trace.write(f"{migration_path.name}\n")
                    execute(migration_path.read_text(encoding="utf-8"))
                continue
            if not active[-1]:
                continue

            if "\\gset" in stripped:
                before, marker, after = stripped.partition("\\gset")
                if not marker or after.strip():
                    raise RuntimeError("unsupported gset form")
                statement.append(before)
                execute("\n".join(statement), capture=True)
                statement.clear()
                continue

            statement.append(raw_line)
            if stripped.endswith(";"):
                execute("".join(statement))
                statement.clear()

        if statement or conditions or len(active) != 1 or not on_error_stop:
            raise RuntimeError("incomplete psql input")
        connection.commit()
        return 0
    except Quit as requested:
        connection.rollback()
        return requested.code
    except Exception:
        connection.rollback()
        print("migration execution failed", file=sys.stderr)
        return 1
    finally:
        connection.close()


raise SystemExit(main())
"""


def _run_deployed_runner(
    database_url: str,
    tmp_path: Path,
    *,
    migrations_dir: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    assert _RUNNER.is_file()
    selected_migrations = _migration_paths()[0].parent if migrations_dir is None else migrations_dir
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    psql = bin_dir / "psql"
    psql.write_text(textwrap.dedent(_PSQL_SHIM), encoding="utf-8")
    psql.chmod(0o700)
    environment = os.environ.copy()
    environment.update(
        {
            "NODETRUST_MIGRATIONS_DIR": str(selected_migrations),
            "NODETRUST_TEST_PSQL_DSN": database_url,
            "NODETRUST_TEST_PSQL_IR_TRACE": str(tmp_path / "psql-ir-trace.txt"),
            "PATH": f"{bin_dir}{os.pathsep}{environment.get('PATH', '')}",
        }
    )
    return subprocess.run(
        ("/bin/sh", str(_RUNNER)),
        cwd=_REPOSITORY_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60.0,
    )


def _executed_migrations(run_root: Path) -> tuple[str, ...]:
    trace = run_root / "psql-ir-trace.txt"
    if not trace.is_file():
        return ()
    return tuple(line for line in trace.read_text(encoding="utf-8").splitlines() if line)


def _assert_safe_failure(result: subprocess.CompletedProcess[str], database_url: str) -> None:
    assert result.returncode != 0
    output = f"{result.stdout}\n{result.stderr}"
    password = conninfo_to_dict(database_url).get("password")
    assert database_url not in output
    if isinstance(password, str) and password:
        assert password not in output
    assert "traceback" not in output.casefold()


def test_ops_003_fresh_and_repeated_deployed_runs_match_the_public_identity(
    tmp_path: Path,
) -> None:
    expected = _migration_identities()
    with _isolated_database() as database_url:
        first_root = tmp_path / "first"
        first = _run_deployed_runner(database_url, first_root)
        assert first.returncode == 0, first.stderr
        assert _ledger_rows(database_url) == expected
        assert _executed_migrations(first_root) == tuple(version for version, _ in expected)

        second_root = tmp_path / "second"
        second = _run_deployed_runner(database_url, second_root)
        assert second.returncode == 0, second.stderr
        assert _ledger_rows(database_url) == expected
        assert _executed_migrations(second_root) == ()


def test_ops_003_deployed_runner_resumes_only_an_exact_interrupted_prefix(
    tmp_path: Path,
) -> None:
    paths = _migration_paths()
    identities = _migration_identities()
    split = max(1, len(paths) // 2)
    with _isolated_database() as database_url:
        with psycopg.connect(database_url) as connection:
            _create_ledger(connection)
            for path, (version, digest) in zip(paths[:split], identities[:split], strict=True):
                connection.execute(path.read_text(encoding="utf-8"))
                connection.execute(
                    f"INSERT INTO {_LEDGER} (version, sha256) VALUES (%s, %s)",
                    (version, digest),
                )

        result = _run_deployed_runner(database_url, tmp_path)

        assert result.returncode == 0, result.stderr
        assert _ledger_rows(database_url) == identities
        assert _executed_migrations(tmp_path) == tuple(path.name for path in paths[split:])


def test_ops_003_deployed_runner_rejects_checksum_drift_without_advancing(
    tmp_path: Path,
) -> None:
    paths = _migration_paths()
    identities = _migration_identities()
    with _isolated_database() as database_url:
        with psycopg.connect(database_url) as connection:
            connection.execute(paths[0].read_text(encoding="utf-8"))
            _create_ledger(connection)
            connection.execute(
                f"INSERT INTO {_LEDGER} (version, sha256) VALUES (%s, %s)",
                (identities[0][0], "0" * 64),
            )
        before = _ledger_rows(database_url)

        refused_root = tmp_path / "refused"
        refused = _run_deployed_runner(database_url, refused_root)

        _assert_safe_failure(refused, database_url)
        assert _ledger_rows(database_url) == before
        assert _executed_migrations(refused_root) == ()


def test_ops_003_deployed_runner_rejects_an_accepted_non_prefix_before_execution(
    tmp_path: Path,
) -> None:
    identities = _migration_identities()
    accepted_hole = (identities[1],)
    with _isolated_database() as database_url:
        with psycopg.connect(database_url) as connection:
            _create_ledger(connection)
            connection.execute(
                f"INSERT INTO {_LEDGER} (version, sha256) VALUES (%s, %s)",
                accepted_hole[0],
            )

        refused = _run_deployed_runner(database_url, tmp_path)

        _assert_safe_failure(refused, database_url)
        assert _ledger_rows(database_url) == accepted_hole
        assert _executed_migrations(tmp_path) == ()


def test_ops_003_deployed_runner_rejects_history_that_is_not_an_exact_prefix(
    tmp_path: Path,
) -> None:
    unknown = ("9998_unknown.sql", "f" * 64)
    with _isolated_database() as database_url:
        with psycopg.connect(database_url) as connection:
            _create_ledger(connection)
            connection.execute(f"INSERT INTO {_LEDGER} (version, sha256) VALUES (%s, %s)", unknown)

        refused = _run_deployed_runner(database_url, tmp_path)

        _assert_safe_failure(refused, database_url)
        assert _ledger_rows(database_url) == (unknown,)
        assert _executed_migrations(tmp_path) == ()


def test_ops_003_deployed_runner_rejects_unaccepted_sql_files(
    tmp_path: Path,
) -> None:
    source = _migration_paths()[0].parent
    copied = tmp_path / "migrations"
    shutil.copytree(source, copied)
    (copied / "9999_unaccepted.sql").write_text("SELECT 1;\n", encoding="utf-8")

    with _isolated_database() as database_url:
        refused = _run_deployed_runner(
            database_url,
            tmp_path / "runner",
            migrations_dir=copied,
        )

        _assert_safe_failure(refused, database_url)
        assert _ledger_rows(database_url) == ()
        assert _executed_migrations(tmp_path / "runner") == ()


def test_ops_003_failed_suffix_is_atomic_and_never_reported_current(tmp_path: Path) -> None:
    paths = _migration_paths()
    identities = _migration_identities()
    split = 2

    with _isolated_database() as database_url:
        with psycopg.connect(database_url) as connection:
            _create_ledger(connection)
            for path, (version, digest) in zip(paths[:split], identities[:split], strict=True):
                connection.execute(path.read_text(encoding="utf-8"))
                connection.execute(
                    f"INSERT INTO {_LEDGER} (version, sha256) VALUES (%s, %s)",
                    (version, digest),
                )
            connection.execute("CREATE TABLE public.api_run_status (sentinel integer)")
        before = _ledger_rows(database_url)
        with psycopg.connect(database_url) as connection:
            assert connection.execute(
                "SELECT pg_catalog.to_regclass('public.absence_observations')"
            ).fetchone() == (None,)

        runner_root = tmp_path / "runner"
        failed = _run_deployed_runner(database_url, runner_root)

        _assert_safe_failure(failed, database_url)
        assert _ledger_rows(database_url) == before
        with psycopg.connect(database_url) as connection:
            assert connection.execute(
                "SELECT pg_catalog.to_regclass('public.absence_observations')"
            ).fetchone() == (None,)
        assert _executed_migrations(runner_root)[:2] == (
            paths[split].name,
            paths[split + 1].name,
        )
