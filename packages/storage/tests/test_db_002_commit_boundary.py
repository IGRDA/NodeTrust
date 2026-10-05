"""Executable coherence contract for DB-002's JSONB commit boundary."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
DB_CONTRACT_PATH = REPOSITORY_ROOT / "contracts" / "db" / "DB-002-roles-and-functions.md"
MANIFEST_MARKER = "<!-- db-002-commit-boundary-v1 -->"
MANIFEST_PATTERN = re.compile(
    re.escape(MANIFEST_MARKER) + r"\s*```json\s*(\{.*?\})\s*```",
    flags=re.DOTALL,
)

EXPECTED_COMPONENTS = {
    "signed_claimset": "CTR-007",
    "source_records": "CTR-023",
    "document_versions": "CTR-022",
    "judged_evidence": "evidence.schema.json",
    "decision_events": "CTR-011",
    "fact_projections": "fact.schema.json",
    "follow_up_tasks": "research_task.schema.json",
    "run_state": "CTR-024",
}
EXISTING_ATOMIC_RULES = {
    "one-decision-per-claim",
    "accepted-fact-refs-equal-fact-projections",
    "non-accept-writes-no-facts",
    "follow-up-refs-equal-follow-up-tasks",
    "run-config-lineage-equal",
    "fact-and-outbox-atomic",
}
PROVENANCE_RULES = {
    "signed-proposal-judged-evidence-bijection",
    "source-document-evidence-lineage",
}
EXPECTED_RULES = EXISTING_ATOMIC_RULES | PROVENANCE_RULES
EXPECTED_VIEWS = {
    "planner_run_status": "role",
    "planner_claim_status": "assigned_resolved_subject",
}
EXPECTED_PLANNER_AUTHORIZATION = {
    "caller_mutable_settings": False,
    "force_row_security": True,
    "principal_column": "planner_principal",
    "principal_identity": "session_user",
    "security_barrier": True,
    "security_invoker": False,
    "view_owner": "nodetrust_planner_view_owner",
    "view_owner_bypassrls": False,
    "view_owner_login": False,
}

JsonObject = dict[str, Any]


def _contract_text() -> str:
    return DB_CONTRACT_PATH.read_text(encoding="utf-8")


def _manifest_or_skip() -> JsonObject:
    match = MANIFEST_PATTERN.search(_contract_text())
    if match is None:
        pytest.skip("the dedicated manifest-presence test owns the DB-002 corrective red")
    decoded = json.loads(match.group(1))
    assert isinstance(decoded, dict), "DB-002 commit-boundary manifest must be a JSON object"
    return cast(JsonObject, decoded)


def test_db_002_publishes_one_machine_readable_commit_boundary() -> None:
    matches = MANIFEST_PATTERN.findall(_contract_text())
    assert len(matches) == 1, (
        "DB-002 must publish exactly one db-002-commit-boundary-v1 JSON manifest that "
        "distinguishes the CommitBatch from the Producer-signed ClaimSet"
    )


def test_db_002_commit_batch_is_closed_and_distinct_from_ctr_007() -> None:
    manifest = _manifest_or_skip()
    assert manifest.get("version") == "1.0.0"
    assert manifest.get("commit_function") == "commit_claimset(jsonb)"
    assert manifest.get("argument_name") == "commit_batch"
    assert manifest.get("argument_type") == "CommitBatch"
    assert manifest.get("distinct_from") == "CTR-007 ClaimSet"
    assert manifest.get("additional_properties") is False

    required = manifest.get("required")
    components = manifest.get("components")
    assert isinstance(required, list) and set(required) == set(EXPECTED_COMPONENTS)
    assert len(required) == len(set(required))
    assert isinstance(components, dict) and set(components) == set(EXPECTED_COMPONENTS)
    assert all(
        component == {"contract": EXPECTED_COMPONENTS[name]}
        for name, component in components.items()
    )

    assert components["signed_claimset"] == {"contract": "CTR-007"}, (
        "CTR-007 remains the unchanged Producer-signed boundary; retained Source records, "
        "full DocumentVersions, and adjudication-owned judged evidence are separate "
        "CommitBatch components"
    )


def test_db_002_commit_batch_closes_decision_fact_and_outbox_atomicity() -> None:
    manifest = _manifest_or_skip()
    rules = manifest.get("rules")
    assert isinstance(rules, list)
    assert EXISTING_ATOMIC_RULES.issubset(rules)
    assert len(rules) == len(set(rules))


def test_db_002_commit_batch_closes_evidence_bijection_and_lineage() -> None:
    manifest = _manifest_or_skip()
    rules = manifest.get("rules")
    assert isinstance(rules, list)
    assert set(rules) == EXPECTED_RULES, (
        "CommitBatch must map every signed proposal to exactly one adjudication-owned judged "
        "EvidenceSpan and revalidate Source -> DocumentVersion -> evidence provenance"
    )
    assert len(rules) == len(set(rules))


def test_db_002_planner_views_are_unspoofable_without_base_table_grants() -> None:
    manifest = _manifest_or_skip()
    assert manifest.get("planner_role") == "nodetrust_planner"
    assert manifest.get("unresolved_subjects") == "excluded"
    assert manifest.get("planner_authorization") == EXPECTED_PLANNER_AUTHORIZATION, (
        "views-only access needs a non-login, NOBYPASSRLS owner, forced RLS, a security "
        "barrier, and immutable session_user row ownership; security_invoker would require "
        "underlying-table grants and caller-mutable settings are not authorization"
    )
    views = manifest.get("planner_views")
    assert isinstance(views, list) and len(views) == 2
    parsed = {
        cast(str, view.get("name")): cast(str, view.get("scope"))
        for value in views
        if isinstance(value, dict)
        for view in (cast(JsonObject, value),)
    }
    assert parsed == EXPECTED_VIEWS
    assert all(set(cast(JsonObject, view)) == {"name", "scope"} for view in views)
