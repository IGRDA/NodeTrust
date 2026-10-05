"""T475 red contract for storage-derived CON-008 deletion orchestration."""

from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module
from typing import Any

import pytest

_EVIDENCE_ID = "11111111-1111-4111-8111-111111111111"
_FACT_ID = "22222222-2222-4222-8222-222222222222"
_CHECKPOINT_ID = "33333333-3333-4333-8333-333333333333"
_AUTHORITY = {
    "kind": "binding_legal_order",
    "reference": "ORDER-2026-09",
    "validated_at": "2026-09-09T12:00:00Z",
}


class _RecordingDeletionStorage:
    """Closed port double: the workflow must derive, not receive, this closure."""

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
        return {"fact_ids": [_FACT_ID], "checkpoint_ids": [_CHECKPOINT_ID]}

    def redecide_accepted_dependents(self, fact_ids: tuple[str, ...]) -> None:
        self.calls.append("redecide_dependents")
        assert fact_ids == (_FACT_ID,)

    def invalidate_recovery_checkpoints(self, checkpoint_ids: tuple[str, ...]) -> None:
        self.calls.append("invalidate_checkpoints")
        assert checkpoint_ids == (_CHECKPOINT_ID,)

    def publish_clean_replacement_checkpoint(self) -> str:
        self.calls.append("publish_clean_checkpoint")
        return "44444444-4444-4444-8444-444444444444"

    def delete_prohibited_content(self, evidence_id: str) -> None:
        self.calls.append("delete_content")
        assert evidence_id == _EVIDENCE_ID


def _workflow(storage: _RecordingDeletionStorage) -> Any:
    module = import_module("nodetrust_storage")
    workflow_type = getattr(module, "GovernedEvidenceDeletionWorkflow", None)
    assert callable(workflow_type), "INV-102 requires public GovernedEvidenceDeletionWorkflow"
    return workflow_type(storage=storage)


def test_deletion_validates_derives_redecides_replaces_then_deletes_in_order() -> None:
    storage = _RecordingDeletionStorage()
    audit = _workflow(storage).delete(evidence_id=_EVIDENCE_ID, authority=_AUTHORITY)

    assert storage.calls == [
        "validate_authority",
        "freeze",
        "derive_closure",
        "redecide_dependents",
        "invalidate_checkpoints",
        "publish_clean_checkpoint",
        "delete_content",
    ]
    assert isinstance(audit, Mapping)
    assert audit["dependency_closure_derived_from_storage"] is True
    assert audit["accepted_fact_ids_without_support"] == []
    assert audit["clean_replacement_checkpoint_id"] == "44444444-4444-4444-8444-444444444444"


def test_caller_supplied_closure_is_rejected_without_storage_side_effects() -> None:
    storage = _RecordingDeletionStorage()
    workflow = _workflow(storage)
    with pytest.raises((TypeError, ValueError), match="dependencies|closure|caller"):
        workflow.delete(
            evidence_id=_EVIDENCE_ID,
            authority=_AUTHORITY,
            dependencies={"fact_ids": [], "checkpoint_ids": []},
        )
    assert storage.calls == []
