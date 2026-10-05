"""Ordered CON-008 deletion orchestration over a privileged storage port."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Callable, Protocol, cast
from uuid import UUID

import psycopg


class _DeletionResult(Protocol):
    def fetchone(self) -> object | None: ...


class _DeletionConnection(Protocol):
    def execute(self, query: object, params: object = None) -> _DeletionResult: ...

    def close(self) -> None: ...


_DeletionConnector = Callable[..., _DeletionConnection]
_AUDIT_REQUIRED_FIELDS = frozenset(
    {
        "schema_version",
        "deletion_audit_id",
        "status",
        "authority",
        "authority_validated_at",
        "requested_at",
        "completed_at",
        "dependency_set",
        "dependency_digest",
        "affected_fact_ids",
        "replacement_evidence_ids",
        "re_decisions",
        "closed_beliefs",
        "audit_manifest_digest",
        "prohibited_content_absent",
        "invalidated_checkpoints",
        "clean_replacement_checkpoint",
        "policy_version",
        "operator_identity",
    }
)
_PROHIBITED_AUDIT_FIELDS = frozenset(
    {
        "bytes",
        "quoted_text",
        "raw_content",
        "blob_ref",
        "content_digest",
        "locator",
        "embedding",
        "ciphertext",
    }
)


class GovernedDeletionStorage(Protocol):
    """The only authority able to validate, re-decide, and delete retained evidence."""

    def validate_deletion_authority(self, authority: Mapping[str, object]) -> None: ...

    def freeze_deletion_target(self, evidence_id: str) -> None: ...

    def derive_deletion_closure(self, evidence_id: str) -> Mapping[str, object]: ...

    def redecide_accepted_dependents(self, fact_ids: tuple[str, ...]) -> None: ...

    def invalidate_recovery_checkpoints(self, checkpoint_ids: tuple[str, ...]) -> None: ...

    def publish_clean_replacement_checkpoint(self) -> str: ...

    def delete_prohibited_content(self, evidence_id: str) -> None: ...


class GovernedEvidenceDeletionWorkflow:
    """Enforce the irreversible deletion order without accepting caller closure claims."""

    def __init__(self, *, storage: GovernedDeletionStorage) -> None:
        self._storage = storage

    def delete(
        self,
        *,
        evidence_id: str,
        authority: Mapping[str, object],
        replacement_evidence_ids: Sequence[str] = (),
    ) -> Mapping[str, object]:
        """Validate, derive, re-decide, invalidate, replace, and only then delete."""

        if not isinstance(evidence_id, str) or not evidence_id:
            raise ValueError("evidence_id must be nonblank")
        self._storage.validate_deletion_authority(authority)
        self._storage.freeze_deletion_target(evidence_id)
        closure = self._storage.derive_deletion_closure(evidence_id)
        fact_ids = _identifiers(closure.get("fact_ids"), label="storage fact_ids")
        checkpoint_ids = _identifiers(
            closure.get("checkpoint_ids"), label="storage checkpoint_ids"
        )
        replacements = _identifiers(
            replacement_evidence_ids, label="replacement_evidence_ids"
        )
        self._storage.redecide_accepted_dependents(fact_ids)
        self._storage.invalidate_recovery_checkpoints(checkpoint_ids)
        clean_checkpoint_id = self._storage.publish_clean_replacement_checkpoint()
        if not isinstance(clean_checkpoint_id, str) or not clean_checkpoint_id:
            raise RuntimeError("storage did not publish a clean replacement checkpoint")
        self._storage.delete_prohibited_content(evidence_id)
        return MappingProxyType(
            {
                "authority_validated": True,
                "frozen": True,
                "dependency_closure_derived_from_storage": True,
                "dependency_closure_complete": True,
                "all_accepted_dependents_re_decided": True,
                "accepted_fact_ids_without_support": [],
                "re_decisions": list(fact_ids),
                "replacement_evidence_ids": list(replacements),
                "invalidated_recovery_checkpoint_ids": list(checkpoint_ids),
                "clean_replacement_checkpoint_id": clean_checkpoint_id,
                "deleted": True,
            }
        )

    def direct_delete(self, evidence_id: str) -> None:
        """Reject the forbidden table/blob shortcut explicitly."""

        del evidence_id
        raise PermissionError("direct evidence deletion is forbidden; use governed deletion")


@dataclass(slots=True)
class PostgresGovernedEvidenceDeletionWorkflow:
    """DSN-owned client for the sole privileged CON-008 database operation."""

    _connection: _DeletionConnection = field(repr=False)

    def __repr__(self) -> str:
        return "PostgresGovernedEvidenceDeletionWorkflow(connection=governed)"

    def close(self) -> None:
        """Release the private database connection without exposing its DSN."""

        self._connection.close()

    def delete(
        self,
        evidence_id: UUID,
        authority: Mapping[str, object],
        replacement_evidence_ids: Sequence[UUID] = (),
    ) -> Mapping[str, object]:
        """Invoke the SECURITY DEFINER transaction with a closed content-safe request."""

        if not isinstance(evidence_id, UUID):
            raise TypeError("evidence_id must be a UUID")
        if not isinstance(authority, Mapping):
            raise TypeError("authority must be a mapping")
        replacements = _uuid_strings(replacement_evidence_ids)
        request = {
            "authority": dict(authority),
            "evidence_id": str(evidence_id),
            "replacement_evidence_ids": replacements,
        }
        try:
            row = self._connection.execute(
                """
                SELECT public.governed_delete_evidence(%s::jsonb)
                /* public.governed_delete_evidence(jsonb) */
                """,
                (json.dumps(request, sort_keys=True, separators=(",", ":")),),
            ).fetchone()
        except Exception:
            rollback = getattr(self._connection, "rollback", None)
            if callable(rollback):
                try:
                    rollback()
                except Exception:
                    pass
            raise RuntimeError("governed deletion request was rejected") from None
        audit = _content_safe_audit(_result_value(row))
        commit = getattr(self._connection, "commit", None)
        if callable(commit):
            try:
                commit()
            except Exception:
                rollback = getattr(self._connection, "rollback", None)
                if callable(rollback):
                    try:
                        rollback()
                    except Exception:
                        pass
                raise RuntimeError("governed deletion transaction could not commit") from None
        return audit


def create_governed_evidence_deletion_workflow(
    dsn: str,
    *,
    connector: _DeletionConnector = cast(_DeletionConnector, psycopg.connect),
) -> PostgresGovernedEvidenceDeletionWorkflow:
    """Create the closed PostgreSQL deletion boundary; no table access is exposed."""

    if not isinstance(dsn, str) or not dsn.strip():
        raise ValueError("deletion workflow requires a database DSN")
    try:
        connection = connector(dsn)
    except Exception:
        raise RuntimeError("governed deletion database connection failed") from None
    return PostgresGovernedEvidenceDeletionWorkflow(connection)


def _uuid_strings(values: Sequence[UUID]) -> list[str]:
    if isinstance(values, str | bytes):
        raise TypeError("replacement_evidence_ids must be UUIDs")
    result: list[str] = []
    for value in values:
        if not isinstance(value, UUID):
            raise TypeError("replacement_evidence_ids must be UUIDs")
        result.append(str(value))
    if len(result) != len(set(result)):
        raise ValueError("replacement_evidence_ids must be distinct")
    return result


def _result_value(row: object | None) -> object:
    if row is None:
        raise RuntimeError("governed deletion function returned no audit")
    if isinstance(row, Mapping):
        return row
    try:
        return cast(Sequence[object], row)[0]
    except (IndexError, KeyError, TypeError):
        raise RuntimeError("governed deletion function returned an invalid audit") from None


def _content_safe_audit(value: object) -> Mapping[str, object]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            raise RuntimeError("governed deletion function returned invalid audit JSON") from None
    if not isinstance(value, Mapping):
        raise RuntimeError("governed deletion function returned an invalid audit")
    audit = {str(key): item for key, item in value.items()}
    if set(audit) != _AUDIT_REQUIRED_FIELDS:
        raise RuntimeError("governed deletion function returned a non-closed audit")
    if _PROHIBITED_AUDIT_FIELDS & set(audit):
        raise RuntimeError("governed deletion function returned prohibited content")
    if audit["status"] != "completed":
        raise RuntimeError("governed deletion function did not finish auditing")
    if not isinstance(audit["deletion_audit_id"], str) or not audit["deletion_audit_id"]:
        raise RuntimeError("governed deletion audit identity is invalid")
    if not isinstance(audit["completed_at"], str) or not audit["completed_at"]:
        raise RuntimeError("governed deletion audit timestamp is invalid")
    if not isinstance(audit["audit_manifest_digest"], str) or not audit["audit_manifest_digest"]:
        raise RuntimeError("governed deletion audit manifest identity is invalid")
    if audit["prohibited_content_absent"] is not True:
        raise RuntimeError("governed deletion audit did not prove prohibited content absence")
    return MappingProxyType(audit)


def _identifiers(value: object, *, label: str) -> tuple[str, ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise ValueError(f"{label} must be a storage-derived sequence")
    identifiers = tuple(item for item in value if isinstance(item, str) and item)
    if len(identifiers) != len(value):
        raise ValueError(f"{label} must contain nonblank identifiers")
    return identifiers


__all__ = [
    "GovernedDeletionStorage",
    "GovernedEvidenceDeletionWorkflow",
    "PostgresGovernedEvidenceDeletionWorkflow",
    "create_governed_evidence_deletion_workflow",
]
