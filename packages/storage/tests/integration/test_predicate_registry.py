"""CTR-003 / ADR-0064: relationship labels are registered data, not client string transformations."""

from __future__ import annotations

import os
from typing import Any

import psycopg

BANNED = ("CONNECTED_WITH", "LINKED_TO", "ASSOCIATED_WITH", "PARTNERED_WITH", "RELATED_TO")
DOM_002 = (
    "Parents",
    "Ownership, Control & Organizational Structure",
    "Leadership & Management",
    "Facilitation & Support",
    "Business Associates",
    "Financial Relationships",
    "Contact Information",
    "Activities",
    "Transactions",
)


def _database_url() -> str:
    value = os.environ.get("NODETRUST_TEST_DATABASE_URL", "").strip()
    assert value, "NODETRUST_TEST_DATABASE_URL is required for the predicate registry contract"
    return value


def _insert(connection: psycopg.Connection[Any], **overrides: object) -> None:
    row: dict[str, object] = {
        "predicate_id": "TEST_PREDICATE",
        "category": "Parents",
        "display_label": "Test predicate of",
        "direction_verb": "is a test predicate of",
        "subject_types": ["Company"],
        "object_types": ["Company"],
        "is_symmetric": False,
        "required_qualifiers": [],
        "authority_ranking": ["registry"],
        "creation_bar": "single_authoritative",
        "retirement_bar": "positive_evidence_only",
        "propagates_exposure": "not_at_all",
        "taxonomy_version": "2026.09.1",
    }
    row.update(overrides)
    connection.execute(
        """
        INSERT INTO public.predicate_registry (
            predicate_id, category, display_label, direction_verb, subject_types, object_types,
            is_symmetric, required_qualifiers, authority_ranking, creation_bar, retirement_bar,
            propagates_exposure, taxonomy_version
        ) VALUES (
            %(predicate_id)s, %(category)s, %(display_label)s, %(direction_verb)s,
            %(subject_types)s, %(object_types)s, %(is_symmetric)s, %(required_qualifiers)s,
            %(authority_ranking)s, %(creation_bar)s, %(retirement_bar)s,
            %(propagates_exposure)s, %(taxonomy_version)s
        )
        """,
        row,
    )


def test_predicate_registry_exists_and_is_seeded_with_the_corpus_predicates() -> None:
    with psycopg.connect(_database_url()) as connection:
        columns = {
            str(row[0])
            for row in connection.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'predicate_registry'
                """
            )
        }
        assert {
            "predicate_id", "category", "display_label", "direction_verb", "subject_types",
            "object_types", "is_symmetric", "authority_ranking", "creation_bar", "retirement_bar",
            "taxonomy_version",
        } <= columns

        registered = {
            str(row[0]): (str(row[1]), str(row[2]))
            for row in connection.execute(
                "SELECT predicate_id, category, display_label FROM public.predicate_registry"
            )
        }
        # The predicates corpus-plan.md actually commits, not an aspirational list.
        for predicate in (
            "DIRECT_PARENT_OF", "ULTIMATE_PARENT_OF", "DIRECTOR_OF", "OFFICER_OF",
            "REGISTERED_AT", "HEADQUARTERED_AT", "HAS_ADDRESS", "REGISTERED_AS",
            "SUCCEEDED_BY", "DESIGNATED_BY",
        ):
            assert predicate in registered, f"{predicate} must be registered before it can be used"
            category, label = registered[predicate]
            assert category in DOM_002
            assert label.strip(), f"{predicate} must carry a nonblank display label"


def test_predicate_registry_rejects_an_unregistered_category() -> None:
    with psycopg.connect(_database_url()) as connection:
        try:
            _insert(connection, category="Miscellaneous")
        except psycopg.errors.CheckViolation:
            connection.rollback()
        else:
            connection.rollback()
            raise AssertionError("a category outside DOM-002 must be rejected")


def test_predicate_registry_rejects_the_banned_vague_predicates() -> None:
    """INV-011 enforced in the database, not merely described in a document."""

    with psycopg.connect(_database_url()) as connection:
        for banned in BANNED:
            try:
                _insert(connection, predicate_id=banned, category="Business Associates")
            except psycopg.errors.CheckViolation:
                connection.rollback()
            else:
                connection.rollback()
                raise AssertionError(f"{banned} must be rejected by the database")


def test_predicate_registry_rejects_a_blank_display_label() -> None:
    with psycopg.connect(_database_url()) as connection:
        for blank in ("", "   "):
            try:
                _insert(connection, display_label=blank)
            except psycopg.errors.CheckViolation:
                connection.rollback()
            else:
                connection.rollback()
                raise AssertionError("a blank display label must be rejected")


def test_every_accepted_fact_predicate_is_registered() -> None:
    """ADR-0064. An unregistered predicate reaching a user is the failure this prevents."""

    with psycopg.connect(_database_url()) as connection:
        unregistered = connection.execute(
            """
            SELECT DISTINCT fact.predicate
            FROM public.fact_versions AS fact
            LEFT JOIN public.predicate_registry AS registry
                   ON registry.predicate_id = fact.predicate
            WHERE registry.predicate_id IS NULL
            """
        ).fetchall()
        assert unregistered == [], f"unregistered predicates in use: {unregistered}"


def test_api_role_may_read_the_registry_and_may_not_write_it() -> None:
    with psycopg.connect(_database_url()) as connection:
        readable = connection.execute(
            "SELECT has_table_privilege('nodetrust_api', 'public.predicate_registry', 'SELECT')"
        ).fetchone()
        assert readable == (True,), "the API must be able to serve the label registry"
        for role in ("nodetrust_api", "nodetrust_planner", "nodetrust_committer", "nodetrust_projector"):
            writable = connection.execute(
                "SELECT has_table_privilege(%s, 'public.predicate_registry', 'INSERT, UPDATE, DELETE')",
                (role,),
            ).fetchone()
            assert writable == (False,), f"{role} must not write the predicate registry"
