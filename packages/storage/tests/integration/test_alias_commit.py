"""Aliases have one SECURITY DEFINER write door."""

from __future__ import annotations

import os
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from uuid import uuid4

import psycopg
from nodetrust_storage import commit_aliases, commit_claimset


def _database_url() -> str:
    value = os.environ.get("NODETRUST_TEST_DATABASE_URL", "").strip()
    assert value, "NODETRUST_TEST_DATABASE_URL is required for the PostgreSQL alias write contract"
    return value


def test_aliases_can_only_arrive_through_the_security_definer_commit_function() -> None:
    with psycopg.connect(_database_url()) as connection:
        function = connection.execute(
            "SELECT to_regprocedure('public.commit_aliases(jsonb)')"
        ).fetchone()
        assert function is not None and function[0] is not None
        owner = connection.execute(
            """
            SELECT pg_get_userbyid(proowner), prosecdef
            FROM pg_proc WHERE oid = 'public.commit_aliases(jsonb)'::regprocedure
            """
        ).fetchone()
        assert owner == ("nodetrust_commit_function_owner", True)
        with psycopg.connect(_database_url()) as api_connection:
            api_connection.execute("SET LOCAL ROLE nodetrust_api")
            try:
                api_connection.execute(
                    "INSERT INTO public.entity_aliases(alias_id, entity_id, text, script, alias_type, evidence_id) "
                    "VALUES (gen_random_uuid(), gen_random_uuid(), 'forbidden', 'Latn', 'legal_name', gen_random_uuid())"
                )
            except psycopg.errors.InsufficientPrivilege:
                api_connection.rollback()
            else:
                raise AssertionError("the API role must not directly insert aliases")
        with psycopg.connect(_database_url()) as owner_connection:
            try:
                owner_connection.execute("SELECT public.commit_aliases('[{}]'::jsonb)")
            except psycopg.errors.CheckViolation:
                owner_connection.rollback()
            else:
                raise AssertionError("an alias without a resolvable evidence id must be refused")


def test_alias_commit_is_idempotent_after_the_existing_claimset_write_door_retains_evidence() -> None:
    fixture_path = Path(__file__).with_name("test_m1_commit_and_recovery.py")
    fixture_name = f"nodetrust_t003_alias_fixture_{uuid4().hex}"
    specification = spec_from_file_location(fixture_name, fixture_path)
    assert specification is not None and specification.loader is not None
    module = module_from_spec(specification)
    sys.modules[fixture_name] = module
    specification.loader.exec_module(module)
    factory = getattr(module, "_accepted_batch")
    fixture = factory(f"alias-{uuid4().hex}")
    subject_id = fixture.batch["fact_projections"][0]["subject_id"]
    alias = {
        "alias_id": str(uuid4()),
        "entity_id": subject_id,
        "text": "Evidence-backed Example Holdings",
        "script": "Latn",
        "language": "en",
        "translit_key": None,
        "translit_ruleset_version": None,
        "alias_type": "legal_name",
        "valid_from": None,
        "valid_to": None,
        "evidence_id": fixture.evidence_id,
    }
    with psycopg.connect(_database_url()) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        commit_claimset(connection, fixture.batch)
        commit_aliases(connection, [alias])
        commit_aliases(connection, [alias])
        connection.execute("RESET ROLE")
        count = connection.execute(
            "SELECT count(*) FROM public.entity_aliases WHERE entity_id = %s AND text = %s",
            (subject_id, alias["text"]),
        ).fetchone()
        connection.commit()
    assert count == (1,)
