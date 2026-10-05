"""Runtime acceptance tests for the installed MIL-1 HTTP application."""

from __future__ import annotations

import ast
import copy
import hashlib
import http.client
import importlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import time
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import distribution
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlencode
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import psycopg
import pytest
import rfc8785
from nodetrust_contracts import QueryDelta, QueryProfile, ResearchTask, RunConfig, RunEnvelope
from nodetrust_orchestration import ArtifactMailbox
from nodetrust_storage import apply_migrations, commit_claimset, get_delta
from psycopg import sql
from psycopg.conninfo import make_conninfo

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_API_SOURCE_ROOT = _REPOSITORY_ROOT / "apps" / "api" / "src" / "nodetrust_api"
_API_PYPROJECT = _REPOSITORY_ROOT / "apps" / "api" / "pyproject.toml"
_ACCEPTED_RUN_CONFIG_PATH = _REPOSITORY_ROOT / "experiments" / "configs" / "m1-synthetic.json"

_CONFIG_HASH_FIELDS = (
    "schema_version",
    "canonicalization_version",
    "software",
    "world_clock",
    "source_policy",
    "model_assignments",
    "extraction_policy",
    "resolution_policy",
    "adjudication_policy",
    "budgets",
    "semaphores",
    "orchestration",
    "storage",
    "recording",
    "scope",
)

type _JsonValue = None | bool | int | float | str | list["_JsonValue"] | dict[str, "_JsonValue"]

SUBJECT_ID = UUID("26300000-0000-4000-8000-000000000001")
OBJECT_ID = UUID("26300000-0000-4000-8000-000000000002")
CHECKED_SOURCE_ID = UUID("26300000-0000-4000-8000-000000000003")
OVERDUE_SOURCE_ID = UUID("26300000-0000-4000-8000-000000000004")
FACT_ID = UUID("26300000-0000-4000-8000-000000000005")
MISSING_FACT_ID = UUID("26300000-0000-4000-8000-000000000099")
RUN_ID = UUID("26300000-0000-4000-8000-000000000006")
CLAIM_ID = UUID("26300000-0000-4000-8000-000000000007")
DECISION_ID = UUID("26300000-0000-4000-8000-000000000008")
EVIDENCE_ID = UUID("26300000-0000-4000-8000-000000000009")
DOCUMENT_ID = UUID("26300000-0000-4000-8000-00000000000a")
DOCUMENT_VERSION_ID = UUID("26300000-0000-4000-8000-00000000000b")

VALID_FROM = "2026-07-03"
RECORDED_AT = "2026-07-08T09:30:00Z"
PROFILE_AS_OF = "2026-07-10T12:00:00Z"
DELTA_FROM = "2026-07-03T00:00:00Z"
DELTA_TO = "2026-07-04T00:00:00Z"
UNKNOWN_REASON = "The checked filing does not disclose an ownership percentage."
OPEN_QUESTION = f"Check overdue source {OVERDUE_SOURCE_ID} for ownership percentage."
SOURCE_TEXT = "Áda owns an undisclosed percentage of Acme."
QUOTE = "Áda owns an undisclosed percentage of Acme."


@dataclass(frozen=True, slots=True)
class _RuntimeDatabase:
    url: str

    def __repr__(self) -> str:
        return "_RuntimeDatabase(url=<redacted>)"


@dataclass(frozen=True, slots=True)
class _RuntimeInputs:
    run_config_path: Path
    mailbox_root: Path
    run_config: RunConfig


@pytest.fixture(scope="module")
def runtime_database() -> Iterator[_RuntimeDatabase]:
    with _isolated_runtime_database() as database_url:
        yield _RuntimeDatabase(database_url)


@pytest.fixture
def runtime_inputs(tmp_path: Path) -> _RuntimeInputs:
    raw_config = json.loads(_ACCEPTED_RUN_CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw_config, dict)
    run_config = RunConfig.model_validate(raw_config)
    assert run_config.config_hash == _canonical_config_hash(raw_config)
    mailbox_root = tmp_path / "producer-mailbox"
    mailbox_root.mkdir()
    return _RuntimeInputs(
        run_config_path=_ACCEPTED_RUN_CONFIG_PATH,
        mailbox_root=mailbox_root,
        run_config=run_config,
    )


