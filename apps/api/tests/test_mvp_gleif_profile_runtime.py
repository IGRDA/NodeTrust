"""BEH-040 regression: a GLEIF relationship remains readable through PROFILE."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from nodetrust_contracts import QueryProfile
from nodetrust_storage import apply_migrations
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_RUN_CONFIG_PATH = _REPOSITORY_ROOT / "experiments" / "configs" / "m1-synthetic.json"
_GLEIF_SUBJECT_ID = UUID("04300000-0000-4000-8000-000000000001")
_GLEIF_PARENT_ID = UUID("04300000-0000-4000-8000-000000000002")
_GLEIF_SOURCE_ID = UUID("04300000-0000-4000-8000-000000000003")
_GLEIF_DOCUMENT_ID = UUID("04300000-0000-4000-8000-000000000004")
_GLEIF_DOCUMENT_VERSION_ID = UUID("04300000-0000-4000-8000-000000000005")
_GLEIF_ALIAS_ID = UUID("04300000-0000-4000-8000-000000000006")
_GLEIF_ALIAS_EVIDENCE_ID = UUID("04300000-0000-4000-8000-000000000007")
_GLEIF_FACT_ID = UUID("04300000-0000-4000-8000-000000000008")
_GLEIF_RELATIONSHIP_EVIDENCE_ID = UUID("04300000-0000-4000-8000-000000000009")
_AS_OF = "2026-09-10T12:00:00Z"
_FETCHED_AT = "2026-09-10T11:00:00Z"
_RETAINED_ALIAS = "Example GLEIF Company Ltd"
_RETAINED_RELATIONSHIP = "Example GLEIF Company Ltd has a direct parent."


@pytest.mark.integration
def test_gleif_seeded_relationship_is_profile_readable_without_workflow_records() -> None:
    """A deterministic register fact needs no claim, decision, run, or change operation.

    GLEIF is an accepted structured source under the MVP's deterministic extraction path.
    Its evidence-backed relationship must therefore be readable by PROFILE rather than
    becoming an HTTP 500 merely because it did not pass through the adjudication workflow.
    """

    with _isolated_database() as (bootstrap_url, runtime_url):
        with psycopg.connect(bootstrap_url) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            receipt = connection.execute(
                "SELECT public.commit_gleif_seed(%s::jsonb)",
                (Jsonb([_gleif_seed_record()]),),
            ).fetchone()
            assert receipt is not None
            connection.commit()

        with tempfile.TemporaryDirectory(prefix="nodetrust-beh040-") as mailbox_root:
            port = _free_tcp_port()
            with _api_process(runtime_url, port, Path(mailbox_root)) as process:
                _wait_until_ready(process, port)
                status, payload = _get_json(
                    port,
                    f"/profiles/{_GLEIF_SUBJECT_ID}?as_of={_AS_OF}",
                )

    assert status == 200, payload
    profile = QueryProfile.model_validate(payload)
    assert profile.entity_ref == _GLEIF_SUBJECT_ID
    assert profile.accepted_facts is not None
    assert len(profile.accepted_facts) == 1
    accepted = profile.accepted_facts[0]
    assert accepted.fact.fact_id == _GLEIF_FACT_ID
    assert accepted.fact.predicate == "DIRECT_PARENT_OF"
    assert accepted.fact.evidence_ids == [_GLEIF_RELATIONSHIP_EVIDENCE_ID]
    assert accepted.fact.qualifiers is not None
    assert accepted.fact.qualifiers.percentage is None
    assert accepted.fact.qualifiers.percentage_unknown_reason


def _gleif_seed_record() -> dict[str, object]:
    content = f"{_RETAINED_ALIAS}\n{_RETAINED_RELATIONSHIP}"
    return {
        "source_id": str(_GLEIF_SOURCE_ID),
        "document_id": str(_GLEIF_DOCUMENT_ID),
        "document_version_id": str(_GLEIF_DOCUMENT_VERSION_ID),
        "entity_id": str(_GLEIF_SUBJECT_ID),
        "lei": "549300EXAMPLE000001",
        "content_digest": hashlib.sha256(content.encode()).hexdigest(),
        "fetched_at": _FETCHED_AT,
        "aliases": [
            {
                "alias_id": str(_GLEIF_ALIAS_ID),
                "evidence_id": str(_GLEIF_ALIAS_EVIDENCE_ID),
                "text": _RETAINED_ALIAS,
                "script": "Latn",
                "language": "en",
                "alias_type": "legal_name",
                "quoted_text": _RETAINED_ALIAS,
                "span": {"start": 0, "end": len(_RETAINED_ALIAS)},
            }
        ],
        "relationships": [
            {
                "fact_id": str(_GLEIF_FACT_ID),
                "evidence_id": str(_GLEIF_RELATIONSHIP_EVIDENCE_ID),
                "object_id": str(_GLEIF_PARENT_ID),
                "predicate": "DIRECT_PARENT_OF",
                "quoted_text": _RETAINED_RELATIONSHIP,
                "percentage_unknown_reason": (
                    "GLEIF relationship records do not publish an ownership percentage."
                ),
                "span": {
                    "start": len(_RETAINED_ALIAS) + 1,
                    "end": len(_RETAINED_ALIAS) + 1 + len(_RETAINED_RELATIONSHIP),
                },
            }
        ],
    }


@contextmanager
def _isolated_database() -> Iterator[tuple[str, str]]:
    base_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if base_url is None:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for PostgreSQL runtime tests")

    admin_url = make_conninfo(base_url, dbname="postgres")
    database_name = f"nodetrust_beh040_{uuid4().hex[:16]}"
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
            original_role_state = (bool(role_state[0]), role_state[1])
            admin.execute(
                sql.SQL("ALTER ROLE nodetrust_api LOGIN PASSWORD {}").format(sql.Literal(password))
            )
        yield isolated_url, make_conninfo(isolated_url, user="nodetrust_api", password=password)
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database_name)))
            if original_role_state is not None:
                original_can_login, original_password = original_role_state
                password_clause = (
                    sql.SQL("NULL") if original_password is None else sql.Literal(original_password)
                )
                admin.execute(sql.SQL("ALTER ROLE nodetrust_api PASSWORD {}").format(password_clause))
                admin.execute(
                    sql.SQL("ALTER ROLE nodetrust_api {}").format(
                        sql.SQL("LOGIN" if original_can_login else "NOLOGIN")
                    )
                )


@contextmanager
def _api_process(
    database_url: str, port: int, mailbox_root: Path
) -> Iterator[subprocess.Popen[str]]:
    executable = shutil.which("nodetrust-api")
    assert executable is not None, "the installed environment must expose nodetrust-api"
    environment = os.environ.copy()
    environment.update(
        {
            "NODETRUST_API_PORT": str(port),
            "NODETRUST_DATABASE_URL": database_url,
            "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
            "NODETRUST_MAILBOX_ROOT": str(mailbox_root),
            "PYTHONUNBUFFERED": "1",
        }
    )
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
        if process.poll() is not None:
            output = process.stdout.read() if process.stdout is not None else ""
            pytest.fail(f"nodetrust-api exited before readiness: {output}", pytrace=False)
        try:
            status, payload = _get_json(port, "/readyz")
        except OSError:
            time.sleep(0.05)
            continue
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
            payload = raw_payload
        return response.status, payload
    finally:
        connection.close()


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])
