#!/usr/bin/env bash
# Authenticate independently executed architectural capability gates.
set -euo pipefail

if [[ "$#" -ne 1 ]]; then
  echo "usage: $0 QUALITY_REPORT" >&2
  exit 2
fi

python3 - "$1" <<'PY'
from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

EXPECTED = {
    "INV-060": (
        "packages/storage/tests/test_deployed_database_identities.py::test_compose_uses_only_canonical_database_roles_and_keeps_producers_handle_free",
        "apps/worker/tests/test_m1_runtime_composition.py::test_forbidden_or_ambiguous_capabilities_fail_closed_during_configuration",
        "apps/worker/tests/test_m1_role_execution.py::test_arc_003_research_worker_services_researcher_then_extractor_without_database",
    ),
    "INV-061": (
        "apps/worker/tests/test_inv_061_committer_egress.py::test_inv_061_unlisted_model_endpoint_is_refused_before_dns_or_connect[attacker.invalid:443]",
        "apps/worker/tests/test_inv_061_committer_egress.py::test_inv_061_unlisted_model_endpoint_is_refused_before_dns_or_connect[judge.allowed.invalid.attacker.invalid:443]",
        "apps/worker/tests/test_inv_061_committer_egress.py::test_inv_061_unlisted_model_endpoint_is_refused_before_dns_or_connect[203.0.113.17:443]",
        "apps/worker/tests/test_inv_061_committer_egress.py::test_inv_061_unlisted_model_endpoint_is_refused_before_dns_or_connect[[2001:db8::17]:443]",
        "apps/worker/tests/test_inv_061_committer_egress.py::test_inv_061_deployed_committer_has_only_restricted_proxy_external_route",
        "apps/worker/tests/test_inv_061_committer_egress.py::test_inv_061_committer_boundary_excludes_source_and_web_capabilities",
        "apps/worker/tests/test_inv_061_committer_egress.py::test_inv_061_proxy_allowlist_uses_exact_judge_endpoint_authorization",
        "apps/worker/tests/test_inv_061_committer_egress.py::test_inv_061_committer_container_resolves_only_declared_internal_peers",
    ),
    "INV-062": (
        "packages/observability/tests/test_006_process_gates.py::test_a_research_role_process_observing_a_database_handle_violates_inv_062[researcher]",
        "packages/observability/tests/test_006_process_gates.py::test_a_research_role_process_observing_a_database_handle_violates_inv_062[extractor]",
    ),
    "INV-063": (
        "packages/evals/tests/invariants/test_import_boundaries.py::test_t320_arc_008_inv_063_roles_are_independent_and_ledger_only",
    ),
    "INV-066": (
        "packages/sources/tests/test_m1_sources.py::test_inv_066_every_payload_has_one_source_provenance_and_exact_content_address",
        "packages/sources/tests/test_m1_sources.py::test_sources_package_cannot_import_fact_decision_or_database_capabilities",
    ),
    "INV-067": (
        "packages/evals/tests/invariants/test_import_boundaries.py::test_t320_arc_008_inv_067_domain_has_no_first_party_imports",
        "packages/evals/tests/invariants/test_import_boundaries.py::test_t320_arc_008_inv_067_forbidden_cross_package_edges_are_enforced",
        "packages/evals/tests/invariants/test_import_boundaries.py::test_t320_arc_008_inv_067_layer_graph_covers_every_python_root",
    ),
    "INV-068": (
        "packages/storage/tests/integration/test_database_contract.py::test_ops_003_no_application_role_or_public_has_protected_table_dml",
    ),
    "INV-091": (
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_091_runtime_roster_contains_only_source_approved_roles",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_091_discovery_rejects_denied_metadata_after_unicode_normalization",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_091_denylist_scans_all_server_tool_metadata[description-Fetch data from OpenSanctions]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_091_denylist_scans_all_server_tool_metadata[description-Query a PRE-LINKED SANCTIONS/OWNERSHIP graph]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_091_denylist_scans_all_server_tool_metadata[parameter_schema-denied_value2]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_091_research_adapters_cannot_import_runtime_mcp_clients",
    ),
    "INV-092": (
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_committed_manifest_hashes_canonical_bounded_metadata",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_registry_and_manifest_have_exact_immutable_closure",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[missing]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[extra]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[duplicate]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[description]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[schema]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[version]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[tool]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_runtime_revalidation_fails_closed_on_metadata_drift[description]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_runtime_revalidation_fails_closed_on_metadata_drift[schema]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_runtime_revalidation_fails_closed_on_metadata_drift[version]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_runtime_revalidation_fails_closed_on_metadata_drift[tool]",
        "packages/sources/tests/test_mcp_tool_registry.py::test_inv_092_public_api_exposes_validator_not_mcp_transport",
    ),
    "INV-104": (
        "packages/simulation/tests/test_inv_104_deployment.py::test_replay_deployment_has_no_live_or_capture_capability_surface",
        "packages/simulation/tests/test_inv_104_deployment.py::test_exact_recording_miss_is_incomplete_actionable_and_never_networks",
        "packages/storage/tests/test_compose_application_runtime.py::test_t326_replay_profile_has_only_file_inputs_and_an_isolated_network",
        "packages/storage/tests/test_compose_application_runtime.py::test_t326_deployed_replay_image_contains_the_installed_runtime",
    ),
}
RESULT_FIELDS = {
    "schema_version", "invariant", "head_commit", "run_id", "started_at",
    "finished_at", "command", "requested_node_ids", "observed_node_ids",
    "exit_code", "outcome", "output_sha256",
}