def test_runtime_reaches_postgres_only_through_the_public_storage_package() -> None:
    public_storage = set(getattr(importlib.import_module("nodetrust_storage"), "__all__", ()))
    public_orchestration = set(
        getattr(importlib.import_module("nodetrust_orchestration"), "__all__", ())
    )
    direct_driver_imports: list[str] = []
    internal_storage_imports: list[str] = []
    internal_orchestration_imports: list[str] = []
    non_public_storage_imports: list[str] = []
    non_public_orchestration_imports: list[str] = []
    supplemental_sql_calls: list[str] = []
    synthesized_change_ids: list[str] = []
    invented_effective_instants: list[str] = []
    ambient_identity_or_time_calls: list[str] = []
    required_factory_calls: dict[str, list[str]] = {
        "create_api_read_port": [],
        "create_run_submission_port": [],
    }

    for path in sorted(_API_SOURCE_ROOT.rglob("*.py")):
        relative_path = str(path.relative_to(_REPOSITORY_ROOT))
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative_path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                called_name = _called_name(node.func)
                if called_name in required_factory_calls:
                    required_factory_calls[called_name].append(f"{relative_path}:{node.lineno}")
            if isinstance(node, ast.Import):
                direct_driver_imports.extend(
                    f"{relative_path}:{node.lineno}:{alias.name}"
                    for alias in node.names
                    if alias.name == "psycopg" or alias.name.startswith("psycopg.")
                )
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module == "psycopg" or module.startswith("psycopg."):
                    direct_driver_imports.append(f"{relative_path}:{node.lineno}:{module}")
                if module.startswith("nodetrust_storage."):
                    internal_storage_imports.append(f"{relative_path}:{node.lineno}:{module}")
                if module.startswith("nodetrust_orchestration."):
                    internal_orchestration_imports.append(f"{relative_path}:{node.lineno}:{module}")
                if module == "nodetrust_storage":
                    non_public_storage_imports.extend(
                        f"{relative_path}:{node.lineno}:{alias.name}"
                        for alias in node.names
                        if alias.name not in public_storage
                    )
                if module == "nodetrust_orchestration":
                    non_public_orchestration_imports.extend(
                        f"{relative_path}:{node.lineno}:{alias.name}"
                        for alias in node.names
                        if alias.name not in public_orchestration
                    )
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"cursor", "execute", "executemany"}
            ):
                supplemental_sql_calls.append(f"{relative_path}:{node.lineno}:{node.func.attr}")
            elif isinstance(node, ast.Call) and _is_ambient_identity_or_time_call(node.func):
                ambient_identity_or_time_calls.append(
                    f"{relative_path}:{node.lineno}:{ast.unparse(node.func)}"
                )
            elif isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values, strict=True):
                    if (
                        isinstance(key, ast.Constant)
                        and key.value == "change_id"
                        and isinstance(value, ast.Call)
                    ):
                        synthesized_change_ids.append(f"{relative_path}:{node.lineno}")
                    if (
                        isinstance(key, ast.Constant)
                        and key.value == "effective_at"
                        and isinstance(value, ast.Call)
                    ):
                        invented_effective_instants.append(f"{relative_path}:{node.lineno}")

    configuration = tomllib.loads(_API_PYPROJECT.read_text(encoding="utf-8"))
    project = configuration.get("project")
    assert isinstance(project, dict)
    dependencies = project.get("dependencies")
    assert isinstance(dependencies, list)
    normalized_dependencies = [
        dependency.casefold().replace("_", "-")
        for dependency in dependencies
        if isinstance(dependency, str)
    ]

    missing_dependencies = [
        required
        for required in ("nodetrust-storage", "nodetrust-orchestration")
        if not any(value.startswith(required) for value in normalized_dependencies)
    ]
    invalid_factory_call_counts = {
        name: sites for name, sites in required_factory_calls.items() if len(sites) != 1
    }
    violations = {
        key: value
        for key, value in {
            "direct_driver_dependencies": [
                value for value in normalized_dependencies if value.startswith("psycopg")
            ],
            "direct_driver_imports": direct_driver_imports,
            "internal_storage_imports": internal_storage_imports,
            "internal_orchestration_imports": internal_orchestration_imports,
            "non_public_storage_imports": non_public_storage_imports,
            "non_public_orchestration_imports": non_public_orchestration_imports,
            "supplemental_sql_calls": supplemental_sql_calls,
            "synthesized_change_ids": synthesized_change_ids,
            "invented_effective_instants": invented_effective_instants,
            "ambient_identity_or_time_calls": ambient_identity_or_time_calls,
            "missing_dependencies": missing_dependencies,
            "required_factory_call_count": invalid_factory_call_counts,
        }.items()
        if value
    }
    assert violations == {}, (
        "API runtime must consume complete public storage records without direct PostgreSQL "
        f"capability or serialization-time transition identity: {violations}"
    )


