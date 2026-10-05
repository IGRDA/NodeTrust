"""Contract tests for the reproducible PRO-001 CI bootstrap."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
CI_WORKFLOW = REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml"
CAPABILITY_SUITE = "packages/evals/tests/invariants"
CAPABILITY_VERIFIER = REPOSITORY_ROOT / "scripts" / "verify-capabilities.sh"
POSTGRES_PERMISSION_JOB = "postgres-permission-gate"
CAPABILITY_HEAD_COMMIT = "0123456789abcdef0123456789abcdef01234567"
CAPABILITY_RUN_ID = "github-run-424242-attempt-3"
CAPABILITY_RUN_STARTED_AT = "2026-09-09T06:00:00Z"

# These are executable leaves, not directories, file globs, markers, or ``-k``
# expressions.  Together they cover each invariant at its strongest practical
# public seam.  Keeping this roster explicit makes deleting or silently
# replacing a fitness test a review-visible contract change.
CAPABILITY_TEST_IDS: Mapping[str, tuple[str, ...]] = {
    "INV-060": (
        "packages/storage/tests/test_deployed_database_identities.py::"
        "test_compose_uses_only_canonical_database_roles_and_keeps_producers_handle_free",
        "apps/worker/tests/test_m1_runtime_composition.py::"
        "test_forbidden_or_ambiguous_capabilities_fail_closed_during_configuration",
        "apps/worker/tests/test_m1_role_execution.py::"
        "test_arc_003_research_worker_services_researcher_then_extractor_without_database",
    ),
    "INV-061": (
        "apps/worker/tests/test_inv_061_committer_egress.py::"
        "test_inv_061_unlisted_model_endpoint_is_refused_before_dns_or_connect"
        "[attacker.invalid:443]",
        "apps/worker/tests/test_inv_061_committer_egress.py::"
        "test_inv_061_unlisted_model_endpoint_is_refused_before_dns_or_connect"
        "[judge.allowed.invalid.attacker.invalid:443]",
        "apps/worker/tests/test_inv_061_committer_egress.py::"
        "test_inv_061_unlisted_model_endpoint_is_refused_before_dns_or_connect"
        "[203.0.113.17:443]",
        "apps/worker/tests/test_inv_061_committer_egress.py::"
        "test_inv_061_unlisted_model_endpoint_is_refused_before_dns_or_connect"
        "[[2001:db8::17]:443]",
        "apps/worker/tests/test_inv_061_committer_egress.py::"
        "test_inv_061_deployed_committer_has_only_restricted_proxy_external_route",
        "apps/worker/tests/test_inv_061_committer_egress.py::"
        "test_inv_061_committer_boundary_excludes_source_and_web_capabilities",
        "apps/worker/tests/test_inv_061_committer_egress.py::"
        "test_inv_061_proxy_allowlist_uses_exact_judge_endpoint_authorization",
        "apps/worker/tests/test_inv_061_committer_egress.py::"
        "test_inv_061_committer_container_resolves_only_declared_internal_peers",
    ),
    "INV-062": (
        "packages/observability/tests/test_006_process_gates.py::"
        "test_a_research_role_process_observing_a_database_handle_violates_inv_062[researcher]",
        "packages/observability/tests/test_006_process_gates.py::"
        "test_a_research_role_process_observing_a_database_handle_violates_inv_062[extractor]",
    ),
    "INV-063": (
        "packages/evals/tests/invariants/test_import_boundaries.py::"
        "test_t320_arc_008_inv_063_roles_are_independent_and_ledger_only",
    ),
    "INV-066": (
        "packages/sources/tests/test_m1_sources.py::"
        "test_inv_066_every_payload_has_one_source_provenance_and_exact_content_address",
        "packages/sources/tests/test_m1_sources.py::"
        "test_sources_package_cannot_import_fact_decision_or_database_capabilities",
    ),
    "INV-067": (
        "packages/evals/tests/invariants/test_import_boundaries.py::"
        "test_t320_arc_008_inv_067_domain_has_no_first_party_imports",
        "packages/evals/tests/invariants/test_import_boundaries.py::"
        "test_t320_arc_008_inv_067_forbidden_cross_package_edges_are_enforced",
        "packages/evals/tests/invariants/test_import_boundaries.py::"
        "test_t320_arc_008_inv_067_layer_graph_covers_every_python_root",
    ),
    "INV-068": (
        "packages/storage/tests/integration/test_database_contract.py::"
        "test_ops_003_no_application_role_or_public_has_protected_table_dml",
    ),
    "INV-091": (
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_091_runtime_roster_contains_only_source_approved_roles",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_091_discovery_rejects_denied_metadata_after_unicode_normalization",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_091_denylist_scans_all_server_tool_metadata"
        "[description-Fetch data from OpenSanctions]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_091_denylist_scans_all_server_tool_metadata"
        "[description-Query a PRE-LINKED SANCTIONS/OWNERSHIP graph]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_091_denylist_scans_all_server_tool_metadata"
        "[parameter_schema-denied_value2]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_091_research_adapters_cannot_import_runtime_mcp_clients",
    ),
    "INV-092": (
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_committed_manifest_hashes_canonical_bounded_metadata",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_registry_and_manifest_have_exact_immutable_closure",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[missing]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[extra]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[duplicate]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[description]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[schema]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[version]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift[tool]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_runtime_revalidation_fails_closed_on_metadata_drift[description]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_runtime_revalidation_fails_closed_on_metadata_drift[schema]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_runtime_revalidation_fails_closed_on_metadata_drift[version]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_runtime_revalidation_fails_closed_on_metadata_drift[tool]",
        "packages/sources/tests/test_mcp_tool_registry.py::"
        "test_inv_092_public_api_exposes_validator_not_mcp_transport",
    ),
    "INV-104": (
        "packages/simulation/tests/test_inv_104_deployment.py::"
        "test_replay_deployment_has_no_live_or_capture_capability_surface",
        "packages/simulation/tests/test_inv_104_deployment.py::"
        "test_exact_recording_miss_is_incomplete_actionable_and_never_networks",
        "packages/storage/tests/test_compose_application_runtime.py::"
        "test_t326_replay_profile_has_only_file_inputs_and_an_isolated_network",
        "packages/storage/tests/test_compose_application_runtime.py::"
        "test_t326_deployed_replay_image_contains_the_installed_runtime",
    ),
}


def _capability_result_file(invariant: str) -> str:
    return f"capability-results/{invariant}.json"


def _workflow_text() -> str:
    assert CI_WORKFLOW.is_file(), "PRO-001 requires a blocking CI workflow"
    return CI_WORKFLOW.read_text(encoding="utf-8")


def _run_scripts(workflow: str) -> tuple[str, ...]:
    """Extract YAML ``run`` scalars without adding a YAML runtime dependency."""
    lines = workflow.splitlines()
    scripts: list[str] = []
    index = 0

    while index < len(lines):
        line = lines[index]
        match = re.match(r"^(?P<indent>\s*)(?:-\s+)?run:\s*(?P<body>.*)$", line)
        if match is None:
            index += 1
            continue

        body = match.group("body").strip()
        if body not in {"|", "|-", ">", ">-"}:
            scripts.append(body)
            index += 1
            continue

        base_indent = len(match.group("indent"))
        folded = body.startswith(">")
        parts: list[str] = []
        index += 1
        while index < len(lines):
            continuation = lines[index]
            if continuation.strip():
                indentation = len(continuation) - len(continuation.lstrip())
                if indentation <= base_indent:
                    break
                parts.append(continuation.strip())
            else:
                parts.append("")
            index += 1

        separator = " " if folded else "\n"
        scripts.append(separator.join(parts))

    return tuple(scripts)


def _commands(workflow: str) -> tuple[tuple[str, ...], ...]:
    commands: list[tuple[str, ...]] = []
    for script in _run_scripts(workflow):
        normalized = script.replace("\\\n", " ")
        for command in re.split(r"(?:\n|&&|;)", normalized):
            command = command.strip()
            if not command or command.startswith("#"):
                continue
            try:
                commands.append(tuple(shlex.split(command, comments=True)))
            except ValueError:
                commands.append(tuple(command.split()))
    return tuple(commands)


def _uv_tool_invocations(
    commands: tuple[tuple[str, ...], ...], tool: str
) -> tuple[tuple[str, ...], ...]:
    invocations: list[tuple[str, ...]] = []
    for command in commands:
        for index in range(len(command) - 1):
            if command[index : index + 2] != ("uv", "run"):
                continue
            if tool in command[index + 2 :]:
                invocations.append(command[index:])
    return tuple(invocations)


def _job_blocks(workflow: str) -> Mapping[str, str]:
    """Return top-level job blocks from the small committed Actions document."""
    lines = workflow.splitlines()
    jobs_index = next(
        (index for index, line in enumerate(lines) if re.fullmatch(r"jobs:\s*", line)),
        None,
    )
    assert jobs_index is not None, "CI workflow must declare jobs"

    starts: list[tuple[int, str]] = []
    for index in range(jobs_index + 1, len(lines)):
        match = re.match(r"^  (?P<job>[A-Za-z0-9_-]+):\s*(?:#.*)?$", lines[index])
        if match is not None:
            starts.append((index, match.group("job")))

    blocks: dict[str, str] = {}
    for position, (start, job) in enumerate(starts):
        end = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
        blocks[job] = "\n".join(lines[start:end])
    return blocks


def _step_blocks(job: str) -> tuple[str, ...]:
    lines = job.splitlines()
    steps_index = next(
        (index for index, line in enumerate(lines) if re.match(r"^    steps:\s*(?:#.*)?$", line)),
        None,
    )
    if steps_index is None:
        return ()

    starts = [
        index
        for index in range(steps_index + 1, len(lines))
        if re.match(r"^      -\s+", lines[index])
    ]
    return tuple(
        "\n".join(lines[start : starts[position + 1] if position + 1 < len(starts) else len(lines)])
        for position, start in enumerate(starts)
    )


def _pytest_invocations(step: str) -> tuple[tuple[str, ...], ...]:
    return tuple(command for command in _commands(step) if "pytest" in command)


def _test_node_arguments(command: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(argument for argument in command if argument.startswith(("apps/", "packages/")))


def _canonical_json_bytes(value: Mapping[str, object]) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _write_json(path: Path, value: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_canonical_json_bytes(value))


def _read_json(path: Path) -> dict[str, object]:
    loaded: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return cast(dict[str, object], loaded)


def _mutable_mapping(value: object, *, label: str) -> dict[str, object]:
    assert isinstance(value, dict), f"{label} must be an object"
    return cast(dict[str, object], value)


def _write_capability_bundle(root: Path) -> tuple[Path, Mapping[str, Path]]:
    """Create one content-addressed result per invariant for verifier black-box tests."""
    root.mkdir(parents=True, exist_ok=True)
    result_paths: dict[str, Path] = {}
    links: dict[str, object] = {}

    for invariant, test_ids in CAPABILITY_TEST_IDS.items():
        result_path = root / _capability_result_file(invariant)
        result = {
            "schema_version": 1,
            "invariant": invariant,
            "head_commit": CAPABILITY_HEAD_COMMIT,
            "run_id": CAPABILITY_RUN_ID,
            "started_at": "2026-09-09T06:00:01Z",
            "finished_at": "2026-09-09T06:00:02Z",
            "command": [
                "uv",
                "run",
                "--no-sync",
                "pytest",
                "-q",
                *test_ids,
            ],
            "requested_node_ids": list(test_ids),
            "observed_node_ids": list(test_ids),
            "exit_code": 0,
            "outcome": "passed",
            "output_sha256": _sha256(f"{invariant}\n{len(test_ids)} passed\n".encode("utf-8")),
        }
        _write_json(result_path, result)
        result_paths[invariant] = result_path
        links[invariant] = {
            "result_file": str(result_path.relative_to(root)),
            "result_sha256": _sha256(result_path.read_bytes()),
        }

    report_path = root / "quality-report.json"
    report = {
        "primary_spec": "PRO-001",
        "head_commit": CAPABILITY_HEAD_COMMIT,
        "capability_run": {
            "id": CAPABILITY_RUN_ID,
            "head_commit": CAPABILITY_HEAD_COMMIT,
            "started_at": CAPABILITY_RUN_STARTED_AT,
        },
        # The merge gate consumes this status projection.  The capability
        # verifier must derive and authenticate it against the linked results
        # below; the strings are never sufficient on their own.
        "capability_gates": {invariant: "passed" for invariant in CAPABILITY_TEST_IDS},
        "capability_results": links,
    }
    _write_json(report_path, report)
    return report_path, result_paths


def _reseal_result(
    report_path: Path,
    result_paths: Mapping[str, Path],
    invariant: str,
    result: Mapping[str, object],
) -> None:
    result_path = result_paths[invariant]
    _write_json(result_path, result)
    report = _read_json(report_path)
    results = _mutable_mapping(report.get("capability_results"), label="capability_results")
    link = _mutable_mapping(results.get(invariant), label=f"capability_results.{invariant}")
    link["result_sha256"] = _sha256(result_path.read_bytes())
    _write_json(report_path, report)


def _run_capability_verifier(report_path: Path) -> subprocess.CompletedProcess[str]:
    assert CAPABILITY_VERIFIER.is_file(), "PRO-001 capability verifier is missing"
    return subprocess.run(
        ["bash", str(CAPABILITY_VERIFIER), str(report_path)],
        cwd=REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_ci_uses_the_exact_python_toolchain() -> None:
    workflow = _workflow_text()

    assert re.search(
        r"(?m)^\s*python-version:\s*['\"]?3\.12\.13['\"]?\s*(?:#.*)?$",
        workflow,
    ), "CI must run the repository's exact Python 3.12.13 toolchain"


def test_ci_bootstraps_uv_from_an_immutable_action() -> None:
    workflow = _workflow_text()

    setup_uv = re.search(r"(?m)^\s*-\s+uses:\s*astral-sh/setup-uv@(?P<ref>[^\s#]+)", workflow)
    assert setup_uv is not None, "CI must bootstrap uv with astral-sh/setup-uv"
    assert re.fullmatch(r"[0-9a-fA-F]{40}", setup_uv.group("ref")), (
        "astral-sh/setup-uv must use an immutable 40-character commit SHA"
    )


def test_ci_names_the_authoritative_workspace_lockfile() -> None:
    workflow = _workflow_text()

    assert "uv.lock" in workflow, "the CI cache/bootstrap contract must name uv.lock"


def test_ci_installs_the_complete_workspace_from_the_frozen_lock() -> None:
    run_scripts = _run_scripts(_workflow_text())

    assert any(
        re.search(r"\buv\s+sync\b", script) and "--frozen" in script and "--all-packages" in script
        for script in run_scripts
    ), "CI must install every workspace package from the frozen lockfile"


def test_ci_does_not_bypass_the_workspace_with_pip() -> None:
    run_scripts = _run_scripts(_workflow_text())

    assert not any(re.search(r"\bpip(?:3)?\s+install\b", script) for script in run_scripts), (
        "CI must not bypass the uv workspace with an editable pip install"
    )


def test_ci_quality_gates_do_not_resolve_dependencies_again() -> None:
    commands = _commands(_workflow_text())

    for tool in ("pytest", "mypy", "ruff"):
        invocations = _uv_tool_invocations(commands, tool)
        assert invocations, f"CI must run {tool} through the frozen uv environment"
        assert all("--no-sync" in invocation for invocation in invocations), (
            f"every uv invocation of {tool} must include --no-sync"
        )


def test_ci_does_not_claim_a_capability_suite_that_is_absent() -> None:
    workflow = _workflow_text()
    commands = _commands(workflow)
    suite_path = REPOSITORY_ROOT / CAPABILITY_SUITE
    targeted = [
        command for command in commands if "pytest" in command and CAPABILITY_SUITE in command
    ]

    if suite_path.is_dir() or not targeted:
        return

    guard = re.compile(
        rf"(?:test|\[\[?)\s+(?:!\s+)?-[de]\s+['\"]?"
        rf"{re.escape(CAPABILITY_SUITE)}"
    )
    assert guard.search(workflow), (
        f"CI targets missing suite {CAPABILITY_SUITE!r} without a fail-closed existence check"
    )


def test_pro_001_ci_strict_typing_command_runs_on_the_current_python_tree() -> None:
    """Keep strict typing executable while packages can be non-Python placeholders."""

    scripts = [
        script
        for script in _run_scripts(_workflow_text())
        if re.search(r"\buv\s+run\b[^\n]*\bmypy\b", script)
    ]
    assert len(scripts) == 1, "CI must expose one unambiguous strict-mypy command"

    environment = os.environ.copy()
    environment["UV_PROJECT_ENVIRONMENT"] = sys.prefix
    result = subprocess.run(
        ["bash", "-o", "pipefail", "-c", scripts[0]],
        cwd=REPOSITORY_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )

    diagnostic = (result.stderr or result.stdout).strip()
    assert result.returncode == 0, (
        "the committed strict-mypy command must type-check all current Python sources "
        f"without naming empty non-Python directories; exit={result.returncode}: {diagnostic}"
    )


def test_pro_001_frozen_capability_nodes_are_real_collectable_tests() -> None:
    test_ids = tuple(
        test_id
        for invariant_test_ids in CAPABILITY_TEST_IDS.values()
        for test_id in invariant_test_ids
    )
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", *test_ids],
        cwd=REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    observed = {
        line.strip()
        for line in completed.stdout.splitlines()
        if line.startswith(("apps/", "packages/")) and "::" in line
    }

    assert completed.returncode == 0, (
        "the capability roster must contain only currently collectable exact node IDs; "
        f"exit={completed.returncode}: {(completed.stderr or completed.stdout).strip()}"
    )
    assert set(test_ids) <= observed, (
        f"pytest did not collect every frozen capability leaf: {sorted(set(test_ids) - observed)!r}"
    )


def test_pro_001_ci_runs_each_capability_as_an_independent_exact_command() -> None:
    jobs = _job_blocks(_workflow_text())
    steps = tuple(
        (job_name, position, step)
        for job_name, job in jobs.items()
        for position, step in enumerate(_step_blocks(job))
    )
    problems: list[str] = []
    selected_steps: dict[str, tuple[str, int]] = {}

    for invariant, expected_ids in CAPABILITY_TEST_IDS.items():
        expected = set(expected_ids)
        candidates: list[tuple[str, int, str, tuple[str, ...]]] = []
        for job_name, position, step in steps:
            for command in _pytest_invocations(step):
                actual = set(_test_node_arguments(command))
                if actual & expected:
                    candidates.append((job_name, position, step, command))

        if len(candidates) != 1:
            problems.append(
                f"{invariant} needs one independently executable pytest command over its "
                f"exact nodes; found {len(candidates)}"
            )
            continue

        job_name, position, step, command = candidates[0]
        actual_ids = _test_node_arguments(command)
        if len(actual_ids) != len(set(actual_ids)) or set(actual_ids) != expected:
            problems.append(
                f"{invariant} command must name exactly {expected_ids!r}, got {actual_ids!r}"
            )
        if any(argument in {"-k", "--keyword"} for argument in command):
            problems.append(f"{invariant} must not use a pytest keyword selector")
        if any("::" not in argument for argument in actual_ids):
            problems.append(f"{invariant} must not select a directory or whole test file")
        if invariant not in step:
            problems.append(f"{invariant} command must identify the result it attests")
        if _capability_result_file(invariant) not in step:
            problems.append(f"{invariant} command must create its own machine-readable result file")
        selected_steps[invariant] = (job_name, position)

    duplicate_steps = {
        location
        for location in selected_steps.values()
        if tuple(selected_steps.values()).count(location) > 1
    }
    if duplicate_steps:
        problems.append(
            "one workflow step cannot authorize multiple capability invariants: "
            f"{sorted(duplicate_steps)!r}"
        )

    assert not problems, "invalid capability execution plan:\n- " + "\n- ".join(problems)


def test_pro_001_one_or_selected_command_cannot_authorize_the_capability_set() -> None:
    violations: list[tuple[str, ...]] = []
    labels = tuple(
        (invariant, invariant.casefold().replace("-", "_")) for invariant in CAPABILITY_TEST_IDS
    )

    for command in _commands(_workflow_text()):
        if "pytest" not in command:
            continue
        rendered = " ".join(command).casefold()
        selected = {
            invariant
            for invariant, normalized in labels
            if invariant.casefold() in rendered or normalized in rendered
        }
        keyword_selected = any(argument in {"-k", "--keyword"} for argument in command)
        if keyword_selected and len(selected) > 1:
            violations.append(command)

        commanded_nodes = set(_test_node_arguments(command))
        covered = {
            invariant
            for invariant, expected in CAPABILITY_TEST_IDS.items()
            if commanded_nodes & set(expected)
        }
        if len(covered) > 1:
            violations.append(command)

    assert not violations, (
        "each invariant needs an independently failing command; a combined -k/OR or "
        f"multi-invariant pytest selection is not evidence: {violations!r}"
    )


def test_pro_001_inv_068_result_originates_in_the_postgresql_17_job() -> None:
    jobs = _job_blocks(_workflow_text())
    postgres_job = jobs.get(POSTGRES_PERMISSION_JOB, "")
    assert postgres_job, f"CI must declare {POSTGRES_PERMISSION_JOB!r}"
    assert re.search(r"pgvector[^\n]*pg17|postgres[^\n]*17", postgres_job, re.IGNORECASE), (
        "INV-068 must execute against the PostgreSQL 17 permission service"
    )

    node_id = CAPABILITY_TEST_IDS["INV-068"][0]
    owning_jobs = {
        job_name
        for job_name, job in jobs.items()
        if any(
            node_id in command
            for step in _step_blocks(job)
            for command in _pytest_invocations(step)
        )
    }
    assert owning_jobs == {POSTGRES_PERMISSION_JOB}, (
        "the real pg_catalog INV-068 leaf must run only in the PostgreSQL 17 job; "
        f"found {sorted(owning_jobs)!r}"
    )
    assert _capability_result_file("INV-068") in postgres_job, (
        "the PostgreSQL job must publish INV-068's own result, not let the unit lane manufacture it"
    )

    verifier_jobs = {job_name for job_name, job in jobs.items() if "verify-capabilities.sh" in job}
    assert len(verifier_jobs) == 1, "one final job must verify the joined capability evidence"
    verifier_job_name = next(iter(verifier_jobs))
    if verifier_job_name == POSTGRES_PERMISSION_JOB:
        return

    verifier_job = jobs[verifier_job_name]
    assert re.search(
        rf"(?m)^\s*needs:\s*(?:\[[^\]]*\b{re.escape(POSTGRES_PERMISSION_JOB)}\b[^\]]*\]|"
        rf"{re.escape(POSTGRES_PERMISSION_JOB)})\s*(?:#.*)?$",
        verifier_job,
    ), "the final verifier job must wait for the PostgreSQL 17 evidence producer"
    artifact_transfer = "upload-artifact@" in postgres_job and "download-artifact@" in verifier_job
    output_transfer = (
        re.search(r"(?m)^\s+outputs:\s*$", postgres_job) is not None
        and f"needs.{POSTGRES_PERMISSION_JOB}.outputs" in verifier_job
    )
    assert artifact_transfer or output_transfer, (
        "INV-068 evidence must cross the job boundary through an explicit artifact or job output"
    )


def test_pro_001_quality_report_links_results_instead_of_self_attesting() -> None:
    workflow = _workflow_text()
    report_scripts = tuple(
        script
        for script in _run_scripts(workflow)
        if "quality-report.json" in script and "capability_gates" in script
    )

    assert len(report_scripts) == 1, (
        "CI must assemble one unambiguous final quality report from executed results"
    )
    report_script = report_scripts[0]
    assert "capability_results" in report_script, (
        "the final report must link the per-invariant result artifacts"
    )
    assert "capability-results" in workflow, (
        "the command result directory must be produced and consumed by the final report"
    )
    assert (
        re.search(
            r"\{\s*name\s*:\s*['\"]passed['\"]\s+for\s+name\s+in\s+required\s*\}",
            report_script,
        )
        is None
    ), "the report may not manufacture ten passing statuses from the required-name list"


def test_pro_001_capability_verifier_rejects_prefilled_pass_claims(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "quality-report.json"
    report = {
        "primary_spec": "PRO-001",
        "head_commit": CAPABILITY_HEAD_COMMIT,
        "capability_run": {
            "id": CAPABILITY_RUN_ID,
            "head_commit": CAPABILITY_HEAD_COMMIT,
            "started_at": CAPABILITY_RUN_STARTED_AT,
        },
        "capability_gates": {invariant: "passed" for invariant in CAPABILITY_TEST_IDS},
    }
    _write_json(report_path, report)

    completed = _run_capability_verifier(report_path)

    assert completed.returncode != 0, (
        "a report-authored 'passed' string contains no command outcome and must never "
        f"authorize capability gates: {completed.stdout.strip()}"
    )


def test_pro_001_capability_verifier_accepts_only_fresh_unique_exact_result_links(
    tmp_path: Path,
) -> None:
    valid_report, _ = _write_capability_bundle(tmp_path / "valid")
    accepted = _run_capability_verifier(valid_report)
    assert accepted.returncode == 0, (
        "one fresh content-addressed result per exact invariant command must verify; "
        f"exit={accepted.returncode}: {(accepted.stderr or accepted.stdout).strip()}"
    )

    mutations = (
        "missing_gate",
        "missing_link",
        "missing_result",
        "aliased_result",
        "stale_head",
        "stale_run",
        "missing_node",
        "duplicate_node",
        "mismatched_node",
        "failed_outcome",
        "corrupt_result_digest",
        "extra_gate",
    )
    for mutation in mutations:
        report_path, result_paths = _write_capability_bundle(tmp_path / mutation)
        report = _read_json(report_path)
        gates = _mutable_mapping(report.get("capability_gates"), label="capability_gates")
        results = _mutable_mapping(report.get("capability_results"), label="capability_results")

        if mutation == "missing_gate":
            gates.pop("INV-060")
            results.pop("INV-060")
            _write_json(report_path, report)
        elif mutation == "missing_link":
            results.pop("INV-060")
            _write_json(report_path, report)
        elif mutation == "missing_result":
            result_paths["INV-060"].unlink()
        elif mutation == "aliased_result":
            results["INV-061"] = dict(
                _mutable_mapping(
                    results.get("INV-060"),
                    label="capability_results.INV-060",
                )
            )
            _write_json(report_path, report)
        elif mutation in {
            "stale_head",
            "stale_run",
            "missing_node",
            "duplicate_node",
            "mismatched_node",
            "failed_outcome",
        }:
            invariant = "INV-067" if mutation in {"missing_node", "duplicate_node"} else "INV-060"
            result = _read_json(result_paths[invariant])
            if mutation == "stale_head":
                result["head_commit"] = "f" * 40
            elif mutation == "stale_run":
                result["run_id"] = "github-run-previous-attempt-1"
            elif mutation == "missing_node":
                observed = cast(list[object], result["observed_node_ids"])
                result["observed_node_ids"] = observed[:-1]
            elif mutation == "duplicate_node":
                observed = cast(list[object], result["observed_node_ids"])
                result["observed_node_ids"] = [*observed, observed[0]]
            elif mutation == "mismatched_node":
                wrong = "packages/evals/tests/process/test_ci_bootstrap.py::test_not_authoritative"
                result["requested_node_ids"] = [wrong]
                result["observed_node_ids"] = [wrong]
                result["command"] = [
                    "uv",
                    "run",
                    "--no-sync",
                    "pytest",
                    "-q",
                    wrong,
                ]
            elif mutation == "failed_outcome":
                result["exit_code"] = 1
                result["outcome"] = "failed"
            _reseal_result(report_path, result_paths, invariant, result)
        elif mutation == "corrupt_result_digest":
            link = _mutable_mapping(
                results.get("INV-060"),
                label="capability_results.INV-060",
            )
            link["result_sha256"] = "0" * 64
            _write_json(report_path, report)
        elif mutation == "extra_gate":
            gates["INV-999"] = "passed"
            results["INV-999"] = dict(
                _mutable_mapping(
                    results.get("INV-060"),
                    label="capability_results.INV-060",
                )
            )
            _write_json(report_path, report)

        rejected = _run_capability_verifier(report_path)
        assert rejected.returncode != 0, (
            f"capability verifier accepted forged {mutation!r} evidence: {rejected.stdout.strip()}"
        )
