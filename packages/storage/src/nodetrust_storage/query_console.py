"""Read-only analyst SQL, constrained by both syntax and database permissions."""

from __future__ import annotations

import json
import time
from typing import Any

import psycopg
import sqlglot
from sqlglot import exp

# No application functions, anonymous calls, extensions, or catalog inspection in user SQL.
SAFE_FUNCTIONS = frozenset(
    {
        "COUNT",
        "SUM",
        "AVG",
        "MIN",
        "MAX",
        "COALESCE",
        "LOWER",
        "UPPER",
        "LENGTH",
        "ROUND",
        "ABS",
        "CAST",
        "DATE_TRUNC",
        "EXTRACT",
        "GREATEST",
        "LEAST",
    }
)
SAFE_TABLES = frozenset(
    {
        "entities",
        "api_entity_search",
        "api_fact_versions",
        "api_citation_paths",
        "api_eligible_sources",
        "api_entity_run_coverage",
        "api_run_status",
        "api_entity_source_coverage",
        "api_absence_observations",
        "api_entity_neighborhood",
        "api_graph_evidence",
        "entity_aliases",
        "aliases",
        "fact_versions",
        "evidence_spans",
        "sources",
        "document_versions",
        "research_runs",
        "claims",
        "decision_events",
        "outbox",
        "predicates",
        "entity_identifiers",
        "entity_properties",
    }
)


def read_query(query: str, limit: int) -> str:
    statements = sqlglot.parse(query, read="postgres")
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise ValueError("Only one read-only SELECT query is allowed")
    tree = statements[0]
    forbidden = (
        exp.Insert,
        exp.Update,
        exp.Delete,
        exp.Create,
        exp.Drop,
        exp.Command,
        exp.Into,
        exp.Lock,
        exp.Copy,
        exp.Merge,
        exp.Set,
        exp.Transaction,
    )
    ctes = {cte.alias for cte in tree.find_all(exp.CTE)}
    for node in tree.walk():
        if isinstance(node, forbidden):
            raise ValueError("Query contains a forbidden operation")
        if isinstance(node, exp.Func) and node.sql_name() not in SAFE_FUNCTIONS:
            raise ValueError("Function is not permitted in the query console: " + node.sql_name())
        if isinstance(node, exp.Table):
            if node.catalog or node.db not in {"", "public"} or node.name not in SAFE_TABLES | ctes:
                raise ValueError("Table is outside the analyst query surface: " + node.name)
    return f"SELECT * FROM ({tree.sql(dialect='postgres')}) AS analyst_result LIMIT {limit + 1}"


class QueryConsole:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def execute(self, query: str, limit: int = 100) -> dict[str, Any]:
        if not 1 <= limit <= 1000:
            raise ValueError("Result limit must be between 1 and 1000")
        statement = read_query(query, limit)
        start = time.monotonic()
        with psycopg.connect(self.database_url, connect_timeout=5) as connection:
            role = connection.execute(
                "SELECT rolsuper, rolbypassrls, rolcreaterole FROM pg_roles WHERE rolname=current_user"
            ).fetchone()
            if role is None or any(role):
                raise ValueError("Query console requires a restricted read-only database role")
            writable = connection.execute("""
                SELECT count(*) FROM pg_tables WHERE schemaname='public' AND
                (has_table_privilege(current_user, quote_ident(schemaname)||'.'||quote_ident(tablename), 'INSERT')
                OR has_table_privilege(current_user, quote_ident(schemaname)||'.'||quote_ident(tablename), 'UPDATE')
                OR has_table_privilege(current_user, quote_ident(schemaname)||'.'||quote_ident(tablename), 'DELETE'))
            """).fetchone()
            if writable is None or writable[0]:
                raise ValueError("Query console role has table write permissions")
            connection.commit()
            connection.execute("BEGIN READ ONLY")
            connection.execute("SET LOCAL statement_timeout = '5s'")
            connection.execute("SET LOCAL lock_timeout = '1s'")
            cursor = connection.execute(statement)
            columns = [column.name for column in cursor.description or ()]
            records = cursor.fetchmany(limit + 1)
            rows = [dict(zip(columns, row, strict=True)) for row in records[:limit]]
            # Normalize dates, decimals and UUIDs without leaking connection objects.
            clean = json.loads(json.dumps(rows, default=str))
            return {
                "columns": columns,
                "rows": clean,
                "truncated": len(records) > limit,
                "elapsed_ms": round((time.monotonic() - start) * 1000, 2),
                "store": "PostgreSQL",
            }

    def schema(self) -> dict[str, list[str]]:
        with psycopg.connect(self.database_url, connect_timeout=5) as connection:
            rows = connection.execute("""SELECT table_name,column_name FROM information_schema.columns
                WHERE table_schema='public' ORDER BY table_name,ordinal_position""").fetchall()
        result: dict[str, list[str]] = {}
        for table, column in rows:
            if table in SAFE_TABLES:
                result.setdefault(table, []).append(column)
        return result