def test_distribution_installs_nodetrust_api_console_entry_point() -> None:
    entry_points = [
        entry_point
        for entry_point in distribution("nodetrust-api").entry_points
        if entry_point.group == "console_scripts" and entry_point.name == "nodetrust-api"
    ]

    assert len(entry_points) == 1
    assert entry_points[0].value == "nodetrust_api.main:main"
    executable = shutil.which("nodetrust-api")
    assert executable is not None, "the installed environment must expose nodetrust-api"
    assert Path(executable).is_file()


def test_runtime_requires_database_dsn_and_fails_closed_without_it(
    runtime_inputs: _RuntimeInputs,
) -> None:
    environment = _runtime_environment(
        api_port=_free_tcp_port(),
        run_config_path=runtime_inputs.run_config_path,
        mailbox_root=runtime_inputs.mailbox_root,
    )
    environment.pop("NODETRUST_DATABASE_URL", None)

    with _runtime_process(environment) as process:
        try:
            return_code = process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pytest.fail(
                "nodetrust-api stayed live without required NODETRUST_DATABASE_URL",
                pytrace=False,
            )

    assert return_code != 0


@pytest.mark.parametrize(
    "missing_name",
    ["NODETRUST_RUN_CONFIG_PATH", "NODETRUST_MAILBOX_ROOT"],
)
def test_arc_008_runtime_requires_explicit_config_and_mailbox_inputs(
    runtime_database: _RuntimeDatabase,
    runtime_inputs: _RuntimeInputs,
    missing_name: str,
) -> None:
    environment = _runtime_environment(
        api_port=_free_tcp_port(),
        database_url=runtime_database.url,
        run_config_path=runtime_inputs.run_config_path,
        mailbox_root=runtime_inputs.mailbox_root,
    )
    environment.pop(missing_name)

    with _runtime_process(environment) as process:
        try:
            return_code = process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pytest.fail(
                f"nodetrust-api stayed live without required {missing_name}",
                pytrace=False,
            )

    assert return_code != 0


def test_arc_008_runtime_rejects_a_generated_config_with_a_stale_canonical_hash(
    runtime_database: _RuntimeDatabase,
    runtime_inputs: _RuntimeInputs,
    tmp_path: Path,
) -> None:
    stale_config = runtime_inputs.run_config.model_dump(mode="json", by_alias=True)
    stale_config["world_clock"]["seed"] += 1
    assert stale_config["config_hash"] != _canonical_config_hash(stale_config)
    stale_path = tmp_path / "stale-run-config.json"
    stale_path.write_text(json.dumps(stale_config), encoding="utf-8")
    environment = _runtime_environment(
        api_port=_free_tcp_port(),
        database_url=runtime_database.url,
        run_config_path=stale_path,
        mailbox_root=runtime_inputs.mailbox_root,
    )

    with _runtime_process(environment) as process:
        try:
            return_code = process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pytest.fail(
                "nodetrust-api stayed live with a stale RunConfig canonical hash",
                pytrace=False,
            )

    assert return_code != 0


def test_readiness_fails_closed_when_database_probe_is_unavailable(
    runtime_inputs: _RuntimeInputs,
) -> None:
    database_port = _free_tcp_port()
    api_port = _free_tcp_port()
    unavailable_database = make_conninfo(
        "postgresql://probe:probe@127.0.0.1/probe",
        port=database_port,
        connect_timeout=1,
    )
    environment = _runtime_environment(
        api_port=api_port,
        database_url=unavailable_database,
        run_config_path=runtime_inputs.run_config_path,
        mailbox_root=runtime_inputs.mailbox_root,
    )

    with _runtime_process(environment) as process:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            return_code = process.poll()
            if return_code is not None:
                assert return_code != 0
                return
            response = _try_get_json(api_port, "/readyz")
            if response is not None:
                status, payload = response
                assert status == 503
                assert payload != {"status": "ready"}
                return
            time.sleep(0.05)

    pytest.fail(
        "runtime neither refused startup nor exposed a non-ready database probe",
        pytrace=False,
    )


