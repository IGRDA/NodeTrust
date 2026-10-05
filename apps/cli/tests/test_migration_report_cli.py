from __future__ import annotations

import ast
import importlib
import json
import traceback
from io import StringIO
from pathlib import Path
from typing import NoReturn

import nodetrust_storage
import pytest
from nodetrust_cli import main
from nodetrust_cli.runtime import RuntimeCommandError, RuntimeServices
from nodetrust_storage import MigrationError, MigrationReport

_DATABASE_URL = "postgresql://migration_operator:do-not-disclose@db.example/nodetrust"


def _return_report(
    monkeypatch: pytest.MonkeyPatch,
    report: MigrationReport,
) -> list[str]:
    observed_targets: list[str] = []

    def apply_migrations(target: str) -> MigrationReport:
        observed_targets.append(target)
        return report

    monkeypatch.setenv("NODETRUST_DATABASE_URL", _DATABASE_URL)
    monkeypatch.setattr(nodetrust_storage, "apply_migrations", apply_migrations)
    return observed_targets


def _raise_migration_error(
    monkeypatch: pytest.MonkeyPatch,
    error: MigrationError,
) -> None:
    def apply_migrations(_target: str) -> NoReturn:
        raise error

    monkeypatch.setenv("NODETRUST_DATABASE_URL", _DATABASE_URL)
    monkeypatch.setattr(nodetrust_storage, "apply_migrations", apply_migrations)


def _assert_credential_safe_refusal(error: RuntimeCommandError) -> None:
    rendered = "".join(traceback.format_exception(error))

    assert str(error) == "migration-refused"
    assert error.__cause__ is None
    assert error.__context__ is None
    assert "do-not-disclose" not in rendered
    assert _DATABASE_URL not in rendered
    assert "42P07" not in rendered


def test_migration_output_reports_the_exact_applied_suffix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = MigrationReport(
        applied_versions=("0007-api-read-boundary", "0008-authoritative-ledger"),
        existing_versions=("0001-bootstrap", "0002-core"),
        current=True,
    )
    observed_targets = _return_report(monkeypatch, report)

    result = RuntimeServices().migrate_database()

    assert result == {
        "status": "applied",
        "applied_versions": ["0007-api-read-boundary", "0008-authoritative-ledger"],
        "existing_versions": ["0001-bootstrap", "0002-core"],
        "current": True,
    }
    assert observed_targets == [_DATABASE_URL]


def test_migration_output_distinguishes_an_already_current_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = MigrationReport(
        applied_versions=(),
        existing_versions=("0001-bootstrap", "0008-authoritative-ledger"),
        current=True,
    )
    _return_report(monkeypatch, report)

    result = RuntimeServices().migrate_database()

    assert result == {
        "status": "current",
        "applied_versions": [],
        "existing_versions": ["0001-bootstrap", "0008-authoritative-ledger"],
        "current": True,
    }


def test_installed_db_migrate_command_emits_the_public_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = MigrationReport(
        applied_versions=("0008-authoritative-ledger",),
        existing_versions=("0001-bootstrap",),
        current=True,
    )
    _return_report(monkeypatch, report)
    stdout = StringIO()
    stderr = StringIO()

    exit_code = main(["db", "migrate"], stdout=stdout, stderr=stderr)

    assert exit_code == 0
    assert json.loads(stdout.getvalue()) == {
        "status": "applied",
        "applied_versions": ["0008-authoritative-ledger"],
        "existing_versions": ["0001-bootstrap"],
        "current": True,
    }
    assert stderr.getvalue() == ""


@pytest.mark.parametrize("applied_versions", [(), ("0008-authoritative-ledger",)])
def test_non_current_migration_reports_are_refused_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
    applied_versions: tuple[str, ...],
) -> None:
    report = MigrationReport(
        applied_versions=applied_versions,
        existing_versions=("0001-bootstrap",),
        current=False,
    )
    _return_report(monkeypatch, report)

    with pytest.raises(RuntimeCommandError) as raised:
        RuntimeServices().migrate_database()

    _assert_credential_safe_refusal(raised.value)


def test_storage_migration_refusal_does_not_expose_its_message_or_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _raise_migration_error(
        monkeypatch,
        MigrationError(
            "migration failed for "
            "postgresql://migration_operator:do-not-disclose@db.example/nodetrust"
        ),
    )

    with pytest.raises(RuntimeCommandError) as raised:
        RuntimeServices().migrate_database()

    _assert_credential_safe_refusal(raised.value)


def test_installed_db_migrate_command_exposes_only_the_refusal_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _raise_migration_error(
        monkeypatch,
        MigrationError(
            "migration failed for "
            "postgresql://migration_operator:do-not-disclose@db.example/nodetrust"
        ),
    )
    stdout = StringIO()
    stderr = StringIO()

    exit_code = main(["db", "migrate"], stdout=stdout, stderr=stderr)

    assert exit_code == 1
    assert stdout.getvalue() == ""
    assert stderr.getvalue() == "migration-refused\n"


def test_duplicate_table_sqlstate_is_not_inferred_to_mean_current(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class LegacyDuplicateTableError(MigrationError):
        sqlstate = "42P07"

    _raise_migration_error(
        monkeypatch,
        LegacyDuplicateTableError(
            "duplicate table at "
            "postgresql://migration_operator:do-not-disclose@db.example/nodetrust"
        ),
    )

    with pytest.raises(RuntimeCommandError) as raised:
        RuntimeServices().migrate_database()

    _assert_credential_safe_refusal(raised.value)


def test_cli_source_has_no_postgresql_internal_import_or_sqlstate_heuristic() -> None:
    package = importlib.import_module("nodetrust_cli")
    package_file = package.__file__
    assert package_file is not None
    package_root = Path(package_file).resolve().parent
    violations: list[str] = []

    for source_path in sorted(package_root.glob("*.py")):
        tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                violations.extend(
                    f"{source_path.name}:{node.lineno}:{alias.name}"
                    for alias in node.names
                    if alias.name == "psycopg" or alias.name.startswith("psycopg.")
                )
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module == "psycopg" or module.startswith("psycopg."):
                    violations.append(f"{source_path.name}:{node.lineno}:{module}")
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "import_module"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
                and (node.args[0].value == "psycopg" or node.args[0].value.startswith("psycopg."))
            ):
                violations.append(f"{source_path.name}:{node.lineno}:{node.args[0].value}")
            elif isinstance(node, ast.Constant) and node.value == "42P07":
                violations.append(f"{source_path.name}:{node.lineno}:42P07")

    assert violations == []
