"""Policy revisions and announced deals exercised on disposable databases through public functions."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

_spec = importlib.util.spec_from_file_location(
    "intelligence_m1_fixture", Path(__file__).with_name("test_m1_commit_and_recovery.py")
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


def test_country_policy_is_versioned_and_api_cannot_write_facts(database: str) -> None:
    with psycopg.connect(database) as connection:
        connection.execute("SET ROLE nodetrust_api")
        rows = connection.execute(
            "SELECT ratings FROM public.api_country_risk_policy WHERE revision=1"
        ).fetchone()
        assert rows and {r["country_code"]: r["level"] for r in rows[0]} == {
            "CN": "yellow",
            "RU": "red",
            "CU": "red",
        }
        ratings = [{"country_code": "CN", "level": "red", "reason": "Reviewed policy"}]
        assert connection.execute(
            "SELECT public.update_country_risk_policy(1,%s)", (Jsonb(ratings),)
        ).fetchone() == (2,)
        assert connection.execute(
            "SELECT count(*) FROM public.api_country_risk_policy"
        ).fetchone() == (2,)
        assert connection.execute(
            "SELECT has_table_privilege(current_user, 'public.fact_versions', 'INSERT')"
        ).fetchone() == (False,)
    with psycopg.connect(database) as connection:
        connection.execute("SET ROLE nodetrust_api")
        with pytest.raises(psycopg.errors.SerializationFailure):
            connection.execute("SELECT public.update_country_risk_policy(1,'[]')")


def test_duplicate_country_policy_is_rejected(database: str) -> None:
    rating = {"country_code": "CN", "level": "red", "reason": "Policy"}
    with psycopg.connect(database) as connection:
        connection.execute("SET ROLE nodetrust_api")
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute(
                "SELECT public.update_country_risk_policy(1,%s)", (Jsonb([rating, rating]),)
            )


def test_announced_deal_is_retained_without_creating_ownership(database: str) -> None:
    batch = dict(_m1._accepted_batch(str(uuid4())).batch)
    fact = batch["fact_projections"][0]
    fact["predicate"] = "ACQUIRED"
    fact["qualifiers"] = {
        "transaction_status": "announced",
        "transaction_reference": "filing-2026-1",
        "amount": 1250000,
        "currency": "EUR",
    }
    with psycopg.connect(database) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        connection.execute("SELECT public.commit_claimset(%s)", (Jsonb(batch),))
    with psycopg.connect(database) as connection:
        row = connection.execute(
            "SELECT predicate, qualifiers FROM public.fact_versions WHERE fact_id=%s",
            (fact["fact_id"],),
        ).fetchone()
        assert row and row[0] == "ACQUIRED" and row[1]["transaction_status"] == "announced"
        assert row[1]["amount"] == 1250000
        assert connection.execute(
            "SELECT count(*) FROM public.fact_versions WHERE predicate='OWNS'"
        ).fetchone() == (0,)


@pytest.mark.parametrize(
    "predicate,qualifiers",
    [
        ("OWNS", {"transaction_status": "announced"}),
        ("ACQUIRED", {"transaction_status": "announced"}),
        (
            "FINED_BY",
            {"authority": "Regulator", "case_reference": "case-1", "enforcement_status": "alleged"},
        ),
    ],
)
def test_invalid_relationships_cannot_bypass_commit_boundary(
    database: str, predicate: str, qualifiers: dict[str, str]
) -> None:
    batch = dict(_m1._accepted_batch(str(uuid4())).batch)
    batch["fact_projections"][0].update(predicate=predicate, qualifiers=qualifiers)
    with psycopg.connect(database) as connection:
        connection.execute("SET ROLE nodetrust_committer")
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute("SELECT public.commit_claimset(%s)", (Jsonb(batch),))
