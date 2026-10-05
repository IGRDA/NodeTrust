"""Acceptance, undo and replay must project the same current knowledge."""

from __future__ import annotations

import os
from typing import cast
from uuid import uuid4

import pytest
from neo4j import GraphDatabase
from nodetrust_graph_projection.neo4j import Neo4jDriver, Neo4jProjectionSink
from nodetrust_graph_projection.projector import OutboxEvent


def test_undo_and_restore_survive_replay_in_neo4j() -> None:
    uri = os.environ.get("NODETRUST_TEST_NEO4J_URI")
    if not uri:
        pytest.skip("requires a disposable Neo4j instance without authentication")
    projection = "knowledge-undo-" + uuid4().hex
    with GraphDatabase.driver(uri) as driver:
        sink = Neo4jProjectionSink(
            driver=cast(Neo4jDriver, driver), database="neo4j", projection_name=projection
        )
        accepted = OutboxEvent(
            event_id=1,
            event_type="fact.accepted",
            payload={
                "fact_id": "fact",
                "version_no": 1,
                "subject_id": "subject",
                "object_id": "object",
                "predicate": "OWNS",
                "evidence_ids": ["evidence"],
                "qualifiers": {},
            },
        )
        retracted = OutboxEvent(
            event_id=2, event_type="fact.retracted", payload={"fact_id": "fact", "version_no": 1}
        )
        restored = OutboxEvent(
            event_id=3,
            event_type="fact.accepted",
            payload={**dict(accepted.payload), "version_no": 2},
        )

        def versions() -> list[int]:
            rows, _, _ = driver.execute_query(
                "MATCH ()-[r:NodeTrustRelationship {projection_name: $projection}]->() RETURN r.version_no AS version ORDER BY version",
                parameters_={"projection": projection},
                database_="neo4j",
            )
            return [row["version"] for row in rows]

        try:
            sink.apply(accepted)
            assert versions() == [1]
            sink.apply(retracted)
            assert versions() == []
            sink.apply(accepted)  # Replaying an old acceptance cannot resurrect an undone fact.
            assert versions() == []
            sink.apply(restored)
            assert versions() == [2]
            sink.apply(retracted)
            assert versions() == [2]
            digest = sink.semantic_digest()
            sink.reset()
            for event in (accepted, retracted, restored):
                sink.apply(event)
            assert versions() == [2]
            assert sink.semantic_digest() == digest
        finally:
            sink.reset()
