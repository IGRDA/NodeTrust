"""PostgreSQL migration discovery and application helpers."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import psycopg
from psycopg import Connection
from psycopg.pq import TransactionStatus

_MIGRATION_ROOT: Final = Path(__file__).resolve().parents[2] / "migrations" / "versions"
_MIGRATIONS: Final = (
    "0001_contract_spine.sql",
    "0002_m1_knowledge.sql",
    "0003_m1_delta_history.sql",
    "0004_m1_read_models.sql",
    "0005_api_projection_parity.sql",
    "0006_completed_run_citation_projection.sql",
    "0007_api_role_read_boundary.sql",
    "0008_authoritative_migration_recovery.sql",
    "0009_citation_content_projection.sql",
    "0010_m1_artifact_assembly_input.sql",
    "0011_citation_chain_index.sql",
    "0012_governed_evidence_deletion_boundary.sql",
    "0013_governed_evidence_deletion_transaction.sql",
    "0014_experiment_registry.sql",
    "0015_ops_007_gcs_primary_recovery.sql",
    "0016_ops_007_opaque_gcs_generations.sql",
    "0017_entity_aliases.sql",
    "0018_commit_aliases.sql",
    "0019_api_entity_search.sql",
    "0020_commit_gleif_seed.sql",
    "0021_api_entity_neighborhood.sql",
    "0022_mvp_search_metadata.sql",
    "0023_gleif_seed_idempotency.sql",
    "0024_gleif_seed_profile_lifecycle.sql",
    "0025_gleif_seed_temporal_unknown.sql",
    "0026_predicate_registry.sql",
    "0027_entity_type_ctr_001.sql",
    "0028_commit_corpus_batch.sql",
    "0029_workspace_read_models.sql",
    "0030_commit_corpus_batch_sources.sql",
    "0031_search_register_context.sql",
    "0032_edge_carries_share.sql",
    "0033_commit_claimset_ctr_001.sql",
    "0034_registry_core_vocabulary.sql",
    "0035_canonical_source_identity.sql",
    "0036_commit_corpus_delta.sql",
    "0037_temporal_corpus_snapshot.sql",
    "0038_search_belief_time.sql",
    "0039_review_cases.sql",
    "0040_experiment_registry_doors.sql",
    "0041_prepared_knowledge_changes.sql",
    "0042_intelligence.sql",
    "0043_source_mention_candidates.sql",
    "0044_knowledge_preview_names.sql",
    "0045_document_capture_identity.sql",
    "0046_search_snapshot_per_document.sql",
    "0047_committer_entity_names.sql",
    "0048_committer_fact_state.sql",
)
_LEDGER: Final = "public.nodetrust_schema_migrations"
_MIGRATION_LOCK_ID: Final = 5_641_496_753_527_891_025
_SAVEPOINT: Final = "nodetrust_apply_migrations"

DbConnection = Connection[Any]


class MigrationError(RuntimeError):
    """A credential-safe failure to validate or apply the storage migration set."""


@dataclass(frozen=True, slots=True)
class MigrationReport:
    """The exact migration prefix observed and suffix applied by one invocation."""

    applied_versions: tuple[str, ...]
    existing_versions: tuple[str, ...]
    current: bool


@dataclass(frozen=True, slots=True)
class _Migration:
    version: str
    sha256: str
    sql: str


def migration_paths() -> tuple[Path, ...]:
    """Return the accepted migration set in deterministic application order."""

    return tuple(_MIGRATION_ROOT / filename for filename in _MIGRATIONS)


def _migration_set() -> tuple[_Migration, ...]:
    paths = migration_paths()
    if paths != tuple(sorted(paths, key=lambda path: path.name)):
        raise MigrationError("migration-set-invalid")
    if len({path.name for path in paths}) != len(paths):
        raise MigrationError("migration-set-invalid")

    migrations: list[_Migration] = []
    for path in paths:
        try:
            content = path.read_bytes()
            migration_sql = content.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            raise MigrationError("migration-set-invalid") from None
        if not content.strip():
            raise MigrationError("migration-set-invalid")
        migrations.append(
            _Migration(
                version=path.name,
                sha256=hashlib.sha256(content).hexdigest(),
                sql=migration_sql,
            )
        )
    return tuple(migrations)


def _create_ledger(connection: DbConnection) -> None:
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {_LEDGER} (
            version text PRIMARY KEY,
            sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{{64}}$'),
            applied_at timestamp with time zone NOT NULL DEFAULT statement_timestamp()
        )
        """
    )


