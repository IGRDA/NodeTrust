"""Real PostgreSQL transactions against disposable databases, using the production write doors."""

from __future__ import annotations

import importlib.util
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

# Reuse the retained, independently authored canonical batch fixture.
_spec = importlib.util.spec_from_file_location(
    "m1_change_fixture", Path(__file__).with_name("test_m1_commit_and_recovery.py")
)
assert _spec and _spec.loader

_m1 = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _m1
_spec.loader.exec_module(_m1)
storage_surface = _m1.storage_surface
database_factory = _m1.database_factory


@pytest.fixture
def database(database_factory: Any) -> str:
    return str(database_factory.create())


def batch() -> dict[str, Any]:
    return dict(_m1._accepted_batch(str(uuid4())).batch)


def call(database: str, name: str, *args: Any) -> dict[str, Any]:
    statements = {
        "prepare": "SELECT public.prepare_knowledge_change(%s::jsonb)",
        "decide": "SELECT public.decide_knowledge_change(%s::uuid, %s, %s)",
        "commit": "SELECT public.commit_claimset(%s::jsonb)",
    }
    with psycopg.connect(database) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        row = connection.execute(
            statements[name], tuple(Jsonb(a) if isinstance(a, dict) else a for a in args)
        ).fetchone()
        assert row
        return dict(row[0])


def counts(database: str) -> dict[str, int]:
    return dict(_m1._table_counts(database))


def test_prepare_cancel_never_publishes_and_repeat_is_idempotent(database: str) -> None:
    payload = batch()
    before = counts(database)
    prepared = call(database, "prepare", payload)
    assert prepared["status"] == "prepared"
    assert prepared["accepted_facts"] == []
    assert prepared["changes"] == payload["fact_projections"]
    assert counts(database) == before
    assert call(database, "prepare", payload) == prepared
    args = (prepared["run_id"], prepared["batch_hash"])
    assert call(database, "decide", *args, "cancel")["status"] == "cancelled"
    assert call(database, "decide", *args, "cancel")["status"] == "cancelled"
    with pytest.raises(psycopg.errors.CheckViolation):
        call(database, "decide", *args, "confirm")
    assert counts(database) == before


def test_confirm_is_atomic_durable_idempotent_and_undo_keeps_history(database: str) -> None:
    prepared = call(database, "prepare", batch())
    args = (prepared["run_id"], prepared["batch_hash"])
    committed = call(database, "decide", *args, "confirm")
    assert committed["status"] == "committed"
    assert committed["graph_status"] == "pending"
    after = counts(database)
    assert call(database, "decide", *args, "confirm") == committed
    assert counts(database) == after
    with psycopg.connect(database) as connection:
        positions = [
            row[0]
            for row in connection.execute("SELECT event_id FROM outbox_events ORDER BY event_id")
        ]
        assert positions == list(range(1, len(positions) + 1))
    undone = call(database, "decide", *args, "undo")
    assert undone["status"] == "undone"
    with psycopg.connect(database) as connection:
        assert connection.execute(
            "SELECT count(*) FROM fact_versions WHERE status = 'accepted'"
        ).fetchone() == (0,)
        assert connection.execute("SELECT count(*) FROM fact_versions").fetchone() == (1,)
        assert connection.execute("SELECT count(*) FROM evidence_spans").fetchone() == (1,)
        assert connection.execute(
            "SELECT array_agg(action ORDER BY event_id) FROM knowledge_change_events"
        ).fetchone() == (["prepared", "confirm", "undo"],)
        assert connection.execute(
            "SELECT count(*) FROM outbox_events WHERE event_type = 'fact.retracted'"
        ).fetchone() == (1,)
    assert call(database, "decide", *args, "undo") == undone


def test_invalid_batch_rolls_back_all_effects(database: str) -> None:
    payload = batch()
    # This constraint fails after sources, evidence, claims and decisions have been inserted.
    payload["fact_projections"][0]["qualifiers"]["percentage"] = 101
    before = counts(database)
    with pytest.raises(psycopg.errors.CheckViolation):
        call(database, "prepare", payload)
    assert counts(database) == before
    with psycopg.connect(database) as connection:
        assert connection.execute("SELECT count(*) FROM knowledge_changes").fetchone() == (0,)


