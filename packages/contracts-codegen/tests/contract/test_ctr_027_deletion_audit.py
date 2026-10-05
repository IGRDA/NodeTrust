"""CTR-027 red contract for CON-008 content-safe governed deletion audits."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import cast

import pytest

_ROOT = Path(__file__).resolve().parents[4]
_SCHEMA = _ROOT / "contracts" / "schema" / "deletion_audit.schema.json"
_SCHEMA_ID = "https://nodetrust.local/schema/deletion_audit.schema.json"


def _schema() -> Mapping[str, object]:
    if not _SCHEMA.is_file():
        pytest.skip("CTR-027 detailed deletion-audit checks await deletion_audit.schema.json")
    value = json.loads(_SCHEMA.read_text(encoding="utf-8"))
    assert isinstance(value, Mapping)
    return cast(Mapping[str, object], value)


def _names(node: object) -> set[str]:
    if not isinstance(node, Mapping):
        return set()
    output: set[str] = set()
    properties = node.get("properties")
    if isinstance(properties, Mapping):
        output.update(key for key in properties if isinstance(key, str))
    for value in node.values():
        output.update(_names(value))
    return output


def _values(node: object) -> set[str]:
    if isinstance(node, Mapping):
        mapping_values = {value for value in node.values() if isinstance(value, str)}
        for value in node.values():
            mapping_values.update(_values(value))
        return mapping_values
    if isinstance(node, Iterable) and not isinstance(node, (str, bytes)):
        iterable_values: set[str] = set()
        for value in node:
            iterable_values.update(_values(value))
        return iterable_values
    return set()


def test_ctr_027_schema_exists_as_the_only_deletion_audit_type_source() -> None:
    assert _SCHEMA.is_file(), "CTR-027 requires contracts/schema/deletion_audit.schema.json"


def test_deletion_audit_is_closed_and_binds_validated_authority_and_complete_dependency_set() -> None:
    schema = _schema()
    assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
    assert schema.get("$id") == _SCHEMA_ID
    assert schema.get("additionalProperties") is False
    assert {"authority", "authority_validated_at", "dependency_set", "dependency_digest"}.issubset(
        _names(schema)
    )


def test_deletion_audit_records_replacement_evidence_and_redecision_for_every_affected_fact() -> None:
    names = _names(_schema())
    assert {"affected_fact_ids", "replacement_evidence_ids", "re_decisions", "closed_beliefs"}.issubset(names)


def test_deletion_audit_is_content_safe_and_proves_clean_checkpoint_replacement() -> None:
    schema = _schema()
    names = _names(schema)
    values = _values(schema)
    assert {"audit_manifest_digest", "prohibited_content_absent", "invalidated_checkpoints", "clean_replacement_checkpoint"}.issubset(names)
    forbidden = {"quoted_text", "raw_content", "locator", "embedding", "ciphertext", "content_hash"}
    assert not forbidden.intersection(names), "content-safe audit must not preserve prohibited bytes or linkable derivatives"
    assert "completed" in values
