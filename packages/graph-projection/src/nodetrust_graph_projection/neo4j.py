"""Concrete, parameterized Neo4j adapters for the derived M1 projection."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Protocol, cast

from .projector import (
    OutboxEvent,
    OutboxEventLike,
    ProjectionError,
    semantic_event_digest,
)

type QueryRecord = Mapping[str, object]
type QueryResult = tuple[Sequence[QueryRecord], object | None, Sequence[str]]


class Neo4jDriver(Protocol):
    """The capability-minimal part of the Neo4j driver used by the adapters."""

    def execute_query(
        self,
        query_: str,
        *,
        parameters_: Mapping[str, object] | None = None,
        database_: str | None = None,
    ) -> QueryResult: ...


_APPLY_EVENT = """
MERGE (event:NodeTrustProjectionEvent {
    projection_name: $projection_name,
    event_id: $event_id
})
ON CREATE SET
    event.event_type = $event_type,
    event.payload_json = $payload_json,
    event.event_digest = $event_digest,
    event.source_authority = 'postgresql',
    event.derived_from_outbox = true
WITH event, event.event_digest <> $event_digest AS conflict, event.applied IS NULL AS fresh
CALL (event, conflict, fresh) {
    MATCH ()-[old:NodeTrustRelationship {projection_name: $projection_name}]->()
    WHERE NOT conflict AND fresh AND old.fact_id = $retract_fact_id
      AND old.version_no <= $retract_version
    DELETE old
}
FOREACH (_ IN CASE WHEN NOT conflict AND fresh AND $retract_fact_id IS NOT NULL THEN [1] ELSE [] END |
    MERGE (fact:NodeTrustFact {projection_name: $projection_name, node_id: 'fact:' + $retract_fact_id})
    SET fact.active = false
)
FOREACH (_ IN CASE
    WHEN NOT conflict AND fresh AND $entity_node_id IS NOT NULL THEN [1]
    ELSE []
END |
    MERGE (entity:NodeTrustEntity {
        projection_name: $projection_name,
        node_id: $entity_node_id
    })
    SET entity.kind = $entity_kind,
        entity.label = $entity_label,
        entity.source_authority = 'postgresql',
        entity.derived_from_outbox = true
)
FOREACH (_ IN CASE
    WHEN NOT conflict AND fresh AND $relationship_node_id IS NOT NULL THEN [1]
    ELSE []
END |
    MERGE (source:NodeTrustEntity {
        projection_name: $projection_name,
        node_id: $relationship_source
    })
    SET source.source_authority = 'postgresql',
        source.derived_from_outbox = true
    MERGE (target:NodeTrustEntity {
        projection_name: $projection_name,
        node_id: $relationship_target
    })
    SET target.source_authority = 'postgresql',
        target.derived_from_outbox = true
    MERGE (fact:NodeTrustFact {
        projection_name: $projection_name,
        node_id: $relationship_node_id
    })
    SET fact.active = true,
        fact.fact_id = $relationship_fact_id,
        fact.version_no = $relationship_version_no,
        fact.evidence_ids = $relationship_evidence_ids,
        fact.source_authority = 'postgresql',
        fact.derived_from_outbox = true
    MERGE (source)-[relationship:NodeTrustRelationship {
        projection_name: $projection_name,
        fact_id: $relationship_fact_id,
        version_no: $relationship_version_no
    }]->(target)
    SET relationship.predicate = $relationship_predicate,
        relationship.value = $relationship_value,
        relationship.evidence_ids = $relationship_evidence_ids,
        relationship.source_authority = 'postgresql',
        relationship.derived_from_outbox = true
    MERGE (fact)-[:NodeTrustSubject {projection_name: $projection_name}]->(source)
    MERGE (fact)-[:NodeTrustObject {projection_name: $projection_name}]->(target)
)
SET event.applied = CASE WHEN NOT conflict THEN true ELSE event.applied END
RETURN event.event_id AS event_id,
       event.event_digest AS event_digest,
       conflict AS conflict
"""

_RESET_PROJECTION = """
MATCH (node)
WHERE node.projection_name = $projection_name
WITH collect(node) AS nodes
FOREACH (node IN nodes | DETACH DELETE node)
RETURN size(nodes) AS deleted
"""

_COUNT_GRAPH_ONLY_AUTHORITY = """
MATCH (node)
WHERE (node:NodeTrustFact OR node:NodeTrustEntity)
  AND NOT (
      coalesce(node.source_authority, '') = 'postgresql'
      AND coalesce(node.derived_from_outbox, false) = true
  )
