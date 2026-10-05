"""Bounded analyst reads against the derived graph."""

from __future__ import annotations

import re
import time
from typing import Any


class GraphQueryConsole:
    def __init__(self, uri: str, username: str, password: str) -> None:
        self.uri, self.username, self.password = uri, username, password

    def execute(self, query: str, limit: int = 100) -> dict[str, Any]:
        from neo4j import READ_ACCESS, GraphDatabase, Query
        from neo4j.graph import Node, Path, Relationship

        def serialize(value: Any) -> Any:
            if isinstance(value, Node):
                return {
                    "kind": "node",
                    "id": value.element_id,
                    "labels": list(value.labels),
                    "properties": {k: serialize(v) for k, v in value.items()},
                }
            if isinstance(value, Relationship):
                if value.start_node is None or value.end_node is None:
                    raise ValueError("Graph relationship has no endpoints")
                return {
                    "kind": "relationship",
                    "id": value.element_id,
                    "type": value.type,
                    "source": value.start_node.element_id,
                    "target": value.end_node.element_id,
                    "properties": {k: serialize(v) for k, v in value.items()},
                }
            if isinstance(value, Path):
                return {
                    "nodes": [serialize(v) for v in value.nodes],
                    "relationships": [serialize(v) for v in value.relationships],
                }
            if isinstance(value, (list, tuple)):
                return [serialize(v) for v in value]
            if isinstance(value, dict):
                return {k: serialize(v) for k, v in value.items()}
            return (
                value if value is None or isinstance(value, (str, int, float, bool)) else str(value)
            )

        # Disallow procedures, remote imports and mutations even when a server role is misconfigured.
        tokens = re.sub(r"'(?:\\.|[^'])*'|\"(?:\\.|[^\"])*\"", "''", query)
        if (
            ";" in tokens
            or "`" in tokens
            or "/*" in tokens
            or "//" in tokens
            or re.search(
                r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|CALL|LOAD|FOREACH|USE|SHOW|GRANT|DENY|REVOKE|INSERT)\b",
                tokens,
                re.I,
            )
        ):
            raise ValueError("Only read-only MATCH/RETURN queries without procedures are supported")
        if not re.match(r"^\s*(MATCH|OPTIONAL\s+MATCH|WITH|RETURN)\b", tokens, re.I):
            raise ValueError("Expected a read-only graph query")
        if not 1 <= limit <= 1000:
            raise ValueError("Result limit must be between 1 and 1000")
        started = time.monotonic()
        with GraphDatabase.driver(self.uri, auth=(self.username, self.password)) as driver:
            with driver.session(default_access_mode=READ_ACCESS) as session:
                user = session.run("SHOW CURRENT USER").single()
                roles = list(user["roles"]) if user and "roles" in user.keys() else []
                if not roles or set(roles) - {"reader", "PUBLIC"}:
                    raise ValueError("Graph console requires a Neo4j reader role")
                result = session.run(Query(query, timeout=5))
                columns = list(result.keys())
                records = result.fetch(limit + 1)
                rows = [
                    {
                        key: serialize(value)
                        for key, value in zip(columns, record.values(), strict=True)
                    }
                    for record in records[:limit]
                ]
                result.consume()
        return {
            "columns": columns,
            "rows": rows,
            "truncated": len(records) > limit,
            "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
            "store": "Neo4j (derived)",
        }