def reject(message: str) -> None:
    raise ValueError(message)


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            reject("duplicate JSON object key")
        result[key] = value
    return result


def read_object(content: bytes, label: str) -> dict[str, Any]:
    if len(content) > 1_048_576:
        reject(f"{label} exceeds the evidence bound")
    decoded = json.loads(content, object_pairs_hook=unique_object)
    if not isinstance(decoded, dict):
        reject(f"{label} is not an object")
    canonical = json.dumps(
        decoded, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    if content != canonical:
        reject(f"{label} is not canonical JSON")
    return decoded


def mapping(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        reject(f"{label} is not an object")
    return value


def utc_timestamp(value: object, label: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        reject(f"{label} is not a UTC timestamp")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def string_list(value: object, label: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        reject(f"{label} is not a string list")
    return value


try:
    report_path = Path(sys.argv[1])
    if report_path.is_symlink() or not report_path.is_file():
        reject("quality report is not a regular file")
    report = read_object(report_path.read_bytes(), "quality report")
    head_commit = report.get("head_commit")
    if not isinstance(head_commit, str) or re.fullmatch(r"[0-9a-f]{40}", head_commit) is None:
        reject("quality report head commit is invalid")
    capability_run = mapping(report.get("capability_run"), "capability_run")
    if set(capability_run) != {"id", "head_commit", "started_at"}:
        reject("capability_run is not closed")
    run_id = capability_run.get("id")
    if not isinstance(run_id, str) or not run_id:
        reject("capability run id is missing")
    if capability_run.get("head_commit") != head_commit:
        reject("capability run is bound to a different head")
    run_started_at = utc_timestamp(capability_run.get("started_at"), "capability run start")

    gates = mapping(report.get("capability_gates"), "capability_gates")
    links = mapping(report.get("capability_results"), "capability_results")
    if set(gates) != set(EXPECTED) or set(links) != set(EXPECTED):
        reject("capability result roster differs from the mandatory invariant set")

    report_root = report_path.resolve().parent
    observed_paths: set[Path] = set()
    for invariant, expected_nodes in EXPECTED.items():
        if gates.get(invariant) != "passed":
            reject(f"{invariant} is not reported passed")
        link = mapping(links.get(invariant), f"{invariant} link")
        if set(link) != {"result_file", "result_sha256"}:
            reject(f"{invariant} link is not closed")
        expected_relative = f"capability-results/{invariant}.json"
        if link.get("result_file") != expected_relative:
            reject(f"{invariant} result path is not invariant-specific")
        result_path = report_root / expected_relative
        current = result_path
        while current != report_root:
            if current.is_symlink():
                reject(f"{invariant} result path contains a symlink")
            current = current.parent
        if not result_path.is_file():
            reject(f"{invariant} result file is missing")
        resolved = result_path.resolve()
        if resolved in observed_paths or report_root not in resolved.parents:
            reject(f"{invariant} result path is aliased or escapes the report root")
        observed_paths.add(resolved)
        content = result_path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if link.get("result_sha256") != digest:
            reject(f"{invariant} result digest does not match")

        result = read_object(content, f"{invariant} result")
        if set(result) != RESULT_FIELDS:
            reject(f"{invariant} result is not closed")
        if result.get("schema_version") != 1 or isinstance(result.get("schema_version"), bool):
            reject(f"{invariant} result schema version is invalid")
        if result.get("invariant") != invariant:
            reject(f"{invariant} result names another invariant")
        if result.get("head_commit") != head_commit or result.get("run_id") != run_id:
            reject(f"{invariant} result is stale")
        started_at = utc_timestamp(result.get("started_at"), f"{invariant} start")
        finished_at = utc_timestamp(result.get("finished_at"), f"{invariant} finish")
        if started_at < run_started_at or finished_at < started_at:
            reject(f"{invariant} result timestamps are stale or reversed")
        requested = string_list(result.get("requested_node_ids"), f"{invariant} requested nodes")
        observed = string_list(result.get("observed_node_ids"), f"{invariant} observed nodes")
        if tuple(requested) != expected_nodes or tuple(observed) != expected_nodes:
            reject(f"{invariant} result does not cover the exact frozen nodes")
        if len(observed) != len(set(observed)):
            reject(f"{invariant} observed duplicate nodes")
        command = string_list(result.get("command"), f"{invariant} command")
        if command != ["uv", "run", "--no-sync", "pytest", "-q", *expected_nodes]:
            reject(f"{invariant} command is not the exact independent invocation")
        if result.get("exit_code") != 0 or isinstance(result.get("exit_code"), bool):
            reject(f"{invariant} command did not exit successfully")
        if result.get("outcome") != "passed":
            reject(f"{invariant} outcome is not passed")
        output_digest = result.get("output_sha256")
        if not isinstance(output_digest, str) or re.fullmatch(r"[0-9a-f]{64}", output_digest) is None:
            reject(f"{invariant} output digest is invalid")
except (OSError, UnicodeError, json.JSONDecodeError, ValueError, IndexError) as error:
    print(f"capability_gates: invalid authenticated evidence: {error}", file=sys.stderr)
    raise SystemExit(1) from error

print("capability_gates passed: " + ", ".join(EXPECTED))
PY