def _existing_prefix(
    connection: DbConnection,
    migrations: tuple[_Migration, ...],
) -> tuple[str, ...]:
    rows = connection.execute(f"SELECT version, sha256 FROM {_LEDGER} ORDER BY version").fetchall()
    existing = tuple((str(row[0]), str(row[1])) for row in rows)
    expected_by_version = {migration.version: migration.sha256 for migration in migrations}

    if any(
        version in expected_by_version and sha256 != expected_by_version[version]
        for version, sha256 in existing
    ):
        raise MigrationError("migration-checksum-drift")

    expected_prefix = tuple(
        (migration.version, migration.sha256) for migration in migrations[: len(existing)]
    )
    if existing != expected_prefix:
        raise MigrationError("migration-history-not-prefix")
    return tuple(version for version, _ in existing)


def _apply_migration_set(
    connection: DbConnection,
    migrations: tuple[_Migration, ...],
) -> MigrationReport:
    connection.execute("SELECT pg_catalog.pg_advisory_xact_lock(%s)", (_MIGRATION_LOCK_ID,))
    _create_ledger(connection)
    existing = _existing_prefix(connection, migrations)
    suffix = migrations[len(existing) :]

    for migration in suffix:
        connection.execute(migration.sql)
        connection.execute(
            f"INSERT INTO {_LEDGER} (version, sha256) VALUES (%s, %s)",
            (migration.version, migration.sha256),
        )

    return MigrationReport(
        applied_versions=tuple(migration.version for migration in suffix),
        existing_versions=existing,
        current=True,
    )


def _apply_to_caller_connection(
    connection: DbConnection,
    migrations: tuple[_Migration, ...],
) -> MigrationReport:
    status = connection.info.transaction_status
    if status not in (TransactionStatus.IDLE, TransactionStatus.INTRANS):
        raise MigrationError("migration-transaction-invalid")

    if status is TransactionStatus.IDLE:
        connection.execute("BEGIN")
    connection.execute(f"SAVEPOINT {_SAVEPOINT}")
    try:
        report = _apply_migration_set(connection, migrations)
    except MigrationError:
        connection.execute(f"ROLLBACK TO SAVEPOINT {_SAVEPOINT}")
        connection.execute(f"RELEASE SAVEPOINT {_SAVEPOINT}")
        raise
    except (OSError, UnicodeError, psycopg.Error):
        connection.execute(f"ROLLBACK TO SAVEPOINT {_SAVEPOINT}")
        connection.execute(f"RELEASE SAVEPOINT {_SAVEPOINT}")
        raise MigrationError("migration-application-failed") from None
    connection.execute(f"RELEASE SAVEPOINT {_SAVEPOINT}")
    return report


def apply_migrations(target: str | DbConnection) -> MigrationReport:
    """Validate and apply only the suffix after the database's exact migration prefix."""

    migrations = _migration_set()
    if isinstance(target, str):
        try:
            with psycopg.connect(target) as connection:
                return _apply_migration_set(connection, migrations)
        except MigrationError:
            raise
        except (OSError, UnicodeError, psycopg.Error):
            raise MigrationError("migration-application-failed") from None
    return _apply_to_caller_connection(target, migrations)


__all__ = [
    "MigrationError",
    "MigrationReport",
    "apply_migrations",
    "migration_paths",
]