RETURN count(node) AS graph_only_count
"""

_READ_PROJECTED_EVENTS = """
MATCH (event:NodeTrustProjectionEvent {projection_name: $projection_name})
RETURN event.event_id AS event_id,
       event.event_type AS event_type,
       event.payload_json AS payload_json
ORDER BY event.event_id ASC
"""

_LOAD_CHECKPOINT = """
OPTIONAL MATCH (checkpoint:NodeTrustProjectionCheckpoint {
    projection_name: $projection_name
})
RETURN coalesce(checkpoint.checkpoint_position, 0) AS checkpoint_position
"""

_SAVE_CHECKPOINT = """
MERGE (checkpoint:NodeTrustProjectionCheckpoint {
    projection_name: $projection_name
})
ON CREATE SET checkpoint.checkpoint_position = 0,
              checkpoint.source_authority = 'postgresql',
              checkpoint.derived_from_outbox = true
WITH checkpoint,
     checkpoint.checkpoint_position AS previous_position,
     $checkpoint_position < checkpoint.checkpoint_position AS regressed
FOREACH (_ IN CASE WHEN regressed THEN [] ELSE [1] END |
    SET checkpoint.checkpoint_position = $checkpoint_position
)
RETURN previous_position AS previous_position,
       checkpoint.checkpoint_position AS checkpoint_position,
       regressed AS regressed
