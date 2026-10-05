"""T214 red CON-008 contract for an injected governed deletion storage port."""

from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module
from typing import Any, cast

import pytest

_EVIDENCE_ID = "11111111-1111-4111-8111-111111111111"
_FACT_ID = "22222222-2222-4222-8222-222222222222"
_REPLACEMENT_ID = "33333333-3333-4333-8333-333333333333"
_AUTHORITY = {"kind": "binding_license", "reference": "LIC-2026-09", "validated_at": "2026-09-09T12:00:00Z"}


class _RecordingDeletionStorage:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def validate_deletion_authority(self, authority: Mapping[str, object]) -> None:
        self.calls.append("validate_authority")
        assert authority == _AUTHORITY

    def freeze_deletion_target(self, evidence_id: str) -> None:
        self.calls.append("freeze")
        assert evidence_id == _EVIDENCE_ID

    def derive_deletion_closure(self, evidence_id: str) -> Mapping[str, object]:
        self.calls.append("derive_closure")
        assert evidence_id == _EVIDENCE_ID
        return {
            "fact_ids": [_FACT_ID],
            "accepted_fact_ids": [_FACT_ID],
            "checkpoint_ids": [],
            "recovery_checkpoint_ids": [],
        }

    def redecide_accepted_dependents(self, fact_ids: tuple[str, ...]) -> None:
        self.calls.append("redecide")
        assert fact_ids == (_FACT_ID,)

    def invalidate_recovery_checkpoints(self, checkpoint_ids: tuple[str, ...]) -> None:
        self.calls.append("invalidate_checkpoints")
        assert checkpoint_ids == ()

    def publish_clean_replacement_checkpoint(self) -> str:
        self.calls.append("publish_clean_checkpoint")
        return "44444444-4444-4444-8444-444444444444"

    def delete_prohibited_content(self, evidence_id: str) -> None:
        self.calls.append("delete_content")
        assert evidence_id == _EVIDENCE_ID


def _workflow(storage: _RecordingDeletionStorage) -> Any:
    module = import_module("nodetrust_storage")
    workflow_type = getattr(module, "GovernedEvidenceDeletionWorkflow", None)
    assert callable(workflow_type), "CON-008 requires public GovernedEvidenceDeletionWorkflow"
    return workflow_type(storage=storage)


def test_governed_deletion_freezes_derives_and_redecides_before_deletion() -> None:
    storage = _RecordingDeletionStorage()
    audit = _workflow(storage).delete(evidence_id=_EVIDENCE_ID, authority=_AUTHORITY)

    assert storage.calls == [
        "validate_authority",
        "freeze",
        "derive_closure",
        "redecide",
        "invalidate_checkpoints",
        "publish_clean_checkpoint",
        "delete_content",
    ]
    assert isinstance(audit, Mapping)
    assert audit["frozen"] is True
    assert audit["dependency_closure_derived_from_storage"] is True
    assert audit["re_decisions"]
    assert audit["accepted_fact_ids_without_support"] == []


def test_replacement_support_is_recorded_before_a_fact_remains_accepted() -> None:
    storage = _RecordingDeletionStorage()
    audit = _workflow(storage).delete(
        evidence_id=_EVIDENCE_ID,
        authority=_AUTHORITY,
        replacement_evidence_ids=(_REPLACEMENT_ID,),
    )

    assert isinstance(audit, Mapping)
    assert audit["replacement_evidence_ids"] == [_REPLACEMENT_ID]
    assert audit["re_decisions"]
    assert audit["accepted_fact_ids_without_support"] == []


def test_direct_delete_is_restricted_and_audit_is_immutable_and_content_safe() -> None:
    storage = _RecordingDeletionStorage()
    workflow = _workflow(storage)
    with pytest.raises((PermissionError, AttributeError), match="direct|restricted|forbidden"):
        workflow.direct_delete(_EVIDENCE_ID)
    assert storage.calls == []

    audit = workflow.delete(evidence_id=_EVIDENCE_ID, authority=_AUTHORITY)
    assert isinstance(audit, Mapping)
    for prohibited in ("quoted_text", "raw_content", "locator", "embedding", "ciphertext"):
        assert prohibited not in repr(audit).casefold()
    with pytest.raises((TypeError, AttributeError)):
        cast(dict[str, object], audit)["frozen"] = False
