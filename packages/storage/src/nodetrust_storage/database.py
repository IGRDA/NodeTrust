"""Production boundary for applying the PostgreSQL contract-spine migration."""

from __future__ import annotations

from pathlib import Path
from typing import Final, Protocol

MIGRATION_FILENAME: Final = "0001_contract_spine.sql"
_MIGRATION_PATH = (
    Path(__file__).resolve().parents[2] / "migrations" / "versions" / MIGRATION_FILENAME
)


class SqlExecutor(Protocol):
    """Minimum connection capability needed to apply a migration."""

    def execute(self, query: str) -> object:
        """Execute SQL inside the caller-owned transaction."""


def contract_spine_path() -> Path:
    """Return the installed contract-spine migration path."""
    return _MIGRATION_PATH


def load_contract_spine() -> str:
    """Load the production contract-spine migration without changing database state."""
    migration = contract_spine_path().read_text(encoding="utf-8")
    if not migration.strip():
        raise RuntimeError("the contract-spine migration is empty")
    return migration


def apply_contract_spine(connection: SqlExecutor) -> None:
    """Apply the spine inside a transaction whose lifecycle belongs to the caller."""
    connection.execute(load_contract_spine())


__all__ = [
    "SqlExecutor",
    "apply_contract_spine",
    "contract_spine_path",
    "load_contract_spine",
]