def test_runtime_defaults_to_loopback_and_serves_postgres_generated_knowledge(
    runtime_database: _RuntimeDatabase,
    runtime_inputs: _RuntimeInputs,
) -> None:
    port = _free_tcp_port()
    environment = _runtime_environment(
        api_port=port,
        database_url=runtime_database.url,
        run_config_path=runtime_inputs.run_config_path,
        mailbox_root=runtime_inputs.mailbox_root,
    )
    environment.pop("NODETRUST_API_HOST", None)
    with psycopg.connect(runtime_database.url, autocommit=True) as connection:
        retained_delta = get_delta(
            connection,
            SUBJECT_ID,
            start=datetime.fromisoformat(DELTA_FROM.replace("Z", "+00:00")),
            end=datetime.fromisoformat(DELTA_TO.replace("Z", "+00:00")),
            temporal_view="world",
        )
    assert len(retained_delta.changes) == 1
    retained_change_id = retained_delta.changes[0].change_id

    with _runtime_process(environment) as process:
        _wait_until_ready(process, port)
        non_loopback_addresses = _non_loopback_ipv4_addresses()
        assert non_loopback_addresses, "runtime test host must expose a non-loopback address"
        assert all(not _can_connect(address, port) for address in non_loopback_addresses), (
            "default runtime binding must not expose a non-loopback interface"
        )

        profile_status, profile_payload = _get_json(
            port,
            f"/profiles/{SUBJECT_ID}?{urlencode({'as_of': PROFILE_AS_OF})}",
        )
        delta_status, delta_payload = _get_json(
            port,
            f"/deltas/{SUBJECT_ID}?"
            + urlencode(
                {
                    "from": DELTA_FROM,
                    "to": DELTA_TO,
                    "temporal_view": "world",
                }
            ),
        )
        citation_status, citation_payload = _get_json(
            port,
            f"/facts/{FACT_ID}/explanation?{urlencode({'version': 1})}",
        )
        missing_fact_status, missing_fact_payload = _get_json(
            port,
            f"/facts/{MISSING_FACT_ID}/explanation?{urlencode({'version': 1})}",
        )

    assert profile_status == delta_status == 200

    profile = QueryProfile.model_validate(profile_payload)
    assert profile.document_type == "PROFILE_RESULT"
    assert profile.entity_ref == SUBJECT_ID
    assert profile.accepted_facts is not None
    assert len(profile.accepted_facts) == 1
    accepted = profile.accepted_facts[0]
    assert accepted.fact.fact_id == FACT_ID
    assert accepted.fact.predicate == "OWNS"
    assert accepted.fact.status == "accepted"
    assert accepted.fact.confidence == pytest.approx(0.91)
    assert accepted.fact.qualifiers is not None
    assert accepted.fact.qualifiers.percentage is None
    assert accepted.fact.qualifiers.percentage_unknown_reason == UNKNOWN_REASON
    assert accepted.fact.evidence_ids == [EVIDENCE_ID]
    assert len(accepted.citation_chain_refs) == 1
    assert profile.unknowns is not None
    assert any(item.value is None and item.reason == UNKNOWN_REASON for item in profile.unknowns)
    assert profile.coverage is not None
    assert profile.coverage.sources_checked == [CHECKED_SOURCE_ID]
    assert profile.coverage.sources_overdue == [OVERDUE_SOURCE_ID]
    assert OPEN_QUESTION in profile.coverage.unresolved

    QueryDelta.model_validate(delta_payload)
    assert isinstance(delta_payload, dict)
    assert delta_payload["kind"] == "delta_result"
    assert delta_payload["temporal_view"] == "world"
    assert delta_payload["outcome"] == "changes"
    changes = delta_payload["changes"]
    assert isinstance(changes, list)
    assert len(changes) == 1
    change = changes[0]
    assert isinstance(change, dict)
    assert change["change_id"] == retained_change_id
    assert change["change_type"] == "created"
    assert change["cause"] == "new_evidence"
    assert change["effective_at"] == VALID_FROM
    assert change["detected_at"] == RECORDED_AT
    assert change["evidence_added"] == [str(EVIDENCE_ID)]
    assert change["citations"] == [{"fact_id": str(FACT_ID), "evidence_id": str(EVIDENCE_ID)}]

    assert citation_status == 409
    assert citation_payload == {
        "detail": {
            "code": "CITATION_CHAIN_NOT_READY",
            "run_id": str(RUN_ID),
            "run_state": "checkpointing",
            "verification_state": "pending",
            "next_option": "Retry after checkpoint verification completes.",
        }
    }
    assert missing_fact_status == 404
    assert missing_fact_payload == {"detail": {"code": "FACT_NOT_FOUND"}}


