"""CTR-001 / FR-109: an entity kind is a closed enum, so a client can style by it."""

from __future__ import annotations

import os

import psycopg

CTR_001 = (
    "Company", "Person", "Address", "BankAccount", "PhoneNumber",
    "RegistrationId", "RiskTopic", "Jurisdiction", "CompanyGroup",
)


def _database_url() -> str:
    value = os.environ.get("NODETRUST_TEST_DATABASE_URL", "").strip()
    assert value, "NODETRUST_TEST_DATABASE_URL is required for the entity-type contract"
    return value


def test_every_stored_entity_type_is_a_ctr_001_value() -> None:
    """`003` stored 'organization', which CTR-001 does not permit, so nothing could style by kind."""

    with psycopg.connect(_database_url()) as connection:
        stored = {
            str(row[0])
            for row in connection.execute("SELECT DISTINCT type FROM public.entities")
        }
        assert stored <= set(CTR_001), f"non-CTR-001 entity types in storage: {sorted(stored - set(CTR_001))}"


def test_entity_type_enum_is_enforced_by_the_database() -> None:
    with psycopg.connect(_database_url()) as connection:
        for rejected in ("organization", "company", "COMPANY", "Organisation"):
            try:
                connection.execute(
                    """
                    INSERT INTO public.entities (internal_id, type, identity_state, created_from)
                    VALUES (gen_random_uuid(), %s, 'resolved', now())
                    """,
                    (rejected,),
                )
            except psycopg.errors.CheckViolation:
                connection.rollback()
            else:
                connection.rollback()
                raise AssertionError(f"{rejected!r} must be rejected: CTR-001 is a closed enum")


def test_every_ctr_001_kind_is_accepted() -> None:
    with psycopg.connect(_database_url()) as connection:
        for kind in CTR_001:
            connection.execute(
                """
                INSERT INTO public.entities (internal_id, type, identity_state, created_from)
                VALUES (gen_random_uuid(), %s, 'resolved', now())
                """,
                (kind,),
            )
        connection.rollback()


def test_the_gleif_commit_function_writes_a_ctr_001_kind() -> None:
    """The write door itself must not be able to reintroduce a non-contract kind."""

    with psycopg.connect(_database_url()) as connection:
        source = connection.execute(
            "SELECT prosrc FROM pg_proc WHERE proname = 'commit_gleif_seed'"
        ).fetchone()
        assert source is not None, "commit_gleif_seed must exist"
        body = str(source[0])
        assert "'organization'" not in body, "the commit door still writes a non-CTR-001 kind"
        assert "'Company'" in body
