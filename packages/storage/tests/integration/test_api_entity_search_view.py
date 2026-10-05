"""API search reads aliases only through its projected read model."""

from __future__ import annotations

import os

import psycopg


def test_api_entity_search_is_readable_by_api_and_not_a_write_surface() -> None:
    database_url = os.environ.get("NODETRUST_TEST_DATABASE_URL", "").strip()
    assert database_url, "NODETRUST_TEST_DATABASE_URL is required for the API search view contract"
    with psycopg.connect(database_url) as connection:
        columns = {
            row[0]
            for row in connection.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'api_entity_search'
                """
            )
        }
        assert {
            "entity_id", "alias_text", "alias_type", "script", "valid_from", "valid_to",
            "evidence_id", "entity_type", "identity_state",
        } <= columns
        assert connection.execute(
            "SELECT has_table_privilege('nodetrust_api', 'public.api_entity_search', 'SELECT')"
        ).fetchone() == (True,)
        assert connection.execute(
            "SELECT has_table_privilege('nodetrust_api', 'public.entity_aliases', 'INSERT, UPDATE, DELETE')"
        ).fetchone() == (False,)
        connection.execute("SET LOCAL ROLE nodetrust_api")
        connection.execute("SELECT * FROM public.api_entity_search LIMIT 1")