def test_arc_008_run_submission_uses_worldclock_and_config_derived_stable_identities(
    runtime_database: _RuntimeDatabase,
    runtime_inputs: _RuntimeInputs,
    tmp_path: Path,
) -> None:
    first_root = tmp_path / "first-mailbox"
    second_root = tmp_path / "second-mailbox"
    changed_root = tmp_path / "changed-config-mailbox"
    for root in (first_root, second_root, changed_root):
        root.mkdir()

    request: dict[str, object] = {
        "document_type": "PROFILE_REQUEST",
        "schema_version": "1.0.0",
        "entity_ref": str(SUBJECT_ID),
        "as_of": runtime_inputs.run_config.world_clock.as_of.isoformat(),
    }
    first = _submit_run(
        runtime_database.url,
        runtime_inputs.run_config_path,
        first_root,
        request,
    )
    restarted = _submit_run(
        runtime_database.url,
        runtime_inputs.run_config_path,
        first_root,
        request,
    )
    independent = _submit_run(
        runtime_database.url,
        runtime_inputs.run_config_path,
        second_root,
        request,
    )

    changed_config_payload = copy.deepcopy(
        runtime_inputs.run_config.model_dump(mode="json", by_alias=True)
    )
    changed_config_payload["world_clock"]["seed"] += 1
    changed_config_payload["config_hash"] = _canonical_config_hash(changed_config_payload)
    changed_config = RunConfig.model_validate(changed_config_payload)
    changed_config_path = tmp_path / "changed-run-config.json"
    changed_config_path.write_text(
        json.dumps(changed_config.model_dump(mode="json", by_alias=True)),
        encoding="utf-8",
    )
    changed = _submit_run(
        runtime_database.url,
        changed_config_path,
        changed_root,
        request,
    )

    first_task = _read_research_task(first_root)
    independent_task = _read_research_task(second_root)
    changed_task = _read_research_task(changed_root)

    assert restarted == first
    assert independent.run_id == first.run_id
    assert independent_task.task_id == first_task.task_id
    assert first_task.run_id == first.run_id
    assert first_task.task_id != first.run_id
    assert changed.run_id != first.run_id
    assert changed_task.task_id != first_task.task_id
    assert first.config_hash == runtime_inputs.run_config.config_hash
    assert changed.config_hash == changed_config.config_hash
    assert first.recorded_from == runtime_inputs.run_config.world_clock.as_of
    assert first.started_at is None
    assert first_task.seed == runtime_inputs.run_config.world_clock.seed
    assert changed_task.seed == changed_config.world_clock.seed


def test_runtime_database_principal_cannot_insert_fact_versions(
    runtime_database: _RuntimeDatabase,
) -> None:
    with psycopg.connect(runtime_database.url, autocommit=True) as connection:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(
                "INSERT INTO public.fact_versions (fact_id, version_no) VALUES (%s, 1)",
                (uuid4(),),
            )


def test_arc_008_runtime_database_uses_the_exact_api_login_boundary(
    runtime_database: _RuntimeDatabase,
) -> None:
    with psycopg.connect(runtime_database.url) as connection:
        principal = connection.execute("SELECT current_user, session_user").fetchone()

    assert principal == ("nodetrust_api", "nodetrust_api")


def _submit_run(
    database_url: str,
    run_config_path: Path,
    mailbox_root: Path,
    request: dict[str, object],
) -> RunEnvelope:
    port = _free_tcp_port()
    environment = _runtime_environment(
        api_port=port,
        database_url=database_url,
        run_config_path=run_config_path,
        mailbox_root=mailbox_root,
    )
    with _runtime_process(environment) as process:
        _wait_until_ready(process, port)
        status, payload = _post_json(port, "/runs", request)

    assert status == 202, payload
    return RunEnvelope.model_validate(payload)


def _read_research_task(mailbox_root: Path) -> ResearchTask:
    mailbox = ArtifactMailbox(mailbox_root, max_artifact_bytes=1_000_000)
    ready = mailbox.list_ready(target_actor="researcher")
    assert len(ready) == 1
    lease = mailbox.claim_next(target_actor="researcher", owner_id="t307-inspector")
    assert lease is not None
    try:
        payload = mailbox.read_payload(lease, owner_id="t307-inspector")
    finally:
        mailbox.release(lease, owner_id="t307-inspector")
    return ResearchTask.model_validate_json(payload)


