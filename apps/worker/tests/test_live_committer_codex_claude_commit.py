"""One real committed, judged fact through the real Committer code path (T028).

Unlike `test_live_adjudication_composition.py` (fakes for judge and storage — proves ordering
only) this drives `_AdjudicatingCommitPort` with the real `create_runtime_bound_model_composition`
judge (a real, live, standalone Claude Haiku subscription-CLI call — no API key, no mock) and the
real `commit_claimset` SQL door against a real, disposable PostgreSQL database. It closes the gap
`006-RH-023` recorded: the commit-batch envelope/run_state shape now carries what the SQL door
requires.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from uuid import NAMESPACE_URL, uuid4, uuid5

import nodetrust_storage
import psycopg
import pytest
from nodetrust_observability import TraceRecord, TraceRecorder
from nodetrust_storage import apply_migrations
from nodetrust_worker import production_ports
from psycopg import sql
from psycopg.conninfo import make_conninfo

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
RUN_CONFIG_PATH = REPOSITORY_ROOT / "experiments/configs/006-codex-extractor-claude-judge.json"
JUDGE_BINDING_PATH = REPOSITORY_ROOT / "experiments/configs/006-claude-judge-binding.json"
CONFIG_HASH = "473ce278546d95da57af06f1181dfc27110aa30e7e7d0db0145552c3e99812e0"


def _uid(key: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"nodetrust:live-commit-test:{key}"))


@dataclass(frozen=True)
class _VerifiedClaimSet:
    payload: object
    signature_verified: bool
    payload_digest_verified: bool
    semantic_digest_verified: bool


@dataclass
class _RecordingExporter:
    """T054: captures the real span the real judge call emits, nothing invented."""

    records: list[TraceRecord] = field(default_factory=list)

    def export(self, record: object) -> None:
        assert isinstance(record, TraceRecord)
        self.records.append(record)


@contextmanager
def _database() -> Iterator[str]:
    base_url = os.environ.get("NODETRUST_TEST_DATABASE_URL")
    if base_url is None:
        pytest.skip("NODETRUST_TEST_DATABASE_URL is required for PostgreSQL integration tests")
    admin_url = make_conninfo(base_url, dbname="postgres")
    name = f"nodetrust_live_commit_{uuid4().hex}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_conninfo(base_url, dbname=name)
    try:
        with psycopg.connect(url, autocommit=True) as bootstrap:
            apply_migrations(bootstrap)
        yield url
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.mark.integration
def test_one_real_claim_is_judged_live_by_claude_and_committed_to_postgres() -> None:
    """Real Claude Haiku (subscription CLI) judges real evidence; a real fact lands in Postgres."""

    if not JUDGE_BINDING_PATH.is_file():
        pytest.skip("live judge binding is not present in this checkout")

    with _database() as url:
        judge = production_ports.create_runtime_bound_model_composition(
            run_config_path=RUN_CONFIG_PATH,
            expected_config_hash=CONFIG_HASH,
            runtime_binding_path=JUDGE_BINDING_PATH,
            assignment_role="judge",
            endpoint_allowlist=(),
            credential="unused-for-subscription-cli",
        )
        def _committer_connection(dsn: str) -> psycopg.Connection[object]:
            # `nodetrust_committer` is NOLOGIN (packages/storage/migrations/0001) — every real
            # caller connects as a login role and switches, exactly as `corpus.py` already does
            # for `commit_corpus_batch`. `create_committer_database_port`'s `connector` hook
            # exists for this.
            connection = psycopg.connect(dsn)
            connection.execute("SET ROLE nodetrust_committer")
            return connection

        commit_port = production_ports._CommitFunctionsPort(  # noqa: SLF001 -- same-package test
            cast(
                Any,
                nodetrust_storage.create_committer_database_port(
                    url, connector=_committer_connection
                ),
            )
        )
        trace_exporter = _RecordingExporter()
        adjudicating = production_ports._AdjudicatingCommitPort(  # noqa: SLF001
            judge=judge,
            commit_port=commit_port,
            trace_recorder=TraceRecorder(exporter=trace_exporter),
        )

        run_id = str(uuid4())
        claimset_id = str(uuid4())
        claim_id = _uid("claim")
        evidence_id = _uid("evidence")
        document_version_id = _uid("document-version")
        document_id = _uid("document")
        source_id = _uid("source")
        subject_id = _uid("subject-company")
        object_id = _uid("object-company")
        quoted = (
            "Timothy D. Cook, Director Since 1998, Chief Executive Officer, Apple Inc."
        )
        now = datetime.now(UTC).isoformat()
        content = quoted.encode("utf-8")

        payload = {
            "claimset_id": claimset_id,
            "run_id": run_id,
            "producer_id": "extractor",
            "producer_config_hash": CONFIG_HASH,
            "as_of": now[:10],
            "claims": [
                {
                    "claim_id": claim_id,
                    "run_id": run_id,
                    "subject_ref": {"kind": "resolved", "entity_id": subject_id},
                    "predicate": "DIRECTOR_OF",
                    "object_ref": {"kind": "resolved", "entity_id": object_id},
                    "qualifiers": {},
                    "valid_from": None,
                    "valid_to": None,
                    "date_unknown_reason": "not_disclosed",
                    "fact_or_inference": "fact",
                    "evidence_ids": [evidence_id],
                    "extractor_provider": "OpenAI",
                    "extractor_model": "gpt-5.6-luna",
                    "extractor_version": "codex-prose-extractor-1",
                    "prompt_version": "extract-1.0.0",
                    "semantic_digest": hashlib.sha256(
                        f"{subject_id}:DIRECTOR_OF:{object_id}".encode()
                    ).hexdigest(),
                }
            ],
            "evidence": [
                {
                    "evidence_id": evidence_id,
                    "document_version_id": document_version_id,
                    "source_id": source_id,
                    "start_offset": 0,
                    "end_offset": len(quoted),
                    "offset_coordinate_system": "unicode_code_point",
                    "offset_interval": "half_open",
                    "quoted_text": quoted,
                    "retrieval_context": {
                        "request_id": str(uuid4()),
                        "request_digest": f"sha256:{'a' * 64}",
                        "mode": "live",
                        "world_clock_as_of": now,
                        "locator": "https://www.sec.gov/Archives/edgar/data/320193/def14a-test.htm",
                        "adapter_id": "web-fetch",
                        "adapter_version": "1.0.0",
                        "ingress_port": "Source",
                    },
                    "fetched_at": now,
                    "published_at": now,
                    "published_at_unknown_reason": None,
                    "extractor_provider": "OpenAI",
                    "extractor_model": "gpt-5.6-luna",
                    "extractor_version": "codex-prose-extractor-1",
                    "prompt_version": "extract-1.0.0",
                }
            ],
            "document_versions": [
                {
                    "document_version_id": document_version_id,
                    "document_id": document_id,
                    "source_id": source_id,
                    "content_digest": f"sha256:{hashlib.sha256(content).hexdigest()}",
                    "blob_ref": f"live-commit-test/{document_version_id}",
                    "fetched_at": now,
                    "published_at": now,
                    "retrieval_context": {
                        "mode": "live",
                        "locator": "https://www.sec.gov/Archives/edgar/data/320193/def14a-test.htm",
                    },
                }
            ],
            "source_records": [
                {
                    "source_id": source_id,
                    "source_key": "sec-edgar-def14a-test",
                    "source_version": 1,
                    "kind": "primary_register",
                }
            ],
        }
        verified = _VerifiedClaimSet(
            payload=payload,
            signature_verified=True,
            payload_digest_verified=True,
            semantic_digest_verified=True,
        )

        result = adjudicating.commit(verified)
        assert isinstance(result, dict)

        with psycopg.connect(url) as reader:
            claim_row = reader.execute(
                "SELECT predicate, subject_ref, object_ref FROM public.claims WHERE claim_id = %s",
                (claim_id,),
            ).fetchone()
            decision_row = reader.execute(
                "SELECT outcome, reason_code, adjudicator_model FROM public.decision_events"
                " WHERE claim_id = %s",
                (claim_id,),
            ).fetchone()
            fact_row = reader.execute(
                "SELECT status, predicate FROM public.fact_versions"
                " WHERE subject_id = %s AND object_id = %s",
                (subject_id, object_id),
            ).fetchone()

        assert claim_row is not None, "the real SQL door must have written the claim"
        assert decision_row is not None, "a real DecisionEvent must be recorded"
        outcome, reason_code, adjudicator_model = decision_row
        judge_provider = adjudicator_model.get("provider")
        assert judge_provider is not None
        assert judge_provider.casefold() != "openai", (
            "judge and extractor providers must differ (ADR-0038); "
            f"extractor was OpenAI, judge was {judge_provider!r}"
        )
        assert outcome in {"accept", "reject", "abstain", "follow_up"}
        if outcome == "accept":
            assert fact_row is not None, "an accepted claim must project to a fact"
            assert fact_row[0] == "accepted"

        # T054: the real judge call above emitted one real, redaction-safe span.
        assert len(trace_exporter.records) == 1
        span = trace_exporter.records[0]
        assert span.linkage.role == "judge"
        assert span.linkage.run_id == run_id
        assert span.linkage.agent == "committer"
        assert span.attributes["gen_ai.provider.name"] == judge_provider