"""

_RESET_CHECKPOINT = """
MATCH (checkpoint:NodeTrustProjectionCheckpoint {
    projection_name: $projection_name
})
WITH collect(checkpoint) AS checkpoints
FOREACH (checkpoint IN checkpoints | DELETE checkpoint)
RETURN size(checkpoints) AS deleted
"""


def _bounded_text(value: object, *, code: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ProjectionError(code)
    return value


def _position(value: object, *, allow_zero: bool, code: str) -> int:
    minimum = 0 if allow_zero else 1
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ProjectionError(code)
    return value


def _single_record(result: QueryResult, *, code: str) -> QueryRecord:
    records = result[0]
    if (
        not isinstance(records, Sequence)
        or isinstance(records, (str, bytes, bytearray))
        or len(records) != 1
        or not isinstance(records[0], Mapping)
    ):
        raise ProjectionError(code)
    return records[0]


def _records(result: QueryResult, *, code: str) -> Sequence[QueryRecord]:
    records = result[0]
    if not isinstance(records, Sequence) or isinstance(records, (str, bytes, bytearray)):
        raise ProjectionError(code)
    if any(not isinstance(record, Mapping) for record in records):
        raise ProjectionError(code)
    return records


def _canonical_event(event: OutboxEventLike) -> tuple[OutboxEvent, str, str]:
    detached = OutboxEvent(
        event_id=event.event_id,
        event_type=event.event_type,
        payload=event.payload,
    )
    payload_json = json.dumps(
        detached.payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    digest = hashlib.sha256(
        json.dumps(
            {
                "event_id": detached.event_id,
                "event_type": detached.event_type,
                "payload": detached.payload,
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    return detached, payload_json, f"sha256:{digest}"


def _evidence_ids(value: object) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ProjectionError("relationship-evidence-invalid")
    evidence = [_bounded_text(item, code="relationship-evidence-invalid") for item in value]
    if not evidence:
        raise ProjectionError("relationship-evidence-invalid")
    return evidence


def _relationship_parameters(
    event_type: str,
    payload: Mapping[str, object],
) -> dict[str, object]:
    if event_type == "relationship.upsert":
        fact_id = _bounded_text(payload.get("fact_id"), code="relationship-fact-invalid")
        version_no = _position(
            payload.get("version_no"),
            allow_zero=False,
            code="relationship-version-invalid",
        )
        return {
            "relationship_node_id": _bounded_text(
                payload.get("node_id"), code="relationship-node-invalid"
            ),
            "relationship_source": _bounded_text(
                payload.get("source"), code="relationship-source-invalid"
            ),
            "relationship_target": _bounded_text(
                payload.get("target"), code="relationship-target-invalid"
            ),
            "relationship_predicate": _bounded_text(
                payload.get("predicate"), code="relationship-predicate-invalid"
            ),
            "relationship_value": payload.get("value"),
            "relationship_fact_id": fact_id,
            "relationship_version_no": version_no,
            "relationship_evidence_ids": _evidence_ids(payload.get("evidence_ids")),
        }
    if event_type == "fact.accepted":
        fact_id = _bounded_text(payload.get("fact_id"), code="relationship-fact-invalid")
        qualifiers = payload.get("qualifiers")
        percentage: object = None
        if isinstance(qualifiers, Mapping):
            percentage = qualifiers.get("percentage")
        return {
            "relationship_node_id": f"fact:{fact_id}",
            "relationship_source": "entity:"
            + _bounded_text(payload.get("subject_id"), code="relationship-source-invalid"),
            "relationship_target": "entity:"
            + _bounded_text(payload.get("object_id"), code="relationship-target-invalid"),
            "relationship_predicate": _bounded_text(
                payload.get("predicate"), code="relationship-predicate-invalid"
            ),
            "relationship_value": percentage,
            "relationship_fact_id": fact_id,
            "relationship_version_no": _position(
                payload.get("version_no"),
                allow_zero=False,
                code="relationship-version-invalid",
            ),
            "relationship_evidence_ids": _evidence_ids(payload.get("evidence_ids")),
        }
    return {
        "relationship_node_id": None,
        "relationship_source": None,
        "relationship_target": None,
        "relationship_predicate": None,
        "relationship_value": None,
        "relationship_fact_id": None,
        "relationship_version_no": None,
        "relationship_evidence_ids": None,
    }


def _event_parameters(event: OutboxEventLike) -> dict[str, object]:
    detached, payload_json, event_digest = _canonical_event(event)
    payload = detached.payload
    authority = payload.get("source_authority", payload.get("authority"))
    if detached.event_type == "graph.authoritative-write" or (
        isinstance(authority, str) and authority.casefold() != "postgresql"
    ):
        raise ProjectionError("graph-only-authority-forbidden")

    entity_node_id: str | None = None
    entity_kind: str | None = None
    entity_label: str | None = None
    if detached.event_type == "entity.upsert":
        entity_node_id = _bounded_text(payload.get("node_id"), code="entity-node-invalid")
        entity_kind = _bounded_text(payload.get("kind"), code="entity-kind-invalid")
        entity_label = _bounded_text(payload.get("label"), code="entity-label-invalid")

    parameters: dict[str, object] = {
        "event_id": detached.event_id,
        "event_type": detached.event_type,
        "payload_json": payload_json,
        "event_digest": event_digest,
        "entity_node_id": entity_node_id,
        "entity_kind": entity_kind,
        "entity_label": entity_label,
    }
    parameters["retract_fact_id"] = None
    parameters["retract_version"] = None
    if detached.event_type in {"fact.retracted", "fact.accepted"}:
        parameters["retract_fact_id"] = _bounded_text(
            payload.get("fact_id"), code="relationship-fact-invalid"
        )
        parameters["retract_version"] = _position(
            payload.get("version_no"), allow_zero=False, code="relationship-version-invalid"
        )
    parameters.update(_relationship_parameters(detached.event_type, payload))
    return parameters


class _Neo4jExecutor:
    """Delegate the shared, capability-minimal driver invocation."""

    def __init__(
        self,
        *,
        driver: Neo4jDriver,
        database: str,
        projection_name: str,
    ) -> None:
        if not callable(getattr(driver, "execute_query", None)):
            raise TypeError("driver must expose execute_query")
        self._driver = driver
        self._database = _bounded_text(database, code="neo4j-database-invalid")
        self._projection_name = _bounded_text(
            projection_name,
            code="projection-name-invalid",
        )

    @property
    def projection_name(self) -> str:
        return self._projection_name

    def execute(self, query: str, parameters: Mapping[str, object]) -> QueryResult:
        return self._driver.execute_query(
            query,
            parameters_=parameters,
            database_=self._database,
        )


class Neo4jProjectionSink:
    """Store only an idempotent projection of PostgreSQL outbox events in Neo4j."""

    def __init__(
        self,
        *,
        driver: Neo4jDriver,
        database: str,
        projection_name: str,
    ) -> None:
        self._neo4j = _Neo4jExecutor(
            driver=driver,
            database=database,
            projection_name=projection_name,
        )

    def apply(self, event: OutboxEventLike) -> None:
        parameters = _event_parameters(event)
        parameters["projection_name"] = self._neo4j.projection_name
        record = _single_record(
            self._neo4j.execute(_APPLY_EVENT, parameters),
            code="neo4j-apply-result-invalid",
        )
        conflict = record.get("conflict")
        if conflict is True:
            raise ProjectionError("conflicting-duplicate-event")
        if conflict is not False:
            raise ProjectionError("neo4j-apply-result-invalid")
        if (
            record.get("event_id") != parameters["event_id"]
            or record.get("event_digest") != parameters["event_digest"]
        ):
            raise ProjectionError("neo4j-apply-result-invalid")

    def reset(self) -> None:
        _single_record(
            self._neo4j.execute(
                _RESET_PROJECTION,
                {"projection_name": self._neo4j.projection_name},
            ),
            code="neo4j-reset-result-invalid",
        )

    def semantic_digest(self) -> str:
        authority = _single_record(
            self._neo4j.execute(
                _COUNT_GRAPH_ONLY_AUTHORITY,
                {"projection_name": self._neo4j.projection_name},
            ),
            code="neo4j-authority-result-invalid",
        ).get("graph_only_count")
        graph_only_count = _position(
            authority,
            allow_zero=True,
            code="neo4j-authority-result-invalid",
        )
        if graph_only_count:
            raise ProjectionError("graph-only-authority-forbidden")

        records = _records(
            self._neo4j.execute(
                _READ_PROJECTED_EVENTS,
                {"projection_name": self._neo4j.projection_name},
            ),
            code="neo4j-event-result-invalid",
        )
        events: list[OutboxEvent] = []
        for record in records:
            payload_json = record.get("payload_json")
            if not isinstance(payload_json, str):
                raise ProjectionError("neo4j-event-result-invalid")
            try:
                payload = json.loads(payload_json)
            except (TypeError, json.JSONDecodeError) as error:
                raise ProjectionError("neo4j-event-result-invalid") from error
            if not isinstance(payload, Mapping):
                raise ProjectionError("neo4j-event-result-invalid")
            events.append(
                OutboxEvent(
                    event_id=_position(
                        record.get("event_id"),
                        allow_zero=False,
                        code="neo4j-event-result-invalid",
                    ),
                    event_type=_bounded_text(
                        record.get("event_type"),
                        code="neo4j-event-result-invalid",
                    ),
                    payload=cast(Mapping[str, object], payload),
                )
            )
        return semantic_event_digest(events)


class Neo4jCheckpointStore:
    """Persist monotonic projection progress separately from authoritative data."""

    def __init__(
        self,
        *,
        driver: Neo4jDriver,
        database: str,
        projection_name: str,
    ) -> None:
        self._neo4j = _Neo4jExecutor(
            driver=driver,
            database=database,
            projection_name=projection_name,
        )

    def load(self) -> int:
        value = _single_record(
            self._neo4j.execute(
                _LOAD_CHECKPOINT,
                {"projection_name": self._neo4j.projection_name},
            ),
            code="checkpoint-result-invalid",
        ).get("checkpoint_position")
        return _position(
            value,
            allow_zero=True,
            code="checkpoint-position-invalid",
        )

    def save(self, event_id: int) -> None:
        position = _position(
            event_id,
            allow_zero=False,
            code="checkpoint-position-invalid",
        )
        record = _single_record(
            self._neo4j.execute(
                _SAVE_CHECKPOINT,
                {
                    "projection_name": self._neo4j.projection_name,
                    "checkpoint_position": position,
                },
            ),
            code="checkpoint-result-invalid",
        )
        regressed = record.get("regressed")
        if regressed is True:
            raise ProjectionError("checkpoint-regression")
        if regressed is not False or record.get("checkpoint_position") != position:
            raise ProjectionError("checkpoint-result-invalid")

    def reset(self) -> None:
        _single_record(
            self._neo4j.execute(
                _RESET_CHECKPOINT,
                {"projection_name": self._neo4j.projection_name},
            ),
            code="checkpoint-result-invalid",
        )


__all__ = ["Neo4jCheckpointStore", "Neo4jDriver", "Neo4jProjectionSink"]