def _canonical_config_hash(config: dict[str, Any]) -> str:
    normalized = copy.deepcopy(config)
    normalized["source_policy"]["adapters"].sort(key=lambda item: item["adapter"])
    normalized["source_policy"]["denied_adapters"].sort()
    normalized["model_assignments"].sort(key=lambda item: item["role"])
    normalized["semaphores"]["per_source"].sort(key=lambda item: item["adapter"])
    normalized["scope"]["feature_ids"].sort()
    normalized["scope"]["query_classes"].sort()
    projection = {field: normalized[field] for field in _CONFIG_HASH_FIELDS}
    return hashlib.sha256(rfc8785.dumps(cast(_JsonValue, projection))).hexdigest()


def _called_name(function: ast.expr) -> str | None:
    if isinstance(function, ast.Name):
        return function.id
    if isinstance(function, ast.Attribute):
        return function.attr
    return None


def _is_ambient_identity_or_time_call(function: ast.expr) -> bool:
    if isinstance(function, ast.Name):
        return function.id in {
            "uuid1",
            "uuid4",
            "randint",
            "randrange",
            "random",
            "token_bytes",
            "token_hex",
            "token_urlsafe",
        }
    if not isinstance(function, ast.Attribute) or not isinstance(function.value, ast.Name):
        return False
    return (function.value.id, function.attr) in {
        ("date", "today"),
        ("datetime", "now"),
        ("datetime", "utcnow"),
        ("os", "urandom"),
        ("secrets", "token_bytes"),
        ("secrets", "token_hex"),
        ("secrets", "token_urlsafe"),
        ("time", "time"),
        ("time", "time_ns"),
        ("uuid", "uuid1"),
        ("uuid", "uuid4"),
    }


def _runtime_environment(
    *,
    api_port: int,
    run_config_path: Path,
    mailbox_root: Path,
    database_url: str | None = None,
) -> dict[str, str]:
    environment = os.environ.copy()
    environment["NODETRUST_API_PORT"] = str(api_port)
    environment["NODETRUST_RUN_CONFIG_PATH"] = str(run_config_path)
    environment["NODETRUST_MAILBOX_ROOT"] = str(mailbox_root)
    environment["PYTHONUNBUFFERED"] = "1"
    if database_url is not None:
        environment["NODETRUST_DATABASE_URL"] = database_url
    return environment