def related_batch(original: dict[str, Any]) -> dict[str, Any]:
    another = batch()
    another["fact_projections"][0]["subject_id"] = original["fact_projections"][0]["subject_id"]
    another["signed_claimset"]["payload"]["claims"][0]["subject_ref"] = {
        "kind": "resolved",
        "entity_id": original["fact_projections"][0]["subject_id"],
    }
    return another


def test_concurrent_related_change_blocks_confirmation_and_undo(database: str) -> None:
    payload = batch()
    prepared = call(database, "prepare", payload)
    args = (prepared["run_id"], prepared["batch_hash"])
    call(database, "commit", related_batch(payload))
    before = counts(database)
    with pytest.raises(psycopg.errors.SerializationFailure, match="Related knowledge changed"):
        call(database, "decide", *args, "confirm")
    assert counts(database) == before
    second = related_batch(payload)
    ready = call(database, "prepare", second)
    call(database, "decide", ready["run_id"], ready["batch_hash"], "confirm")
    call(database, "commit", related_batch(payload))
    before = counts(database)
    with pytest.raises(psycopg.errors.SerializationFailure, match="Later changes"):
        call(database, "decide", ready["run_id"], ready["batch_hash"], "undo")
    assert counts(database) == before


def test_parallel_double_confirmation_commits_once(database: str) -> None:
    ready = call(database, "prepare", batch())
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: call(database, "decide", ready["run_id"], ready["batch_hash"], "confirm"),
                range(2),
            )
        )
    assert all(result["status"] == "committed" for result in results)
    assert counts(database)["fact_versions"] == 1


def test_wrong_hash_injection_and_expired_confirmation_do_not_write(database: str) -> None:
    ready = call(database, "prepare", batch())
    for digest in ["0" * 64, "'; DROP TABLE fact_versions; --"]:
        with pytest.raises(psycopg.errors.CheckViolation):
            call(database, "decide", ready["run_id"], digest, "confirm")
    # Advance only the operational expiry, never modify facts directly, even in tests.
    with psycopg.connect(database) as connection:
        connection.execute("UPDATE knowledge_changes SET expires_at = now() - interval '1 second'")
    with pytest.raises(psycopg.errors.CheckViolation, match="expired"):
        call(database, "decide", ready["run_id"], ready["batch_hash"], "confirm")
    assert counts(database)["fact_versions"] == 0


def test_api_and_planner_cannot_prepare_or_decide_or_write_facts(database: str) -> None:
    with psycopg.connect(database) as connection:
        for role in ("nodetrust_api", "nodetrust_planner"):
            for signature in (
                "public.prepare_knowledge_change(jsonb)",
                "public.decide_knowledge_change(uuid,text,text)",
            ):
                assert connection.execute(
                    "SELECT has_function_privilege(%s, %s, 'EXECUTE')", (role, signature)
                ).fetchone() == (False,)
        for role in ("nodetrust_api", "nodetrust_planner", "nodetrust_committer"):
            assert connection.execute(
                "SELECT has_table_privilege(%s, 'public.fact_versions', 'INSERT, UPDATE, DELETE')",
                (role,),
            ).fetchone() == (False,)


def test_undo_restores_the_prior_belief_without_changing_world_dates(database: str) -> None:
    original = batch()
    call(database, "commit", original)
    replacement = related_batch(original)
    old_fact = original["fact_projections"][0]
    new_fact = replacement["fact_projections"][0]
    new_fact.update(
        fact_id=old_fact["fact_id"],
        version_no=2,
        change_op="supersede",
        recorded_from="2026-09-09T08:00:00Z",
    )
    replacement["decision_events"][0]["accepted_fact_refs"] = [new_fact["fact_id"]]
    ready = call(database, "prepare", replacement)
    call(database, "decide", ready["run_id"], ready["batch_hash"], "confirm")
    call(database, "decide", ready["run_id"], ready["batch_hash"], "undo")
    with psycopg.connect(database) as connection:
        rows = connection.execute(
            "SELECT version_no, status, object_id::text, valid_from::text, valid_to FROM fact_versions ORDER BY version_no"
        ).fetchall()
        assert [(r[0], r[1]) for r in rows] == [
            (1, "superseded"),
            (2, "superseded"),
            (3, "accepted"),
        ]
        assert rows[2][2:] == (old_fact["object_id"], old_fact["valid_from"], old_fact["valid_to"])
        assert connection.execute(
            "SELECT count(*) FROM fact_evidence WHERE version_no = 3"
        ).fetchone() == (1,)


