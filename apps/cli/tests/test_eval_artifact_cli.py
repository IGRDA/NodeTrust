"""T430 operator contract for assembling a closed public MIL-1 artifact.

The command is deliberately tested through the installed ``nodetrust`` entry point.  It
may read exactly one completed, generated CTR-035 snapshot from the loopback API, but it
must never give the CLI a database, evaluator, gold-label, or general blob capability.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import shutil
import subprocess
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
RUN_ID = "10000000-0000-4000-8000-000000000430"
CONFIG_HASH = "a" * 64
SEMANTIC_DIGEST = "b" * 64
EVIDENCE_ID = "evidence:10000000-0000-4000-8000-000000000430"
EVIDENCE_ARTIFACT_ID = "30000000-0000-4000-8000-000000000430"
EVIDENCE_RELATIVE_PATH = "evidence/30000000-0000-4000-8000-000000000430.json"
DATASET = {"dataset_id": "mil-1-public", "dataset_version": "2026-09-09"}
SECRET_SENTINEL = "sk-live-T430-must-never-cross-boundary"


@dataclass(frozen=True)
class _ObservedRequest:
    method: str
    path: str
    query: Mapping[str, list[str]]
    body: object | None


class _BundleServer(ThreadingHTTPServer):
    daemon_threads = True

    response: Mapping[str, object]
    observed: queue.Queue[_ObservedRequest]


class _BundleHandler(BaseHTTPRequestHandler):
    server: _BundleServer

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        parsed = urlsplit(self.path)
        body_length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(body_length) if body_length else b""
        self.server.observed.put(
            _ObservedRequest(
                method=self.command,
                path=parsed.path,
                query=parse_qs(parsed.query),
                body=json.loads(raw_body) if raw_body else None,
            )
        )
        expected = f"/runs/{RUN_ID}/evaluation-artifact-input"
        if parsed.path != expected:
            self.send_error(404)
            return
        encoded = json.dumps(self.server.response, separators=(",", ":")).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        try:
            self.wfile.write(encoded)
        except BrokenPipeError:
            pass

    def log_message(self, _format: str, *args: object) -> None:
        del args


@contextmanager
def _serve_bundle(
    bundle: Mapping[str, object],
) -> Iterator[tuple[str, queue.Queue[_ObservedRequest]]]:
    server = _BundleServer(("127.0.0.1", 0), _BundleHandler)
    server.response = bundle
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


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _evidence_bytes() -> bytes:
    source_text = "Example Parent owns 75 percent of Example Subsidiary."
    return _canonical_bytes(
        {
            "schema_version": "1.0.0",
            "evidence_id": EVIDENCE_ID,
            "document_version_id": "40000000-0000-4000-8000-000000000430",
            "source_id": "50000000-0000-4000-8000-000000000430",
            "published_at": "2026-09-09T00:00:00Z",
            "effective_at": "2026-09-09T00:00:00Z",
            "fetched_at": "2026-09-09T01:00:00Z",
            "recorded_at": "2026-09-09T01:01:00Z",
            "document": {
                "content": source_text,
                "content_sha256": sha256(source_text.encode("utf-8")).hexdigest(),
            },
            "span": {
                "start": 0,
                "end": len(source_text),
                "text": source_text,
                "verdict": "entailed",
            },
        }
    )


def _bundle() -> dict[str, Any]:
    evidence = _evidence_bytes()
    evidence_digest = sha256(evidence).hexdigest()
    envelope: dict[str, Any] = {
        "schema_version": "1.0.0",
        "run_id": RUN_ID,
        "attempt_number": 1,
        "predecessor_run_id": None,
        "config_hash": CONFIG_HASH,
        "code_commit": "c" * 40,
        "execution": {"mode": "synthetic"},
        "state": {
            "state": "completed",
            "checkpoint_verification": {
                "checkpoint_id": "60000000-0000-4000-8000-000000000430",
                "recovery_manifest_artifact_id": "70000000-0000-4000-8000-000000000430",
                "verified_at": "2026-09-09T01:10:00Z",
                "failure_domain": "physically_distinct_encrypted_local_medium",
                "transaction_high_water_durable": True,
                "artifact_digests_verified": True,
                "postgres_archive_verified": True,
                "closed_manifest_verified": True,
                "encryption_verified": True,
                "distinct_medium_verified": True,
                "second_medium_read_back_verified": True,
                "manifest_published_last": True,
                "directory_synced": True,
            },
        },
        "semantic_projection": {
            "projection_version": "1.0.0",
            "artifact_id": "80000000-0000-4000-8000-000000000430",
            "canonicalization": "RFC8785",
            "digest_algorithm": "sha256",
            "semantic_digest": SEMANTIC_DIGEST,
        },
        "source_snapshot": {
            "snapshot_id": "mil-1-source-snapshot-2026-09-09",
            "digest_algorithm": "sha256",
            "digest": "d" * 64,
        },
        "recording_sets": {
            "source": {
                "recording_set_id": "mil-1-source-recordings-2026-09-09",
                "digest_algorithm": "sha256",
                "digest": "e" * 64,
                "recording_count": 1,
            },
            "model": {
                "recording_set_id": "mil-1-model-recordings-2026-09-09",
                "digest_algorithm": "sha256",
                "digest": "f" * 64,
                "recording_count": 1,
            },
        },
        "coverage": {
            "status": "complete",
            "scope_total": 1,
            "checked": 1,
            "failed": 0,
            "unresolved": 0,
            "open_questions": [],
        },
        "budget": {
            "limits": {
                "max_tokens_in": 1000,
                "max_tokens_out": 1000,
                "max_cost_usd": 10,
                "max_tool_calls": 10,
                "max_wall_seconds": 60,
                "max_fetches_per_source": 2,
            },
            "usage": {
                "tokens_in": 100,
                "tokens_out": 50,
                "cost_usd": 0,
                "tool_calls": 2,
                "wall_seconds": 5,
                "peak_fetches_per_source": 1,
            },
            "status": "within_budget",
            "exhausted_dimensions": [],
        },
        "artifacts": [
            {
                "artifact_type": "semantic_artifact",
                "artifact_id": "80000000-0000-4000-8000-000000000430",
                "digest_algorithm": "sha256",
                "digest": SEMANTIC_DIGEST,
                "size_bytes": 512,
            },
            {
                "artifact_type": "recovery_manifest",
                "artifact_id": "70000000-0000-4000-8000-000000000430",
                "digest_algorithm": "sha256",
                "digest": "1" * 64,
                "size_bytes": 512,
            },
            {
                "artifact_type": "evidence",
                "artifact_id": EVIDENCE_ARTIFACT_ID,
                "digest_algorithm": "sha256",
                "digest": evidence_digest,
                "size_bytes": len(evidence),
            },
        ],
        "telemetry": {
            "trace_id": "2" * 32,
            "provider_request_ids": ["provider-request-T430"],
            "measured_cost_usd": 0,
            "measured_latency_ms": 5000,
        },
        "started_at": "2026-09-09T01:00:00Z",
        "finished_at": "2026-09-09T01:09:00Z",
        "recorded_from": "2026-09-09T01:00:00Z",
        "recorded_to": "2026-09-09T01:09:00Z",
    }
    observed_status = {
        "schema_version": "1.0.0",
        "run_id": RUN_ID,
        "state": "completed",
        "config_hash": CONFIG_HASH,
        "semantic_digest": SEMANTIC_DIGEST,
        "run_envelope_digest": sha256(_canonical_bytes(envelope)).hexdigest(),
        "dataset": deepcopy(DATASET),
        "evaluation_scope": [{"tier": "T0", "quadrant": "②"}],
    }
    reference = {
        "evidence_id": EVIDENCE_ID,
        "artifact_id": EVIDENCE_ARTIFACT_ID,
        "relative_path": EVIDENCE_RELATIVE_PATH,
        "digest_algorithm": "sha256",
        "digest": evidence_digest,
        "size_bytes": len(evidence),
    }
    return {
        "schema_version": "1.0.0",
        "run_envelope": envelope,
        "observed_status": observed_status,
        "public_run_records": [
            {
                "schema_version": "1.0.0",
                "record_type": "profile",
                "run_id": RUN_ID,
                "config_hash": CONFIG_HASH,
                "semantic_digest": SEMANTIC_DIGEST,
                "dataset": deepcopy(DATASET),
                "evaluation_scope": [{"tier": "T0", "quadrant": "②"}],
                "facts": [
                    {
                        "fact_id": "90000000-0000-4000-8000-000000000430",
                        "predicate": "owns",
                        "subject_id": "a0000000-0000-4000-8000-000000000430",
                        "object_id": "b0000000-0000-4000-8000-000000000430",
                        "percentage": 75,
                        "evidence_refs": [reference],
                    }
                ],
            }
        ],
        "public_evaluation_records": [
            {
                "schema_version": "1.0.0",
                "run_id": RUN_ID,
                "config_hash": CONFIG_HASH,
                "dataset": deepcopy(DATASET),
                "evaluation_started_at": "2026-09-09T01:11:00Z",
                "evaluation_completed_at": "2026-09-09T01:12:00Z",
                "metrics": [
                    {
                        "metric_name": "evidence_presence_rate",
                        "metric_version": "1.0.0",
                        "tier": "T0",
                        "quadrant": "②",
                        "value": {"kind": "number", "value": 1},
                        "unit": "ratio",
                        "direction": "target",
                        "sample_count": 1,
                        "evidence_refs": [EVIDENCE_ID],
                        "artifact_refs": [],
                    }
                ],
            }
        ],
        "evidence_artifacts": [
            {
                **reference,
                "content_base64": base64.b64encode(evidence).decode("ascii"),
            }
        ],
    }


def _environment(api_base_url: str, **overrides: str) -> dict[str, str]:
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("NODETRUST_")
    }
    environment.update(
        {
            "NODETRUST_API_BASE_URL": api_base_url,
            "NODETRUST_HTTP_CONNECT_TIMEOUT_SECONDS": "0.20",
            "NODETRUST_HTTP_READ_TIMEOUT_SECONDS": "0.40",
            "NODETRUST_HTTP_MAX_RESPONSE_BYTES": "1048576",
        }
    )
    environment.update(overrides)
    return environment


def _run_cli(
    arguments: Sequence[str], *, environment: Mapping[str, str]
) -> subprocess.CompletedProcess[str]:
    executable = shutil.which("nodetrust")
    assert executable is not None, "the installed nodetrust console script is required"
    return subprocess.run(
        [executable, *arguments],
        cwd=REPOSITORY_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=8,
    )


def _failure(result: subprocess.CompletedProcess[str], fragment: str) -> None:
    assert result.returncode != 0
    assert result.stdout == ""
    assert fragment.lower() in result.stderr.lower()
    assert SECRET_SENTINEL not in result.stderr


def test_installed_eval_assemble_fetches_one_closed_snapshot_and_publishes_one_artifact(
    tmp_path: Path,
) -> None:
    output = tmp_path / "operator-selected" / "mil1-artifact.json"
    with _serve_bundle(_bundle()) as (api_base_url, observed):
        result = _run_cli(
            ["eval", "assemble", RUN_ID, str(output)],
            environment=_environment(api_base_url),
        )

    assert result.returncode == 0, result.stderr
    rendered = json.loads(result.stdout)
    assert isinstance(rendered, dict)
    assert SECRET_SENTINEL not in result.stdout
    assert output.is_file()
    artifact = output.read_bytes()
    assert SECRET_SENTINEL.encode() not in artifact
    assert json.loads(artifact)["manifest"]["run_id"] == RUN_ID
    requests = [observed.get_nowait()]
    assert observed.empty(), "assembly must make exactly one bounded API request"
    assert requests == [
        _ObservedRequest(
            method="GET",
            path=f"/runs/{RUN_ID}/evaluation-artifact-input",
            query={},
            body=None,
        )
    ]


@pytest.mark.parametrize(
    ("mutation", "expected_fragment"),
    [
        (
            lambda payload: payload["observed_status"].__setitem__("state", "running"),
            "completed",
        ),
        (
            lambda payload: payload["observed_status"].__setitem__("config_hash", "c" * 64),
            "config",
        ),
        (
            lambda payload: payload["observed_status"].__setitem__(
                "run_envelope_digest", "d" * 64
            ),
            "digest",
        ),
    ],
    ids=("incomplete", "config-identity-mismatch", "envelope-digest-mismatch"),
)
def test_eval_assemble_rejects_incomplete_or_nonidentical_public_closure(
    tmp_path: Path,
    mutation: Any,
    expected_fragment: str,
) -> None:
    payload = _bundle()
    mutation(payload)
    output = tmp_path / "must-not-publish.json"
    with _serve_bundle(payload) as (api_base_url, observed):
        result = _run_cli(
            ["eval", "assemble", RUN_ID, str(output)],
            environment=_environment(api_base_url),
        )

    _failure(result, expected_fragment)
    assert not output.exists()
    assert observed.get_nowait().path == f"/runs/{RUN_ID}/evaluation-artifact-input"
    assert observed.empty()


def test_eval_assemble_rejects_an_oversized_api_snapshot_without_publication(
    tmp_path: Path,
) -> None:
    output = tmp_path / "must-not-publish.json"
    with _serve_bundle(_bundle()) as (api_base_url, observed):
        result = _run_cli(
            ["eval", "assemble", RUN_ID, str(output)],
            environment=_environment(api_base_url, NODETRUST_HTTP_MAX_RESPONSE_BYTES="1024"),
        )

    _failure(result, "exceeds")
    assert not output.exists()
    assert observed.get_nowait().path == f"/runs/{RUN_ID}/evaluation-artifact-input"
    assert observed.empty()


@pytest.mark.parametrize("kind", ("escape", "symlink"))
def test_eval_assemble_rejects_unsafe_caller_selected_output(
    tmp_path: Path,
    kind: str,
) -> None:
    if kind == "escape":
        output = tmp_path / "selected" / ".." / "escaped-artifact.json"
        expected = "escape"
    else:
        outside = tmp_path / "outside.json"
        output = tmp_path / "selected-artifact.json"
        output.symlink_to(outside)
        expected = "symlink"
    with _serve_bundle(_bundle()) as (api_base_url, observed):
        result = _run_cli(
            ["eval", "assemble", RUN_ID, str(output)],
            environment=_environment(api_base_url),
        )

    _failure(result, expected)
    assert not (tmp_path / "escaped-artifact.json").exists()
    assert not (tmp_path / "outside.json").exists()
    assert observed.get_nowait().path == f"/runs/{RUN_ID}/evaluation-artifact-input"
    assert observed.empty()


def test_eval_score_remains_the_separate_aggregate_only_sealed_subprocess(
    tmp_path: Path,
) -> None:
    marker = tmp_path / "score-called"
    scorer = tmp_path / "opaque-sealed-scorer"
    scorer.write_text(
        "#!/bin/sh\n"
        f"touch {marker}\n"
        "printf '%s\\n' '{\"aggregate_metrics\":{},\"failure_categories\":[\"bounded\"]}'\n",
        encoding="utf-8",
    )
    scorer.chmod(0o755)
    result = _run_cli(
        ["eval", "score", str(tmp_path / "opaque-artifact.json")],
        environment=_environment(
            "http://127.0.0.1:9",
            NODETRUST_EVAL_SCORE_EXECUTABLE=str(scorer),
        ),
    )

    assert result.returncode == 0, result.stderr
    assert marker.is_file()
    assert json.loads(result.stdout) == {
        "aggregate_metrics": {},
        "failure_categories": ["bounded"],
    }