@contextmanager
def _runtime_process(environment: dict[str, str]) -> Iterator[subprocess.Popen[str]]:
    executable = shutil.which("nodetrust-api")
    assert executable is not None, "the installed environment must expose nodetrust-api"
    process = subprocess.Popen(
        [executable],
        cwd=_REPOSITORY_ROOT,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if process.stdout is not None:
            process.stdout.close()


def _wait_until_ready(process: subprocess.Popen[str], port: int) -> None:
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        return_code = process.poll()
        if return_code is not None:
            output = process.stdout.read() if process.stdout is not None else ""
            pytest.fail(
                f"nodetrust-api exited before readiness ({return_code}): {output}",
                pytrace=False,
            )
        response = _try_get_json(port, "/readyz")
        if response is not None:
            status, payload = response
            if status == 200:
                assert payload == {"status": "ready"}
                return
        time.sleep(0.05)
    pytest.fail("nodetrust-api did not become ready", pytrace=False)


def _get_json(port: int, target: str) -> tuple[int, object]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", target)
        response = connection.getresponse()
        raw_payload = response.read().decode("utf-8")
        try:
            payload: object = json.loads(raw_payload)
        except json.JSONDecodeError:
            pytest.fail(
                f"runtime returned non-JSON HTTP {response.status}: {raw_payload!r}",
                pytrace=False,
            )
        return response.status, payload
    finally:
        connection.close()


def _post_json(
    port: int,
    target: str,
    body: dict[str, object],
) -> tuple[int, object]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request(
            "POST",
            target,
            body=json.dumps(body),
            headers={"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        raw_payload = response.read().decode("utf-8")
        try:
            payload: object = json.loads(raw_payload)
        except json.JSONDecodeError:
            pytest.fail(
                f"runtime returned non-JSON HTTP {response.status}: {raw_payload!r}",
                pytrace=False,
            )
        return response.status, payload
    finally:
        connection.close()


def _try_get_json(port: int, target: str) -> tuple[int, object] | None:
    try:
        return _get_json(port, target)
    except (ConnectionError, json.JSONDecodeError, OSError):
        return None


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _can_connect(address: str, port: int) -> bool:
    try:
        with socket.create_connection((address, port), timeout=0.25):
            return True
    except OSError:
        return False


def _non_loopback_ipv4_addresses() -> tuple[str, ...]:
    addresses: set[str] = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            addresses.add(str(probe.getsockname()[0]))
    except OSError:
        pass
    try:
        addresses.update(
            str(result[4][0])
            for result in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
        )
    except OSError:
        pass
    return tuple(sorted(address for address in addresses if not address.startswith("127.")))


@contextmanager
def _isolated_runtime_database() -> Iterator[str]:
    base_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if base_url is None:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for runtime PostgreSQL tests")

    admin_url = make_conninfo(base_url, dbname="postgres")
    suffix = uuid4().hex[:16]
    database_name = f"nodetrust_t307_{suffix}"
    password = secrets.token_urlsafe(24)
    original_role_state: tuple[bool, str | None] | None = None

    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))

    isolated_url = make_conninfo(base_url, dbname=database_name)
    try:
        with psycopg.connect(isolated_url, autocommit=True) as bootstrap:
            apply_migrations(bootstrap)
        with psycopg.connect(admin_url, autocommit=True) as admin:
            role_state = admin.execute(
                "SELECT rolcanlogin, rolpassword FROM pg_authid WHERE rolname = 'nodetrust_api'"
            ).fetchone()
            assert role_state is not None, "migrations must provision nodetrust_api"
            original_role_state = (bool(role_state[0]), cast(str | None, role_state[1]))
            admin.execute(
                sql.SQL("ALTER ROLE nodetrust_api LOGIN PASSWORD {}").format(
                    sql.Literal(password),
                )
            )
        with psycopg.connect(isolated_url) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            receipt = commit_claimset(connection, _commit_batch())
            assert receipt["status"] == "committed"
            connection.commit()

        runtime_url = make_conninfo(
            isolated_url,
            user="nodetrust_api",
            password=password,
        )
        yield runtime_url
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database_name))
            )
            if original_role_state is not None:
                original_can_login, original_password = original_role_state
                password_clause = (
                    sql.SQL("NULL") if original_password is None else sql.Literal(original_password)
                )
                admin.execute(
                    sql.SQL("ALTER ROLE nodetrust_api PASSWORD {}").format(password_clause)
                )
                admin.execute(
                    sql.SQL("ALTER ROLE nodetrust_api {} ").format(
                        sql.SQL("LOGIN" if original_can_login else "NOLOGIN")
                    )
                )


