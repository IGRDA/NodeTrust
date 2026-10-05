"""Coherence contract for the OPS-003 Planner database surface.

Primary-Spec: OPS-003

OPS-003 owns deployment-facing permission names and refers to DB-002 for the CommitBatch
boundary. It must not duplicate that boundary or leave placeholder SQL for implementers.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast

import pytest

JsonObject = dict[str, Any]

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
OPS_003_PATH = REPOSITORY_ROOT / "docs" / "40-operations" / "OPS-003-permissions.md"

MANIFEST_ID = "ops-003-planner-db-surface-v1"
MARKER = f"<!-- {MANIFEST_ID} -->"
MANIFEST_PATTERN = re.compile(
    rf"{re.escape(MARKER)}\s*```json\s*\n(?P<body>.*?)\n```",
    flags=re.DOTALL,
)

PLANNER_ROLE = "nodetrust_planner"
PLANNER_VIEWS = ("planner_claim_status", "planner_run_status")
PLANNER_VIEW_OWNER = "nodetrust_planner_view_owner"
COMMIT_BATCH_FIELDS = frozenset(
    {
        "decision_events",
        "document_versions",
        "fact_projections",
        "follow_up_tasks",
        "judged_evidence",
        "run_state",
        "signed_claimset",
        "source_records",
    }
)
SQL_FENCE_PATTERN = re.compile(r"```sql\s*\n(?P<body>.*?)\n```", flags=re.DOTALL)
CALLER_GUC_PATTERN = re.compile(
    r"current_setting\s*\(\s*['\"]nodetrust\.(?:role|assigned_entities)['\"]",
    flags=re.IGNORECASE,
)


def _document() -> str:
    return OPS_003_PATH.read_text(encoding="utf-8")


def _parse_manifests(document: str) -> tuple[list[JsonObject], list[str]]:
    manifests: list[JsonObject] = []
    errors: list[str] = []
    marker_count = document.count(MARKER)
    matches = list(MANIFEST_PATTERN.finditer(document))
    if marker_count != 1:
        errors.append(f"expected exactly one {MARKER!r} marker; found {marker_count}")
    if len(matches) != 1:
        errors.append(f"expected exactly one JSON fence after the marker; found {len(matches)}")
    for match in matches:
        try:
            parsed: object = json.loads(match.group("body"))
        except json.JSONDecodeError as error:
            errors.append(f"manifest JSON is invalid: {error.msg}")
            continue
        if not isinstance(parsed, dict):
            errors.append("manifest JSON must be an object")
            continue
        manifests.append(cast(JsonObject, parsed))
    return manifests, errors


def _manifest_or_skip() -> JsonObject:
    manifests, errors = _parse_manifests(_document())
    if errors or len(manifests) != 1:
        pytest.skip("OPS-003 dependent coherence cases await the explicit manifest")
    return manifests[0]


def _object(value: object, label: str) -> JsonObject:
    assert isinstance(value, dict), f"{label} must be an object"
    return cast(JsonObject, value)


def _string_list(value: object, label: str) -> tuple[str, ...]:
    assert isinstance(value, list), f"{label} must be an array"
    assert all(isinstance(item, str) for item in value), f"{label} must contain strings"
    return tuple(cast(list[str], value))


def _object_list(value: object, label: str) -> tuple[JsonObject, ...]:
    assert isinstance(value, list), f"{label} must be an array"
    assert all(isinstance(item, dict) for item in value), f"{label} must contain objects"
    return tuple(cast(list[JsonObject], value))


def _walk_keys(value: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for raw_key, child in value.items():
            keys.add(str(raw_key))
            keys.update(_walk_keys(child))
    elif isinstance(value, list):
        for child in value:
            keys.update(_walk_keys(child))
    return keys


def _active_sql(document: str) -> str:
    return "\n".join(match.group("body") for match in SQL_FENCE_PATTERN.finditer(document))


def test_ops_003_declares_exactly_one_machine_readable_planner_surface() -> None:
    manifests, errors = _parse_manifests(_document())
    assert not errors and len(manifests) == 1, (
        f"OPS-003 requires one `{MANIFEST_ID}` marker followed by one JSON object; "
        + "; ".join(errors)
    )


def test_ops_003_manifest_parser_is_total_and_fail_closed() -> None:
    valid = f"""
{MARKER}
```json
{{"id": "{MANIFEST_ID}"}}
```
"""
    manifests, errors = _parse_manifests(valid)
    assert not errors
    assert manifests == [{"id": MANIFEST_ID}]

    for malformed in (
        "",
        MARKER,
        f"{MARKER}\n```json\n[]\n```",
        f"{MARKER}\n```json\n{{broken\n```",
        f"{valid}\n{valid}",
    ):
        parsed, parse_errors = _parse_manifests(malformed)
        assert parse_errors
        assert len(parsed) <= 1 or malformed.count(MARKER) > 1


def test_ops_003_manifest_is_closed_and_references_db_002_commit_batch() -> None:
    manifest = _manifest_or_skip()
    assert set(manifest) == {
        "commit_argument",
        "id",
        "planner_authorization",
        "planner_grants",
        "planner_role",
        "planner_views",
        "references",
    }
    assert manifest["id"] == MANIFEST_ID
    assert _string_list(manifest["references"], "references") == ("DB-002",)
    assert manifest["planner_role"] == PLANNER_ROLE

    commit_argument = _object(manifest["commit_argument"], "commit_argument")
    assert commit_argument == {"contract": "DB-002", "type": "CommitBatch"}
    duplicated_fields = _walk_keys(manifest) & COMMIT_BATCH_FIELDS
    assert not duplicated_fields, (
        "OPS-003 must reference DB-002 CommitBatch without duplicating its shape: "
        f"{sorted(duplicated_fields)!r}"
    )


def test_ops_003_manifest_defines_unspoofable_views_only_authorization() -> None:
    manifest = _manifest_or_skip()
    grants = _object(manifest["planner_grants"], "planner_grants")
    assert grants == {
        "base_table_select": False,
        "execute": False,
        "select_only": list(PLANNER_VIEWS),
        "temp": False,
        "views_only": True,
    }

    authorization = _object(manifest["planner_authorization"], "planner_authorization")
    assert authorization == {
        "caller_mutable_settings": False,
        "force_row_security": True,
        "principal_column": "planner_principal",
        "principal_identity": "session_user",
        "security_barrier": True,
        "security_invoker": False,
        "view_owner": PLANNER_VIEW_OWNER,
        "view_owner_bypassrls": False,
        "view_owner_login": False,
    }

    views = _object_list(manifest["planner_views"], "planner_views")
    by_name = {view.get("name"): view for view in views}
    assert len(by_name) == len(views) == 2
    assert tuple(sorted(cast(str, name) for name in by_name)) == PLANNER_VIEWS
    assert by_name["planner_run_status"] == {
        "name": "planner_run_status",
        "scope": "role",
    }
    assert by_name["planner_claim_status"] == {
        "name": "planner_claim_status",
        "scope": "assigned_resolved_subject",
        "subject_id_pointer": "/subject_ref/entity_id",
        "unresolved_subjects": "excluded",
    }


def test_ops_003_removes_placeholder_and_incoherent_permission_examples() -> None:
    manifest = _manifest_or_skip()
    document = _document()
    active_sql = _active_sql(document)
    assert "<planning read set>" not in active_sql
    assert re.search(r"USING\s*\(\s*entity_id\s*=", active_sql) is None
    assert CALLER_GUC_PATTERN.search(active_sql) is None

    active_manifest = json.dumps(manifest, sort_keys=True)
    assert "nodetrust.role" not in active_manifest
    assert "nodetrust.assigned_entities" not in active_manifest
    assert "nodetrust_planner_read_only" not in active_manifest

    explanatory_prose = (
        "Caller-mutable current_setting('nodetrust.role') must never authorize a Planner."
    )
    assert CALLER_GUC_PATTERN.search(_active_sql(explanatory_prose)) is None
