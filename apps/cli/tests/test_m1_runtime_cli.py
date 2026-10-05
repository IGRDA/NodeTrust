from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, urlsplit

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CAPABILITIES_PATH = REPOSITORY_ROOT / "configs/local/capabilities.toml"


@dataclass(frozen=True)
class _Route:
    response: object
    status: int = 200
    delay_seconds: float = 0.0


@dataclass(frozen=True)
class _ObservedRequest:
    method: str
    path: str
    query: Mapping[str, list[str]]
    body: object | None


class _LoopbackServer(ThreadingHTTPServer):
    daemon_threads = True

    routes: Mapping[tuple[str, str], _Route]
    observed: queue.Queue[_ObservedRequest]


class _LoopbackHandler(BaseHTTPRequestHandler):
    server: _LoopbackServer

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._serve_route()

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._serve_route()

    def log_message(self, _format: str, *args: object) -> None:
        del args

    def _serve_route(self) -> None:
        parsed_path = urlsplit(self.path)
        body_length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(body_length) if body_length else b""
        body = json.loads(raw_body) if raw_body else None
        self.server.observed.put(
            _ObservedRequest(
                method=self.command,
                path=parsed_path.path,
                query=parse_qs(parsed_path.query),
                body=body,
            )
        )

        route = self.server.routes.get((self.command, parsed_path.path))
        if route is None:
            self.send_error(404)
            return
        if route.delay_seconds:
            time.sleep(route.delay_seconds)

        encoded = json.dumps(route.response, separators=(",", ":")).encode()
        self.send_response(route.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        try:
            self.wfile.write(encoded)
        except BrokenPipeError:
            # Expected when the bounded client abandons a deliberately slow response.
            pass


@contextmanager
def _serve_loopback(
    routes: Mapping[tuple[str, str], _Route],
) -> Iterator[tuple[str, queue.Queue[_ObservedRequest]]]:
    server = _LoopbackServer(("127.0.0.1", 0), _LoopbackHandler)
    server.routes = routes
    server.observed = queue.Queue()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    assert isinstance(host, str)
    assert isinstance(port, int)
    try:
        yield f"http://{host}:{port}", server.observed
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _closed_environment(overrides: Mapping[str, str]) -> dict[str, str]:
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("NODETRUST_")
    }
    environment.update(overrides)
    return environment


def _run_cli(
    arguments: Sequence[str],
    *,
    environment: Mapping[str, str],
    timeout_seconds: float = 8.0,
) -> subprocess.CompletedProcess[str]:
    executable = shutil.which("nodetrust")
    assert executable is not None, "the installed nodetrust console script is required"
    return subprocess.run(
        [executable, *arguments],
        cwd=REPOSITORY_ROOT,
        env=_closed_environment(environment),
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout_seconds,
    )