def _commit_batch() -> dict[str, Any]:
    config_hash = _digest("T263 runtime config")
    semantic_digest = _digest("T263 accepted OWNS claim")
    artifact_digest = _digest("T263 semantic artifact")
    claimset_id = uuid5(NAMESPACE_URL, "T263 claimset")
    document_digest = f"sha256:{hashlib.sha256(SOURCE_TEXT.encode()).hexdigest()}"
    start_offset = SOURCE_TEXT.index(QUOTE)
    end_offset = start_offset + len(QUOTE)

    claim = {
        "claim_id": str(CLAIM_ID),
        "subject_ref": {"kind": "resolved", "entity_id": str(SUBJECT_ID)},
        "predicate": "OWNS",
        "object_ref": {"kind": "resolved", "entity_id": str(OBJECT_ID)},
        "qualifiers": {
            "percentage": None,
            "percentage_unknown_reason": UNKNOWN_REASON,
        },
        "evidence_ids": [str(EVIDENCE_ID)],
        "extractor_provider": "mistral",
        "extractor_version": "extractor-1",
        "extractor_model": "mistral-large",
        "prompt_version": "extract-1",
        "run_id": str(RUN_ID),
        "semantic_digest": semantic_digest,
    }
    proposal = {
        "evidence_id": str(EVIDENCE_ID),
        "document_version_id": str(DOCUMENT_VERSION_ID),
        "source_id": str(CHECKED_SOURCE_ID),
        "start_offset": start_offset,
        "end_offset": end_offset,
        "quoted_text": QUOTE,
    }
    document = {
        "document_version_id": str(DOCUMENT_VERSION_ID),
        "document_id": str(DOCUMENT_ID),
        "source_id": str(CHECKED_SOURCE_ID),
        "content_digest": document_digest,
        "blob_ref": f"blob:{document_digest}",
        "retrieval_context": {
            "locator": "https://example.test/t263/filing",
            "mode": "synthetic",
        },
        "published_at": "2026-07-04T08:00:00Z",
        "fetched_at": RECORDED_AT,
    }
    run_state = {
        "run_id": str(RUN_ID),
        "attempt_number": 1,
        "predecessor_run_id": None,
        "config_hash": config_hash,
        "code_commit": "2" * 40,
        "execution": {"mode": "synthetic"},
        "state": {
            "state": "checkpointing",
            "checkpoint_id": str(uuid5(NAMESPACE_URL, "T263 checkpoint")),
            "verification_state": "pending",
        },
        "semantic_projection": {
            "projection_version": "1.0.0",
            "canonicalization": "RFC8785",
            "digest_algorithm": "sha256",
            "semantic_digest": artifact_digest,
            "artifact_id": str(uuid5(NAMESPACE_URL, "T263 semantic artifact")),
        },
        "source_snapshot": {
            "snapshot_id": "t263-two-source-snapshot",
            "digest_algorithm": "sha256",
            "digest": _digest("T263 source snapshot"),
        },
        "coverage": {
            "status": "complete",
            "scope_total": 2,
            "checked": 1,
            "failed": 0,
            "unresolved": 1,
            "open_questions": [OPEN_QUESTION],
        },
        "started_at": RECORDED_AT,
        "finished_at": None,
        "recorded_from": RECORDED_AT,
        "recorded_to": None,
    }
    payload = {
        "claimset_id": str(claimset_id),
        "run_id": str(RUN_ID),
        "producer_config_hash": config_hash,
        "claims": [claim],
        "evidence": [proposal],
        "document_versions": [{"document_version_id": str(DOCUMENT_VERSION_ID)}],
    }
    return {
        "signed_claimset": {
            "envelope": {
                "protected": {
                    "claimset_id": str(claimset_id),
                    "run_id": str(RUN_ID),
                }
            },
            "payload": payload,
        },
        "source_records": [
            _source_record(CHECKED_SOURCE_ID, "t263-checked-source"),
            _source_record(OVERDUE_SOURCE_ID, "t263-overdue-source"),
        ],
        "document_versions": [document],
        "judged_evidence": [
            {
                "evidence_id": str(EVIDENCE_ID),
                "document_version_id": str(DOCUMENT_VERSION_ID),
                "start_offset": start_offset,
                "end_offset": end_offset,
                "quoted_text": QUOTE,
                "entailment": {"verdict": "entailed"},
                "independence_group": "official-filing",
            }
        ],
        "decision_events": [
            {
                "decision_id": str(DECISION_ID),
                "claim_id": str(CLAIM_ID),
                "run_id": str(RUN_ID),
                "config_hash": config_hash,
                "policy_version": "policy-1",
                "decided_at": RECORDED_AT,
                "disposition": "accept",
                "reason_codes": ["authoritative_source"],
                "extractor_provider": "mistral",
                "judge_provider": "openai",
                "accepted_fact_refs": [str(FACT_ID)],
            }
        ],
        "fact_projections": [
            {
                "fact_id": str(FACT_ID),
                "version_no": 1,
                "subject_id": str(SUBJECT_ID),
                "predicate": "OWNS",
                "object_id": str(OBJECT_ID),
                "qualifiers": {
                    "percentage": None,
                    "percentage_unknown_reason": UNKNOWN_REASON,
                },
                "valid_from": VALID_FROM,
                "valid_to": None,
                "date_unknown_reason": None,
                "recorded_from": RECORDED_AT,
                "recorded_to": None,
                "status": "accepted",
                "change_op": "create",
                "evidence_ids": [str(EVIDENCE_ID)],
                "confidence": 0.91,
                "retirement_evidence_id": None,
                "policy_version": "policy-1",
                "extractor_version": "extractor-1",
                "taxonomy_version": "taxonomy-1",
                "run_id": str(RUN_ID),
            }
        ],
        "follow_up_tasks": [],
        "run_state": run_state,
    }


def _source_record(source_id: UUID, source_key: str) -> dict[str, Any]:
    return {
        "source_id": str(source_id),
        "source_key": source_key,
        "source_version": 1,
        "name": source_key.replace("-", " ").title(),
        "kind": "filing_system",
        "eligibility": {
            "source_class": "primary",
            "producer_use": "evidence",
            "policy_version": "source-policy-1",
            "reason": "Approved public source.",
        },
        "legal": {
            "licence": {"identifier": "public-record"},
            "terms": {"url": "https://example.test/terms"},
        },
        "status": {"state": "active", "reason": None},
    }


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()