def test_confirm_and_undo_roll_back_after_injected_late_failure(database: str) -> None:
    ready = call(database, "prepare", batch())
    args = (ready["run_id"], ready["batch_hash"])
    with psycopg.connect(database) as connection:
        connection.execute("""
            CREATE FUNCTION public.fail_fact_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF NEW.aggregate_type = 'fact' THEN
                RAISE EXCEPTION 'injected late failure'; END IF; RETURN NEW; END $$;
            CREATE TRIGGER injected_failure BEFORE INSERT ON public.outbox_events
                FOR EACH ROW EXECUTE FUNCTION public.fail_fact_outbox();
        """)
    before = counts(database)
    with pytest.raises(psycopg.errors.RaiseException, match="injected late failure"):
        call(database, "decide", *args, "confirm")
    assert counts(database) == before
    assert call(database, "decide", *args, "status")["status"] == "prepared"
    with psycopg.connect(database) as connection:
        connection.execute("ALTER TABLE outbox_events DISABLE TRIGGER injected_failure")
    call(database, "decide", *args, "confirm")
    before = counts(database)
    with psycopg.connect(database) as connection:
        connection.execute("ALTER TABLE outbox_events ENABLE TRIGGER injected_failure")
    with pytest.raises(psycopg.errors.RaiseException, match="injected late failure"):
        call(database, "decide", *args, "undo")
    assert counts(database) == before
    assert call(database, "decide", *args, "status")["status"] == "committed"
    with psycopg.connect(database) as connection:
        assert connection.execute(
            "SELECT count(*) FROM fact_versions WHERE status = 'accepted'"
        ).fetchone() == (1,)


def test_graph_sync_status_uses_the_transactional_outbox(database: str) -> None:
    ready = call(database, "prepare", batch())
    args = (ready["run_id"], ready["batch_hash"])
    assert call(database, "decide", *args, "confirm")["graph_status"] == "pending"
    with psycopg.connect(database) as connection:
        connection.execute("SET ROLE nodetrust_projector")
        for (event_id,) in connection.execute(
            "SELECT event_id FROM outbox_events ORDER BY event_id"
        ).fetchall():
            connection.execute("SELECT mark_projected(%s)", (event_id,))
    assert call(database, "decide", *args, "status")["graph_status"] == "synced"
    assert call(database, "decide", *args, "undo")["graph_status"] == "pending"


def test_unresolved_claim_prepares_only_an_abstention(database: str) -> None:
    payload = batch()
    payload["fact_projections"] = []
    claim = payload["signed_claimset"]["payload"]["claims"][0]
    claim["subject_ref"] = {"kind": "mention", "mention_text": "Unresolved person"}
    decision = payload["decision_events"][0]
    decision.pop("accepted_fact_refs", None)
    decision.update(
        disposition="abstain",
        reason_codes=["entity_resolution_required"],
        reason_detail="entity resolution required",
    )
    before = counts(database)
    prepared = call(database, "prepare", payload)
    assert prepared["changes"] == []
    assert prepared["decisions"][0]["disposition"] == "abstain"
    assert counts(database) == before
    receipt = call(database, "decide", prepared["run_id"], prepared["batch_hash"], "confirm")
    assert receipt["accepted_facts"] == []
    with psycopg.connect(database) as connection:
        assert connection.execute("SELECT count(*) FROM fact_versions").fetchone() == (0,)
        assert connection.execute("SELECT count(*) FROM decision_events").fetchone() == (1,)