def _json_success(result: subprocess.CompletedProcess[str]) -> dict[str, object]:
    assert result.returncode == 0, (
        f"nodetrust exited {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    try:
        parsed = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        pytest.fail(f"successful CLI output is not one JSON object: {error}")
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def _json_failure(
    result: subprocess.CompletedProcess[str],
    *,
    expected_exit_code: int,
) -> dict[str, object]:
    assert result.returncode == expected_exit_code, (
        f"nodetrust exited {result.returncode}, expected {expected_exit_code}"
        f"\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert result.stdout == ""
    try:
        parsed = json.loads(result.stderr)
    except json.JSONDecodeError as error:
        pytest.fail(f"failed CLI output is not one JSON object: {error}")
    assert isinstance(parsed, dict)
    typed = cast(dict[str, object], parsed)
    assert (
        result.stderr
        == json.dumps(
            typed,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        + "\n"
    )
    return typed


def _assert_recovery_error(
    result: subprocess.CompletedProcess[str],
    *,
    expected_exit_code: int,
    operation: str | None,
    expected_code: str | None = None,
) -> dict[str, object]:
    payload = _json_failure(result, expected_exit_code=expected_exit_code)
    assert set(payload) == {"error", "operation", "schema_version", "status", "type"}
    assert payload["operation"] == operation
    assert payload["schema_version"] == "1.0.0"
    assert payload["status"] == "failed"
    assert payload["type"] == "recovery_error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert set(error) == {"actionable_options", "code", "message", "next_action"}
    if expected_code is not None:
        assert error["code"] == expected_code
    assert isinstance(error["code"], str) and error["code"]
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["next_action"], str) and error["next_action"]
    options = error["actionable_options"]
    assert isinstance(options, list)
    assert all(isinstance(option, str) and option for option in options)
    return payload


def _http_environment(api_base_url: str) -> dict[str, str]:
    return {
        "NODETRUST_API_BASE_URL": api_base_url,
        "NODETRUST_HTTP_CONNECT_TIMEOUT_SECONDS": "0.20",
        "NODETRUST_HTTP_READ_TIMEOUT_SECONDS": "0.40",
    }


def test_installed_cli_composes_http_client_for_run_status_and_fact_explanation() -> None:
    entity_id = "4aec206f-e298-4596-bb29-626ce451aeb2"
    run_id = "9260dad5-d725-46b2-92d6-33cd99f2a242"
    fact_id = "79f11488-04ed-49fd-9792-1037e1f781d5"
    run_submission = {"run_id": run_id, "state": "queued"}
    run_status = {
        "run_id": run_id,
        "state": "partial",
        "actionable_options": ["resume from retained checkpoint"],
    }
    fact_explanation = {
        "fact_id": fact_id,
        "versions": ["v1"],
        "evidence": [{"source_id": "gleif", "span": "ultimate parent"}],
        "decisions": ["CREATE"],
        "causes": ["source_observation"],
    }
    routes = {
        ("POST", "/runs"): _Route(run_submission, status=202),
        ("GET", f"/runs/{run_id}"): _Route(run_status),
        ("GET", f"/facts/{fact_id}/explanation"): _Route(fact_explanation),
    }

    with _serve_loopback(routes) as (api_base_url, observed):
        environment = _http_environment(api_base_url)
        submitted = _json_success(
            _run_cli(
                ["run", "--entity", entity_id, "--as-of", "2026-09-07"],
                environment=environment,
            )
        )
        status = _json_success(_run_cli(["run", "status", run_id], environment=environment))
        explanation = _json_success(
            _run_cli(["facts", "explain", fact_id], environment=environment)
        )

    assert submitted == run_submission
    assert status == run_status
    assert explanation == fact_explanation
    requests = [observed.get_nowait() for _ in range(3)]
    assert requests == [
        _ObservedRequest(
            method="POST",
            path="/runs",
            query={},
            body={
                "document_type": "PROFILE_REQUEST",
                "schema_version": "1.0.0",
                "entity_ref": entity_id,
                "as_of": "2026-09-07T00:00:00Z",
            },
        ),
        _ObservedRequest(
            method="GET",
            path=f"/runs/{run_id}",
            query={},
            body=None,
        ),
        _ObservedRequest(
            method="GET",
            path=f"/facts/{fact_id}/explanation",
            query={},
            body=None,
        ),
    ]


_GRAPH_DATABASE_URL = "postgresql://projector:projector-password-secret@postgres.test/nodetrust"
_GRAPH_URI = "bolt://graph.test:7687"
_GRAPH_USERNAME = "graph-operator"
_GRAPH_PASSWORD = "graph-password-secret"
_GRAPH_SEMANTIC_DIGEST = f"sha256:{'d' * 64}"


def _write_graph_runtime_spies(module_root: Path) -> None:
    module_root.mkdir()
    (module_root / "nodetrust_storage.py").write_text(
        """from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from uuid import UUID


@dataclass(frozen=True, slots=True)
class OutboxRecord:
    position: int
    aggregate_type: str
    aggregate_id: UUID
    event_type: str
    payload: Mapping[str, object]
    recorded_at: datetime
    projected_at: datetime | None


_AGGREGATE_ID = UUID("00000000-0000-4000-8000-000000000428")
_EVENTS = (
    OutboxRecord(
        position=1,
        aggregate_type="fact",
        aggregate_id=_AGGREGATE_ID,
        event_type="fact.accepted",
        payload=MappingProxyType({"fact_id": "fact-1", "status": "accepted"}),
        recorded_at=datetime(2026, 9, 8, 12, 0, tzinfo=UTC),
        projected_at=datetime(2026, 9, 8, 12, 1, tzinfo=UTC),
    ),
    OutboxRecord(
        position=2,
        aggregate_type="fact",
        aggregate_id=_AGGREGATE_ID,
        event_type="fact.retired",
        payload=MappingProxyType({"fact_id": "fact-1", "status": "retired"}),
        recorded_at=datetime(2026, 9, 8, 12, 2, tzinfo=UTC),
        projected_at=None,
    ),
)


def _record(value: object) -> None:
    path = Path(os.environ["T428_GRAPH_JOURNAL"])
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\\n")


class _ProjectorDatabasePort:
    def probe(self) -> None:
        _record({"operation": "projector.probe"})

    def read_outbox(
        self,
        *,
        after_event_id: int,
        limit: int,
        include_projected: bool = False,
    ) -> object:
        _record(
            {
                "after_event_id": after_event_id,
                "include_projected": include_projected,
                "limit": limit,
                "operation": "projector.read_outbox",
            }
        )
        return tuple(
            event
            for event in _EVENTS
            if event.position > after_event_id
            and (include_projected or event.projected_at is None)
        )[:limit]


def create_projector_database_port(dsn: str) -> object:
    _record(
        {
            "dsn": dsn,
            "operation": "create_projector_database_port",
        }
    )
    return _ProjectorDatabasePort()
"""
    )
    (module_root / "nodetrust_graph_projection.py").write_text(
        f'''from __future__ import annotations

import json
import os
from pathlib import Path


def _record(value: object) -> None:
    path = Path(os.environ["T428_GRAPH_JOURNAL"])
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\\n")


def _field(value: object, name: str) -> object:
    if isinstance(value, dict):
        return value[name]
    return getattr(value, name)


class OutboxEvent:
    def __init__(self, *, event_id: int, event_type: str, payload: object) -> None:
        self.event_id = event_id
        self.event_type = event_type
        self.payload = payload


class _ProjectionRuntime:
    def __init__(self, outbox: object) -> None:
        self._outbox = outbox

    def rebuild_from_event_zero(self) -> int:
        _record({{"operation": "graph.rebuild_from_event_zero"}})
        if os.environ.get("T428_GRAPH_FAILURE") == "projection":
            raise RuntimeError(
                "projection failed with projector-password-secret and graph-password-secret"
            )
        events = self._outbox.read_after(0)
        _record(
            {{
                "event_ids": [_field(event, "event_id") for event in events],
                "operation": "graph.observed_events",
            }}
        )
        return len(events)

    def close(self) -> None:
        _record({{"operation": "graph.close"}})


def create_neo4j_runtime(
    *,
    uri: str,
    username: str,
    password: str,
    database: str,
    projection_name: str,
    outbox: object,
) -> object:
    _record(
        {{
            "database": database,
            "operation": "create_neo4j_runtime",
            "outbox_has_read_after": callable(getattr(outbox, "read_after", None)),
            "password": password,
            "projection_name": projection_name,
            "uri": uri,
            "username": username,
        }}
    )
    return _ProjectionRuntime(outbox)


def semantic_event_digest(events: object) -> str:
    event_ids = [_field(event, "event_id") for event in events]
    _record(
        {{
            "event_ids": event_ids,
            "operation": "semantic_event_digest",
        }}
    )
    return "{_GRAPH_SEMANTIC_DIGEST}"
'''
    )


def _graph_environment(tmp_path: Path) -> tuple[dict[str, str], Path]:
    module_root = tmp_path / "public-runtime-spies"
    journal = tmp_path / "graph-runtime-journal.jsonl"
    _write_graph_runtime_spies(module_root)
    return (
        {
            "NODETRUST_PROJECTOR_DATABASE_URL": _GRAPH_DATABASE_URL,
            "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST": _GRAPH_URI,
            "NODETRUST_GRAPH_USERNAME": _GRAPH_USERNAME,
            "NODETRUST_GRAPH_PASSWORD": _GRAPH_PASSWORD,
            "PYTHONPATH": str(module_root),
            "T428_GRAPH_JOURNAL": str(journal),
        },
        journal,
    )


def _graph_journal(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [
        cast(dict[str, object], json.loads(line)) for line in path.read_text().splitlines() if line
    ]


def test_graph_rebuild_composes_only_preconfigured_public_capabilities(
    tmp_path: Path,
) -> None:
    environment, journal = _graph_environment(tmp_path)

    result = _run_cli(["graph", "rebuild"], environment=environment)

    rebuilt = _json_success(result)
    assert rebuilt == {
        "events_applied": 2,
        "from_event_id": 0,
        "semantic_digest": _GRAPH_SEMANTIC_DIGEST,
        "status": "completed",
    }
    combined_output = f"{result.stdout}\n{result.stderr}"
    assert "projector-password-secret" not in combined_output
    assert _GRAPH_PASSWORD not in combined_output

    records = _graph_journal(journal)
    assert records[0] == {
        "dsn": _GRAPH_DATABASE_URL,
        "operation": "create_projector_database_port",
    }
    assert {
        "database": "neo4j",
        "operation": "create_neo4j_runtime",
        "outbox_has_read_after": True,
        "password": _GRAPH_PASSWORD,
        "projection_name": "nodetrust",
        "uri": _GRAPH_URI,
        "username": _GRAPH_USERNAME,
    } in records
    assert {"operation": "graph.rebuild_from_event_zero"} in records
    assert {
        "after_event_id": 0,
        "include_projected": True,
        "limit": 1000,
        "operation": "projector.read_outbox",
    } in records
    assert {
        "event_ids": [1, 2],
        "operation": "semantic_event_digest",
    } in records
    assert records.count({"operation": "graph.close"}) == 1
    assert records[-1] == {"operation": "graph.close"}


def test_graph_rebuild_closes_projection_after_a_safe_actionable_failure(
    tmp_path: Path,
) -> None:
    environment, journal = _graph_environment(tmp_path)
    environment["T428_GRAPH_FAILURE"] = "projection"

    result = _run_cli(["graph", "rebuild"], environment=environment)

    assert result.returncode == 1
    assert result.stdout == ""
    diagnostics = result.stderr.lower()
    assert "graph" in diagnostics
    assert any(action in diagnostics for action in ("check", "retry", "verify"))
    assert "traceback" not in diagnostics
    assert "projector-password-secret" not in diagnostics
    assert _GRAPH_PASSWORD not in diagnostics
    records = _graph_journal(journal)
    assert {"operation": "graph.rebuild_from_event_zero"} in records
    assert records.count({"operation": "graph.close"}) == 1
    assert records[-1] == {"operation": "graph.close"}


@pytest.mark.parametrize(
    ("environment_key", "invalid_value"),
    [
        pytest.param("NODETRUST_PROJECTOR_DATABASE_URL", None, id="missing-projector-dsn"),
        pytest.param("NODETRUST_GRAPH_ENDPOINT_ALLOWLIST", None, id="missing-graph-endpoint"),
        pytest.param("NODETRUST_GRAPH_USERNAME", None, id="missing-graph-username"),
        pytest.param("NODETRUST_GRAPH_PASSWORD", None, id="missing-graph-password"),
        pytest.param(
            "NODETRUST_PROJECTOR_DATABASE_URL",
            "not-a-postgresql-dsn",
            id="invalid-projector-dsn",
        ),
        pytest.param(
            "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST",
            "https://not-a-neo4j-endpoint.test",
            id="invalid-graph-endpoint",
        ),
        pytest.param("NODETRUST_GRAPH_USERNAME", "   ", id="blank-graph-username"),
        pytest.param("NODETRUST_GRAPH_PASSWORD", "   ", id="blank-graph-password"),
    ],
)
def test_graph_rebuild_rejects_configuration_before_resolving_capabilities(
    tmp_path: Path,
    environment_key: str,
    invalid_value: str | None,
) -> None:
    environment, journal = _graph_environment(tmp_path)
    if invalid_value is None:
        del environment[environment_key]
    else:
        environment[environment_key] = invalid_value

    result = _run_cli(["graph", "rebuild"], environment=environment)

    assert result.returncode == 1
    assert result.stdout == ""
    assert environment_key in result.stderr
    assert "traceback" not in result.stderr.lower()
    assert "projector-password-secret" not in result.stderr
    assert _GRAPH_PASSWORD not in result.stderr
    assert _graph_journal(journal) == []


@pytest.mark.parametrize(
    ("option", "unsafe_value"),
    [
        pytest.param("--from-event", "19", id="event-offset"),
        pytest.param(
            "--database-url",
            "postgresql://caller:caller-secret@caller-db.test/nodetrust",
            id="projector-dsn",
        ),
        pytest.param(
            "--graph-uri",
            "bolt://caller-secret@caller-graph.test:7687",
            id="graph-endpoint",
        ),
        pytest.param("--graph-username", "caller-username", id="graph-username"),
        pytest.param("--graph-password", "caller-password-secret", id="graph-password"),
        pytest.param("--graph-database", "caller-database", id="graph-database"),
        pytest.param("--projection-name", "caller-projection", id="projection-name"),
    ],
)
def test_graph_rebuild_accepts_no_caller_selected_authority_or_offset(
    tmp_path: Path,
    option: str,
    unsafe_value: str,
) -> None:
    environment, journal = _graph_environment(tmp_path)

    result = _run_cli(
        ["graph", "rebuild", option, unsafe_value],
        environment=environment,
    )

    assert result.returncode == 2
    assert result.stdout == ""
    assert unsafe_value not in result.stderr
    assert "traceback" not in result.stderr.lower()
    assert _graph_journal(journal) == []


def test_http_client_is_bounded_and_refuses_non_loopback_control_planes() -> None:
    run_id = "90ba4276-df1d-483a-803b-3918f51939d4"
    routes = {
        ("GET", f"/runs/{run_id}"): _Route(
            {"run_id": run_id, "state": "completed"},
            delay_seconds=0.60,
        )
    }
    with _serve_loopback(routes) as (api_base_url, _observed):
        environment = _http_environment(api_base_url)
        environment["NODETRUST_HTTP_READ_TIMEOUT_SECONDS"] = "0.05"
        started = time.monotonic()
        timed_out = _run_cli(
            ["run", "status", run_id],
            environment=environment,
            timeout_seconds=2.0,
        )
        elapsed = time.monotonic() - started

    timeout_output = f"{timed_out.stdout}\n{timed_out.stderr}".lower()
    assert timed_out.returncode != 0
    assert elapsed < 1.0
    assert "timeout" in timeout_output or "timed out" in timeout_output
    assert "traceback" not in timeout_output
    assert "runtime capabilities are not configured" not in timeout_output

    refused = _run_cli(
        ["run", "status", run_id],
        environment=_http_environment("https://example.invalid"),
    )
    refusal_output = f"{refused.stdout}\n{refused.stderr}".lower()
    assert refused.returncode != 0
    assert "loopback" in refusal_output
    assert "traceback" not in refusal_output


def test_ops_002_db_migrate_and_mcp_verify_compose_public_runtime_adapters() -> None:
    test_database_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if test_database_url is None:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for the migration acceptance path")
    assert CAPABILITIES_PATH.is_file()
    environment = {
        "NODETRUST_DATABASE_URL": test_database_url,
        "NODETRUST_CAPABILITIES_PATH": str(CAPABILITIES_PATH),
    }

    migrated = _json_success(
        _run_cli(["db", "migrate"], environment=environment, timeout_seconds=20.0)
    )
    verified = _json_success(_run_cli(["mcp", "verify"], environment=environment))

    assert migrated.get("status") in {"applied", "current"}
    assert migrated.get("current") is True
    assert isinstance(migrated.get("applied_versions"), list)
    assert isinstance(migrated.get("existing_versions"), list)
    if migrated["status"] == "applied":
        assert migrated["applied_versions"]
    else:
        assert migrated["applied_versions"] == []
    assert verified.get("status") == "verified"
    assert isinstance(verified.get("manifest_digest"), str)
    assert cast(str, verified["manifest_digest"]).startswith("sha256:")
    assert isinstance(verified.get("server_count"), int)
    assert isinstance(verified.get("tool_count"), int)
    password = urlsplit(test_database_url).password
    if password:
        combined_output = json.dumps([migrated, verified])
        assert password not in combined_output


def test_eval_score_invokes_only_opaque_scorer_and_emits_aggregate_fields(
    tmp_path: Path,
) -> None:
    scorer = tmp_path / "sealed-score"
    invocation = tmp_path / "invocation.json"
    artifact = tmp_path / "run-artifact.json"
    artifact.write_text(json.dumps({"run_id": "m1-run", "private_canary": "artifact-secret"}))
    scorer.write_text(
        "#!/usr/bin/env python3\n"
        "import json\n"
        "import os\n"
        "from pathlib import Path\n"
        "import sys\n"
        "Path(os.environ['NODETRUST_TEST_SCORER_INVOCATION']).write_text(\n"
        "    json.dumps(sys.argv[1:])\n"
        ")\n"
        "print(json.dumps({\n"
        "    'aggregate_metrics': [\n"
        "        {'name': 'evidence_presence', 'value': 1.0, "
        "'tier': 'T0', 'quadrant': '②'}\n"
        "    ],\n"
        "    'failure_categories': [{'category': 'citation', 'count': 1}],\n"
        "    'per_item_expected_labels': ['sealed-label-canary'],\n"
        "    'gold_items': [{'id': 'must-not-escape'}],\n"
        "}))\n"
    )
    scorer.chmod(0o700)
    expected_output = {
        "aggregate_metrics": [
            {
                "name": "evidence_presence",
                "value": 1.0,
                "tier": "T0",
                "quadrant": "②",
            }
        ],
        "failure_categories": [{"category": "citation", "count": 1}],
    }

    result = _run_cli(
        ["eval", "score", str(artifact)],
        environment={
            "NODETRUST_EVAL_SCORE_EXECUTABLE": str(scorer),
            "NODETRUST_TEST_SCORER_INVOCATION": str(invocation),
        },
    )

    assert _json_success(result) == expected_output
    assert json.loads(invocation.read_text()) == [str(artifact)]
    exposed = f"{result.stdout}\n{result.stderr}"
    assert "sealed-label-canary" not in exposed
    assert "must-not-escape" not in exposed
    assert "artifact-secret" not in exposed


_RECOVERY_RUN_ID = "1abcdef0-1234-4abc-8def-1234567890ab"
_RECOVERY_CONFIG_HASH = "a" * 64
_RECOVERY_FAULTS = (
    "after_claimset_publication",
    "after_database_outbox_commit",
    "during_archive_creation",
    "during_second_medium_copy",
    "after_manifest_publication",
    "before_graph_projection_completion",
)
_RECOVERY_PROHIBITED_OPTIONS = (
    ("--dsn", "postgresql://argv-user:dsn-secret@db/authority"),
    ("--database-url", "postgresql://argv-user:dsn-secret@db/authority"),
    ("--key", "argv-raw-key-secret"),
    ("--key-reference", "argv-key-reference-secret"),
    ("--artifact-root", "/argv/authority/artifacts"),
    ("--recovery-root", "/argv/authority/recovery"),
    ("--physical-store-id", "caller-attested-device"),
    ("--medium-id", "caller-attested-device"),
    ("--encrypted", "true"),
    ("--restore-database-url", "postgresql://argv-restore:secret@db/restored"),
    ("--restore-artifact-root", "/argv/destination/artifacts"),
    ("--graph-uri", "neo4j://argv-user:secret@graph:7687"),
    ("--graph-password", "argv-graph-password-secret"),
    ("--graph-database", "argv-destination-database"),
    ("--graph-projection", "argv-destination-projection"),
)


@pytest.mark.parametrize(
    ("arguments", "operation"),
    [
        pytest.param(
            [
                "recovery",
                "checkpoint",
                "--config-hash",
                _RECOVERY_CONFIG_HASH,
                "--run-id",
                _RECOVERY_RUN_ID,
            ],
            "checkpoint",
            id="checkpoint-options-in-either-order",
        ),
        pytest.param(
            ["recovery", "resume", "--run-id", _RECOVERY_RUN_ID],
            "resume",
            id="resume",
        ),
        pytest.param(
            ["recovery", "restore"],
            "restore",
            id="restore-without-caller-selected-checkpoint",
        ),
        pytest.param(
            [
                "recovery",
                "drill",
                "--fault",
                "during_second_medium_copy",
                "--config-hash",
                _RECOVERY_CONFIG_HASH,
                "--run-id",
                _RECOVERY_RUN_ID,
            ],
            "drill",
            id="drill-options-in-any-order",
        ),
    ],
)
def test_installed_recovery_selects_each_exact_form_before_resolving_capabilities(
    arguments: list[str],
    operation: str,
) -> None:
    result = _run_cli(arguments, environment={})

    payload = _assert_recovery_error(
        result,
        expected_exit_code=1,
        operation=operation,
    )
    error = cast(dict[str, object], payload["error"])
    assert error["code"] != "RECOVERY_USAGE_INVALID"
    assert "NODETRUST_RECOVERY_DATABASE_URL" in json.dumps(payload)


@pytest.mark.parametrize("fault", _RECOVERY_FAULTS)
def test_installed_recovery_accepts_each_and_only_each_closed_fault_identifier(
    fault: str,
) -> None:
    result = _run_cli(
        [
            "recovery",
            "drill",
            "--run-id",
            _RECOVERY_RUN_ID,
            "--config-hash",
            _RECOVERY_CONFIG_HASH,
            "--fault",
            fault,
        ],
        environment={},
    )

    payload = _assert_recovery_error(
        result,
        expected_exit_code=1,
        operation="drill",
    )
    error = cast(dict[str, object], payload["error"])
    assert error["code"] != "RECOVERY_USAGE_INVALID"


@pytest.mark.parametrize(
    "fault",
    [
        "after-claimset-publication",
        "AFTER_CLAIMSET_PUBLICATION",
        "after_claimset",
        "before_graph_projection_completion_extra",
    ],
)
def test_installed_recovery_rejects_fault_aliases_case_variants_and_extensions(
    fault: str,
) -> None:
    result = _run_cli(
        [
            "recovery",
            "drill",
            "--run-id",
            _RECOVERY_RUN_ID,
            "--config-hash",
            _RECOVERY_CONFIG_HASH,
            "--fault",
            fault,
        ],
        environment={
            "NODETRUST_RECOVERY_DATABASE_URL": "postgresql://canary-user:canary-secret@db/nt"
        },
    )

    payload = _assert_recovery_error(
        result,
        expected_exit_code=2,
        operation="drill",
        expected_code="RECOVERY_USAGE_INVALID",
    )
    assert "canary-secret" not in json.dumps(payload)


@pytest.mark.parametrize(
    ("arguments", "operation"),
    [
        pytest.param(["recovery"], None, id="operation-required"),
        pytest.param(["recovery", "recover"], None, id="closed-operation"),
        pytest.param(
            ["recovery", "checkpoint", "--run-id", _RECOVERY_RUN_ID],
            "checkpoint",
            id="checkpoint-requires-config-hash",
        ),
        pytest.param(
            [
                "recovery",
                "checkpoint",
                f"--run-id={_RECOVERY_RUN_ID}",
                "--config-hash",
                _RECOVERY_CONFIG_HASH,
            ],
            "checkpoint",
            id="equals-syntax-forbidden",
        ),
        pytest.param(
            [
                "recovery",
                "checkpoint",
                "--run-i",
                _RECOVERY_RUN_ID,
                "--config-hash",
                _RECOVERY_CONFIG_HASH,
            ],
            "checkpoint",
            id="abbreviation-forbidden",
        ),
        pytest.param(
            [
                "recovery",
                "checkpoint",
                _RECOVERY_RUN_ID,
                "--config-hash",
                _RECOVERY_CONFIG_HASH,
            ],
            "checkpoint",
            id="positional-run-id-forbidden",
        ),
        pytest.param(
            [
                "recovery",
                "checkpoint",
                "--run-id",
                _RECOVERY_RUN_ID,
                "--config-hash",
                _RECOVERY_CONFIG_HASH,
                "trailing",
            ],
            "checkpoint",
            id="trailing-argument-forbidden",
        ),
        pytest.param(
            [
                "recovery",
                "checkpoint",
                "--run-id",
                _RECOVERY_RUN_ID,
                "--run-id",
                _RECOVERY_RUN_ID,
                "--config-hash",
                _RECOVERY_CONFIG_HASH,
            ],
            "checkpoint",
            id="duplicate-required-option-forbidden",
        ),
        pytest.param(
            [
                "recovery",
                "checkpoint",
                "--run-id",
                _RECOVERY_RUN_ID.upper(),
                "--config-hash",
                _RECOVERY_CONFIG_HASH,
            ],
            "checkpoint",
            id="uuid-must-be-canonical-lowercase",
        ),
        pytest.param(
            [
                "recovery",
                "checkpoint",
                "--run-id",
                _RECOVERY_RUN_ID,
                "--config-hash",
                _RECOVERY_CONFIG_HASH.upper(),
            ],
            "checkpoint",
            id="hash-must-be-lowercase",
        ),
        pytest.param(
            ["recovery", "restore", "--run-id", _RECOVERY_RUN_ID],
            "restore",
            id="restore-has-no-checkpoint-selector",
        ),
        pytest.param(
            ["recovery", "resume", "--run-id", _RECOVERY_RUN_ID, "extra"],
            "resume",
            id="resume-has-no-trailing-values",
        ),
    ],
)
def test_installed_recovery_rejects_every_noncanonical_grammar_form(
    arguments: list[str],
    operation: str | None,
) -> None:
    result = _run_cli(
        arguments,
        environment={
            "NODETRUST_RECOVERY_DATABASE_URL": "postgresql://canary-user:canary-secret@db/nt"
        },
    )

    payload = _assert_recovery_error(
        result,
        expected_exit_code=2,
        operation=operation,
        expected_code="RECOVERY_USAGE_INVALID",
    )
    assert "canary-secret" not in json.dumps(payload)


@pytest.mark.parametrize(
    ("option", "unsafe_value"),
    _RECOVERY_PROHIBITED_OPTIONS,
    ids=[option.removeprefix("--") for option, _value in _RECOVERY_PROHIBITED_OPTIONS],
)
def test_installed_recovery_has_no_authority_or_attestation_option(
    option: str,
    unsafe_value: str,
) -> None:
    result = _run_cli(
        [
            "recovery",
            "checkpoint",
            "--run-id",
            _RECOVERY_RUN_ID,
            "--config-hash",
            _RECOVERY_CONFIG_HASH,
            option,
            unsafe_value,
        ],
        environment={},
    )

    payload = _assert_recovery_error(
        result,
        expected_exit_code=2,
        operation="checkpoint",
        expected_code="RECOVERY_USAGE_INVALID",
    )
    assert unsafe_value not in json.dumps(payload)
