"""CTR-002 / INV-105 physical alias storage contract."""

from __future__ import annotations

import os

import psycopg


def _database_url() -> str:
    value = os.environ.get("NODETRUST_TEST_DATABASE_URL", "").strip()
    assert value, "NODETRUST_TEST_DATABASE_URL is required for the PostgreSQL alias contract"
    return value


def test_entity_aliases_is_evidence_backed_and_not_directly_writable() -> None:
    with psycopg.connect(_database_url()) as connection:
        columns = {
            row[0]: row
            for row in connection.execute(
                """
                SELECT column_name, is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'entity_aliases'
                """
            )
        }
        assert {"alias_id", "entity_id", "text", "script", "language", "translit_key",
                "translit_ruleset_version", "alias_type", "valid_from", "valid_to", "evidence_id"} <= set(columns)
        assert columns["evidence_id"][1] == "NO"
        constraints = connection.execute(
            """
            SELECT pg_get_constraintdef(oid)
            FROM pg_constraint
            WHERE conrelid = 'public.entity_aliases'::regclass
            """
        ).fetchall()
        definitions = "\n".join(str(row[0]) for row in constraints)
        assert "evidence_spans" in definitions and "legal_name" in definitions
        assert "entity_id, text, alias_type, valid_from" in definitions
        indexes = connection.execute(
            "SELECT indexdef FROM pg_indexes WHERE schemaname='public' AND tablename='entity_aliases'"
        ).fetchall()
        assert any("gin" in str(row[0]).lower() and "lower" in str(row[0]).lower() for row in indexes)
        for role in ("nodetrust_api", "nodetrust_planner", "nodetrust_committer", "nodetrust_projector"):
            privilege = connection.execute(
                "SELECT has_table_privilege(%s, 'public.entity_aliases', 'INSERT, UPDATE, DELETE')",
                (role,),
            ).fetchone()
            assert privilege == (False,), f"{role} must not receive direct alias writes"