def candidate_batch() -> dict[str, Any]:
    from nodetrust_resolution import bind_source_mentions

    payload = batch()
    claim = payload["signed_claimset"]["payload"]["claims"][0]
    claim.update(
        extractor_version="workbench-1",
        predicate="OFFICER_OF",
        subject_ref={"kind": "mention", "mention_text": "Jane Doe", "entity_id": None},
        object_ref={"kind": "mention", "mention_text": "Example Corporation", "entity_id": None},
    )
    quote = "Jane Doe is chief executive officer of Example Corporation."
    for evidence in [
        *payload["judged_evidence"],
        *payload["signed_claimset"]["payload"]["evidence"],
    ]:
        evidence.update(quoted_text=quote, start_offset=0, end_offset=len(quote))
    binding = bind_source_mentions(claim, payload["judged_evidence"])
    assert binding
    bound, entities = binding
    payload["entity_projections"] = entities
    fact = payload["fact_projections"][0]
    fact.update(
        subject_id=bound["subject_ref"]["entity_id"],
        object_id=bound["object_ref"]["entity_id"],
        predicate="OFFICER_OF",
        extractor_version="workbench-1",
    )
    return payload


def test_candidates_and_names_publish_only_on_confirmation(database: str) -> None:
    payload = candidate_batch()
    before = counts(database)
    prepared = call(database, "prepare", payload)
    assert prepared["changes"][0]["subject_label"] == "Jane Doe"
    assert prepared["changes"][0]["object_label"] == "Example Corporation"
    assert prepared["changes"][0]["identity_state"] == "candidate"
    assert counts(database) == before
    call(database, "decide", prepared["run_id"], prepared["batch_hash"], "confirm")
    with psycopg.connect(database) as connection:
        assert connection.execute(
            "SELECT type, identity_state FROM entities ORDER BY type"
        ).fetchall() == [("Company", "candidate"), ("Person", "candidate")]
        assert connection.execute("SELECT text FROM entity_aliases ORDER BY text").fetchall() == [
            ("Example Corporation",),
            ("Jane Doe",),
        ]
        assert connection.execute("SELECT count(*) FROM source_mention_bindings").fetchone() == (2,)
        assert connection.execute(
            "SELECT has_table_privilege('nodetrust_committer', 'entities', 'INSERT')"
        ).fetchone() == (False,)


def test_candidate_rejects_invented_name_or_wrong_type(database: str) -> None:
    for field, value in [("name", "Uncited name"), ("type", "Company")]:
        payload = candidate_batch()
        payload["entity_projections"][0][field] = value
        with pytest.raises(psycopg.errors.CheckViolation, match="candidate"):
            call(database, "prepare", payload)


def test_refetched_bytes_keep_both_immutable_captures_through_prepare_and_confirm(
    database: str,
) -> None:
    first, later = batch(), batch()
    original = first["document_versions"][0]
    refreshed = later["document_versions"][0]
    # Two independent retained captures of the same source item and exact bytes.
    refreshed["document_id"] = original["document_id"]
    refreshed["source_id"] = original["source_id"]
    refreshed["fetched_at"] = "2026-09-09T12:00:00Z"
    later["source_records"] = first["source_records"]
    later["signed_claimset"]["payload"]["evidence"][0]["source_id"] = original["source_id"]
    later["signed_claimset"]["payload"]["evidence"][0]["fetched_at"] = refreshed["fetched_at"]
    assert refreshed["content_digest"] == original["content_digest"]
    call(database, "commit", first)
    before = counts(database)
    preview = call(database, "prepare", later)
    assert preview["status"] == "prepared"
    assert counts(database) == before
    call(database, "decide", preview["run_id"], preview["batch_hash"], "confirm")
    with psycopg.connect(database) as connection:
        records = connection.execute(
            "SELECT record FROM document_versions WHERE document_id = %s ORDER BY fetched_at",
            (original["document_id"],),
        ).fetchall()
    assert [row[0] for row in records] == [original, refreshed]
    assert counts(database)["fact_versions"] == 2
