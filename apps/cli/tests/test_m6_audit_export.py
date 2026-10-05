"""T210: operator export of one complete CTR-034 CitationChain over loopback HTTP."""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import nodetrust_contracts as contracts

_ROOT = Path(__file__).resolve().parents[3]
_CHAIN_ID = "11111111-1111-4111-8111-111111111111"


class _AuditServer(ThreadingHTTPServer):
    daemon_threads = True

    response: Mapping[str, object]
    observed: queue.Queue[str]


class _AuditHandler(BaseHTTPRequestHandler):
    server: _AuditServer

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        path = urlsplit(self.path).path
        self.server.observed.put(path)
        if path != f"/citation-chains/{_CHAIN_ID}/audit-export":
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
def _serve_chain(chain: Mapping[str, object]) -> Iterator[tuple[str, queue.Queue[str]]]:
    server = _AuditServer(("127.0.0.1", 0), _AuditHandler)
    server.response = chain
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


def _chain() -> dict[str, object]:
    citation_chain = getattr(contracts, "CitationChain", None)
    assert isinstance(citation_chain, type), "generated CTR-034 CitationChain is required"
    citation_chain_model = cast(Any, citation_chain)
    validated = citation_chain_model.model_validate(
        {
            "schema_version": "1.0.0",
            "citation_chain_id": _CHAIN_ID,
            "chain_digest": "a" * 64,
            "as_of": "2026-09-09T00:00:00Z",
            "belief_as_of": "2026-09-09T00:00:00Z",
            "assertion": {
                "assertion_id": "22222222-2222-4222-8222-222222222222",
                "text": "Example Parent owns 75 percent of Example Subsidiary.",
                "rendering": "subject predicate object",
                "fact_id": "33333333-3333-4333-8333-333333333333",
                "fact_version_no": 1,
            },
            "fact": {
                "fact_id": "33333333-3333-4333-8333-333333333333",
                "version_no": 1,
                "decision_id": "44444444-4444-4444-8444-444444444444",
                "run_id": "55555555-5555-4555-8555-555555555555",
                "valid_from": "2026-09-01",
                "valid_to": None,
                "date_unknown_reason": None,
                "recorded_from": "2026-09-09T00:00:00Z",
                "recorded_to": None,
                "evidence_ids": ["66666666-6666-4666-8666-666666666666"],
            },
            "decision": {
                "decision_id": "44444444-4444-4444-8444-444444444444",
                "fact_id": "33333333-3333-4333-8333-333333333333",
                "fact_version_no": 1,
                "claim_id": "77777777-7777-4777-8777-777777777777",
                "run_id": "55555555-5555-4555-8555-555555555555",
                "decided_at": "2026-09-09T00:00:00Z",
                "disposition": "accept",
            },
            "claim": {
                "claim_id": "77777777-7777-4777-8777-777777777777",
                "run_id": "55555555-5555-4555-8555-555555555555",
                "semantic_digest": "b" * 64,
                "evidence_ids": ["66666666-6666-4666-8666-666666666666"],
            },
            "evidence_spans": [
                {
                    "evidence_id": "66666666-6666-4666-8666-666666666666",
                    "document_version_id": "88888888-8888-4888-8888-888888888888",
                    "start_offset": 0,
                    "end_offset": 58,
                    "offset_coordinate_system": "unicode_code_point",
                    "offset_interval": "half_open",
                    "quoted_text": "Example Parent owns 75 percent of Example Subsidiary.",
                    "content_trust": "untrusted_source_text",
                    "verdict": "entailed",
                }
            ],
            "document_versions": [
                {
                    "document_version_id": "88888888-8888-4888-8888-888888888888",
                    "source_id": "99999999-9999-4999-8999-999999999999",
                    "content_digest": f"sha256:{'c' * 64}",
                    "blob_ref": f"blob:sha256:{'c' * 64}",
                    "published_at": "2026-09-09T00:00:00Z",
                    "published_at_unknown_reason": None,
                    "fetched_at": "2026-09-09T00:01:00Z",
                }
            ],
            "sources": [
                {
                    "source_id": "99999999-9999-4999-8999-999999999999",
                    "source_key": "official-registry",
                    "source_version": 1,
                    "name": "Official Registry",
                    "producer_use": "evidence",
                }
            ],
            "run": {
                "run_id": "55555555-5555-4555-8555-555555555555",
                "config_hash": "d" * 64,
                "run_envelope_digest": f"sha256:{'e' * 64}",
                "world_clock_as_of": "2026-09-09T00:00:00Z",
                "state": "completed",
            },
        },
    )
    serialized = validated.model_dump(mode="json")
    assert isinstance(serialized, dict)
    return cast(dict[str, object], serialized)


def _environment(api_base_url: str) -> dict[str, str]:
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("NODETRUST_")
    }
    environment.update(
        {
            "NODETRUST_API_BASE_URL": api_base_url,
            "NODETRUST_HTTP_CONNECT_TIMEOUT_SECONDS": "0.20",
            "NODETRUST_HTTP_READ_TIMEOUT_SECONDS": "0.40",
            "NODETRUST_HTTP_MAX_RESPONSE_BYTES": "1048576",
        },
    )
    return environment


def test_audit_export_emits_the_complete_closed_citation_chain_as_json(tmp_path: Path) -> None:
    output = tmp_path / "citation-chain.json"
    executable = shutil.which("nodetrust")
    assert executable is not None, "the installed nodetrust console script is required"

    with _serve_chain(_chain()) as (api_base_url, observed):
        completed = subprocess.run(
            [
                executable,
                "audit",
                "export",
                "--citation-chain-id",
                _CHAIN_ID,
                "--format",
                "json",
                "--output",
                str(output),
            ],
            cwd=_ROOT,
            env=_environment(api_base_url),
            check=False,
            capture_output=True,
            text=True,
            timeout=8,
        )

    assert completed.returncode == 0, completed.stderr
    assert observed.get_nowait() == f"/citation-chains/{_CHAIN_ID}/audit-export"
    assert observed.empty()
    payload: Any = json.loads(output.read_text(encoding="utf-8"))
    citation_chain = getattr(contracts, "CitationChain", None)
    assert isinstance(citation_chain, type)
    validated = cast(Any, citation_chain).model_validate(payload)
    assert str(validated.citation_chain_id) == _CHAIN_ID
    assert validated.schema_version == "1.0.0"
    assert validated.chain_digest
    assert validated.assertion.fact_id == validated.fact.fact_id
    assert validated.evidence_spans
    assert validated.document_versions
    assert validated.sources
    assert validated.run.state == "completed"
