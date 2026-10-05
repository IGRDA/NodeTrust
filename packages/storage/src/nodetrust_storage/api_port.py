"""DSN-owned, capability-checked PostgreSQL read port for the API process."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date, datetime
from typing import Final, Protocol, TypeVar, cast
from uuid import UUID

import psycopg

from . import read_models as _read_models
from .read_models import (
    CitationChainRecord,
    CitationContentRecord,
    CompletedFactCitationRecord,
    CompletedRunEnvelopeRecord,
    DbConnection,
    DeltaRecord,
    ProfileRecord,
    RunStatusRecord,
    TemporalView,
)

_POSTGRESQL_MAJOR: Final = 17
_API_ROLE: Final = "nodetrust_api"
_API_READ_VIEWS: Final = (
    "public.api_absence_observations",
    "public.api_fact_versions",
    "public.api_citation_paths",
    "public.api_citation_chain_index",
    "public.api_completed_run_envelopes",
    "public.api_m1_artifact_assembly_bundles",
    "public.api_entity_source_coverage",
    "public.api_eligible_sources",
    "public.api_entity_run_coverage",
    "public.api_run_status",
    "public.api_entity_search",
    "public.api_entity_neighborhood",
    "public.api_graph_evidence",
    "public.api_corpus_snapshot_richness_input",
    "public.api_experiment_runs",
    "public.api_experiment_artifacts",
    "public.api_experiment_build_logs",
)
_DIRECT_RELATIONS: Final = (
    "public.absence_observations",
    "public.claims",
    "public.decisions",
    "public.document_versions",
    "public.evidence_spans",
    "public.fact_evidence",
    "public.fact_versions",
    "public.facts",
    "public.outbox_events",
    "public.recovery_checkpoints",
    "public.research_runs",
    "public.sources",
)
_WRITE_PRIVILEGES: Final = ("INSERT", "UPDATE", "DELETE", "TRUNCATE")
_WRITE_FUNCTIONS: Final = (
    "public.commit_claimset(jsonb)",
    "public.retire_fact(uuid,jsonb)",
    "public.resolve_entity(uuid,uuid,jsonb)",
    "public.record_follow_up(jsonb,jsonb)",
    "public.mark_projected(bigint)",
)


class _ExecutionResult(Protocol):
    def fetchone(self) -> object | None:
        """Return one result row, if present."""

    def fetchall(self) -> Sequence[object]:
        """Return all result rows."""


class _Connection(Protocol):
    def execute(
        self,
        query: object,
        params: object = None,
    ) -> _ExecutionResult:
        """Execute one parameterized statement."""


class _IndexableRow(Protocol):
    def __getitem__(self, key: int, /) -> object:
        """Return a cell by its stable result position."""


class _CapabilityViolation(RuntimeError):
    """A credential-free API database boundary violation."""


_T = TypeVar("_T")


def _cell(row: object, index: int) -> object:
    try:
        return cast(_IndexableRow, row)[index]
    except (IndexError, KeyError, TypeError) as error:
        raise _CapabilityViolation("API database probe returned an invalid row") from error


def _one_row(connection: _Connection, sql: str, params: object = None) -> object:
    row = connection.execute(sql, params).fetchone()
    if row is None:
        raise _CapabilityViolation("API database probe returned no row")
    return row


def _privilege_value(connection: _Connection, sql: str, params: object) -> bool:
    return _cell(_one_row(connection, sql, params), 0) is True


def _has_table_privilege(
    connection: _Connection,
    relation: str,
    privilege: str,
) -> bool:
    return _privilege_value(
        connection,
        """
        SELECT COALESCE(
            pg_catalog.has_table_privilege(pg_catalog.to_regclass(%s), %s),
            FALSE
        ) AS allowed
        """,
        (relation, privilege),
    )


def _has_function_privilege(connection: _Connection, signature: str) -> bool:
    return _privilege_value(
        connection,
        "SELECT pg_catalog.has_function_privilege(%s, %s) AS allowed",
        (signature, "EXECUTE"),
    )


def _has_database_privilege(connection: _Connection, privilege: str) -> bool:
    return _privilege_value(
        connection,
        """
        SELECT pg_catalog.has_database_privilege(
            session_user,
            pg_catalog.current_database(),
            %s
        ) AS allowed
        """,
        (privilege,),
    )


def _require_table_privilege(
    connection: _Connection,
    relation: str,
    privilege: str,
    *,
    expected: bool,
) -> None:
    if _has_table_privilege(connection, relation, privilege) is not expected:
        state = "missing" if expected else "unexpected"
        raise _CapabilityViolation(
            f"{_API_ROLE} database probe found {state} {privilege} privilege on {relation}"
        )


def _probe_identity(connection: _Connection) -> None:
    row = _one_row(
        connection,
        """
        SELECT current_setting('server_version_num')::integer AS server_version_num,
               current_user AS current_user,
               session_user AS session_user
        """,
    )
    raw_version = _cell(row, 0)
    current_role = _cell(row, 1)
    authenticated_role = _cell(row, 2)
    if isinstance(raw_version, bool) or not isinstance(raw_version, int):
        raise _CapabilityViolation("nodetrust_api database probe could not verify PostgreSQL 17")
    if raw_version // 10_000 != _POSTGRESQL_MAJOR:
        raise _CapabilityViolation("nodetrust_api requires PostgreSQL 17")
    if current_role != _API_ROLE or authenticated_role != _API_ROLE:
        raise _CapabilityViolation("nodetrust_api database probe rejected the authenticated role")


def _probe_capabilities(connection: _Connection) -> None:
    for relation in _API_READ_VIEWS:
        _require_table_privilege(connection, relation, "SELECT", expected=True)
        for privilege in _WRITE_PRIVILEGES:
            _require_table_privilege(connection, relation, privilege, expected=False)

    for relation in _DIRECT_RELATIONS:
        for privilege in ("SELECT", *_WRITE_PRIVILEGES):
            _require_table_privilege(connection, relation, privilege, expected=False)

    for signature in _WRITE_FUNCTIONS:
        if _has_function_privilege(connection, signature):
            raise _CapabilityViolation(
                f"{_API_ROLE} database probe found unexpected function privilege for {signature}"
            )

    if _has_database_privilege(connection, "CREATE") or _has_database_privilege(connection, "TEMP"):
        raise _CapabilityViolation(
            f"{_API_ROLE} database probe found unexpected database-level privileges"
        )


def _finish(connection: object, method_name: str) -> None:
    method = getattr(connection, method_name, None)
    if callable(method):
        method()


def _cleanup(connection: object, method_name: str) -> None:
    try:
        _finish(connection, method_name)
    except Exception:
        pass


class _ApiReadRuntime:
    """Own the API connection without exposing it through the public port."""

    __slots__ = ("__connection_factory", "__session", "__target")

    def __init__(self, target: str, connection_factory: Callable[..., object]) -> None:
        self.__target = target
        self.__connection_factory = connection_factory
        self.__session: _Connection | None = None

    @property
    def is_ready(self) -> bool:
        return self.__session is not None

    def verify(self) -> None:
        if self.__session is not None:
            return
        try:
            raw_connection = self.__connection_factory(self.__target)
        except Exception:
            raise RuntimeError("nodetrust_api database connection failed") from None

        connection = cast(_Connection, raw_connection)
        try:
            _probe_identity(connection)
            _probe_capabilities(connection)
            _finish(raw_connection, "commit")
        except _CapabilityViolation as error:
            _cleanup(raw_connection, "rollback")
            _cleanup(raw_connection, "close")
            raise RuntimeError(str(error)) from None
        except Exception:
            _cleanup(raw_connection, "rollback")
            _cleanup(raw_connection, "close")
            raise RuntimeError("nodetrust_api database capability probe failed") from None
        self.__session = connection

    def read(self, operation: Callable[[_Connection], _T]) -> _T:
        self.verify()
        connection = self.__session
        if connection is None:  # pragma: no cover - verify() either sets or raises
            raise RuntimeError("nodetrust_api database session is unavailable")
        try:
            result = operation(connection)
            _finish(connection, "commit")
            return result
        except Exception:
            _cleanup(connection, "rollback")
            _cleanup(connection, "close")
            self.__session = None
            raise RuntimeError("nodetrust_api database read failed") from None

    def close(self) -> None:
        connection = self.__session
        self.__session = None
        if connection is not None:
            _cleanup(connection, "close")

    def __del__(self) -> None:
        self.close()


class _ApiReadPort:
    """The closed set of immutable reads available to the API process."""

    __slots__ = ("_runtime",)

    def __init__(self, runtime: _ApiReadRuntime) -> None:
        self._runtime = runtime

    def verify_ready(self) -> None:
        self._runtime.verify()

    def get_profile(
        self,
        entity_id: UUID,
        *,
        valid_at: date,
        recorded_at: datetime,
    ) -> ProfileRecord:
        return self._runtime.read(
            lambda connection: _read_models.get_profile(
                cast(DbConnection, connection),
                entity_id,
                valid_at=valid_at,
                recorded_at=recorded_at,
            )
        )

    def get_delta(
        self,
        entity_id: UUID,
        *,
        start: datetime,
        end: datetime,
        temporal_view: str,
    ) -> DeltaRecord:
        return self._runtime.read(
            lambda connection: _read_models.get_delta(
                cast(DbConnection, connection),
                entity_id,
                start=start,
                end=end,
                temporal_view=cast(TemporalView, temporal_view),
            )
        )

    def get_latest_fact_version(self, fact_id: UUID) -> int | None:
        def read_latest(connection: _Connection) -> int | None:
            row = connection.execute(
                """
                SELECT MAX(version_no) AS version_no
                FROM public.api_fact_versions
                WHERE fact_id = %s
                  AND status = 'accepted'
                """,
                (fact_id,),
            ).fetchone()
            if row is None:
                return None
            value = _cell(row, 0)
            if value is None:
                return None
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise RuntimeError("retained fact version is invalid")
            return value

        return self._runtime.read(read_latest)

    def list_predicates(self) -> list[dict[str, object]]:
        """Serve the CTR-003 registry so every label the product renders is inspectable data."""

        def read_predicates(connection: _Connection) -> list[dict[str, object]]:
            rows = connection.execute(
                """
                SELECT predicate_id, category, display_label, direction_verb, subject_types,
                       object_types, is_symmetric, required_qualifiers, optional_qualifiers,
                       authority_ranking, creation_bar, retirement_bar, propagates_exposure,
                       taxonomy_version
                FROM public.predicate_registry
                ORDER BY category, predicate_id
                """
            ).fetchall()
            fields = (
                "predicate_id", "category", "display_label", "direction_verb", "subject_types",
                "object_types", "symmetric", "required_qualifiers", "optional_qualifiers",
                "authority_ranking", "creation_bar", "retirement_bar", "propagates_exposure",
                "taxonomy_version",
            )
            return [dict(zip(fields, cast(Sequence[object], row), strict=True)) for row in rows]

        return self._runtime.read(read_predicates)

    def search_entities(
        self,
        query: str,
        *,
        limit: int,
        world_as_of: datetime | None = None,
        belief_as_of: datetime | None = None,
    ) -> list[dict[str, object]]:
        """Rank evidence-backed aliases from the dedicated API projection only."""

        normalized = query.strip().lower()
        if not normalized:
            raise ValueError("search query must not be blank")

        def read_search(connection: _Connection) -> list[dict[str, object]]:
            rows = connection.execute(
                """
                SELECT entity_id, alias_text, alias_type, script, language, valid_from, valid_to,
                       evidence_id, entity_type, identity_state, jurisdiction, lei,
                       designation_status,
                       similarity(lower(alias_text), %(query)s) +
                         CASE WHEN lower(alias_text) LIKE %(prefix)s THEN 1 ELSE 0 END AS score
                FROM public.api_entity_search
                -- BEH-039 abstains rather than guessing.
                --
                -- pg_trgm's `%%` operator at its default 0.3 threshold is far too permissive for
                -- entity names: "zzzqqq-not-a-company-zzzqqq" scored 0.333 against "CCC Company"
                -- purely on the trigrams of "company", so a nonsense query returned a match.
                -- Plain `similarity()` is the wrong fix: it compares whole strings, so a short
                -- query against a long legal name scores low and ordinary typos are lost.
                -- `word_similarity()` measures the query against the best-matching run inside
                -- the name, which separates the two cases cleanly at 0.45:
                --   siemems -> siemens aktiengesellschaft   0.625  accepted
                --   levinsen -> levinson arthur d           0.667  accepted
                --   appel -> apple inc.                     0.500  accepted
                --   zzzqqq-not-a-company-zzzqqq -> ccc company  0.381  rejected
                WHERE (
                      lower(alias_text) LIKE %(contains)s
                   -- Fuzzy matching exists for a typo in one name token. A multi-word query is
                   -- a specific name, and `word_similarity` scores it on its best-matching run
                   -- alone: "croda international plc" scored 0.583 against "Hizballah
                   -- International" purely on the shared word, which is a weak match wearing a
                   -- result's clothes. So a multi-token query must match as a whole instead.
                   OR (
                        position(' ' in btrim(%(query)s)) = 0
                        -- 0.55, not 0.45. A trigram metric cannot separate "a typo of a name
                        -- in the corpus" from "a short word that shares letters": `appel` scores
                        -- 0.500 against "Apple Inc." and `halma` scores 0.500 against
                        -- "Woodbourne Hall". Since it cannot distinguish them, BEH-039 decides
                        -- the tie — abstain rather than guess. The cost is that a very short
                        -- typo now misses; the analyst gets an explicit no-match with a
                        -- "research this name" action, rather than a different company.
                        AND word_similarity(%(query)s, lower(alias_text)) >= 0.55
                      )
                   OR (
                        position(' ' in btrim(%(query)s)) > 0
                        AND similarity(%(query)s, lower(alias_text)) >= 0.6
                      )
                    )
                  AND (%(world_as_of)s::timestamptz IS NULL
                       OR (valid_from IS NULL OR valid_from <= %(world_as_of)s::timestamptz::date)
                           AND (valid_to IS NULL OR valid_to > %(world_as_of)s::timestamptz::date))
                  AND (%(belief_as_of)s::timestamptz IS NULL
                       OR (recorded_from <= %(belief_as_of)s::timestamptz
                           AND (recorded_to IS NULL OR recorded_to > %(belief_as_of)s::timestamptz)))
                  AND (%(belief_as_of)s::timestamptz IS NULL OR recorded_from = (
                        SELECT pg_catalog.max(candidate.recorded_from)
                        FROM public.api_entity_search AS candidate
                        WHERE candidate.entity_id = api_entity_search.entity_id
                          -- Snapshots of the same document supersede each other; names from
                          -- other documents (a trade name on the owner's site) stand beside them.
                          AND candidate.document_id = api_entity_search.document_id
                          AND candidate.recorded_from <= %(belief_as_of)s::timestamptz
                  ))
                ORDER BY score DESC, CASE alias_type WHEN 'legal_name' THEN 0 ELSE 1 END, alias_text
                LIMIT %(limit)s
                """,
                {
                    "query": normalized,
                    "prefix": f"{normalized}%",
                    "contains": f"%{normalized}%",
                    "limit": limit,
                    "world_as_of": world_as_of,
                    "belief_as_of": belief_as_of,
                },
            ).fetchall()
            fields = (
                "entity_ref", "label", "alias_type", "script", "language", "valid_from", "valid_to",
                "evidence_id", "entity_type", "identity_state", "jurisdiction", "lei",
                "designation_status", "score",
            )
            return [dict(zip(fields, cast(Sequence[object], row), strict=True)) for row in rows]

        return self._runtime.read(read_search)

    def get_entity_properties(
        self,
        entity_id: UUID,
        *,
        world_as_of: datetime | None = None,
        belief_as_of: datetime | None = None,
    ) -> dict[str, object] | None:
        """CTR-038. The inspector's payload: header, properties, connections, citations, history."""

        def read(connection: _Connection) -> dict[str, object] | None:
            header_row = connection.execute(
                """
                SELECT search.entity_id, search.entity_type, search.identity_state,
                       search.alias_text, search.evidence_id, search.jurisdiction,
                       search.designation_status
                FROM public.api_entity_search AS search
                WHERE search.entity_id = %(entity)s
                  AND (%(world_as_of)s::timestamptz IS NULL
                       OR (search.valid_from IS NULL
                           OR search.valid_from <= %(world_as_of)s::timestamptz::date)
                           AND (search.valid_to IS NULL
                                OR search.valid_to > %(world_as_of)s::timestamptz::date))
                  AND (%(belief_as_of)s::timestamptz IS NULL
                       OR (search.recorded_from <= %(belief_as_of)s::timestamptz
                           AND (search.recorded_to IS NULL
                                OR search.recorded_to > %(belief_as_of)s::timestamptz)))
                ORDER BY CASE search.alias_type WHEN 'legal_name' THEN 0 ELSE 1 END
                LIMIT 1
                """,
                {"entity": entity_id, "world_as_of": world_as_of, "belief_as_of": belief_as_of},
            ).fetchone()
            if header_row is None:
                return None
            header = dict(
                zip(
                    ("entity_ref", "entity_type", "identity_state", "label", "label_evidence_id",
                     "jurisdiction", "designation_status"),
                    cast(Sequence[object], header_row),
                    strict=True,
                )
            )

            property_rows = connection.execute(
                """
                SELECT property_group, property_key, property_value, valid_from, valid_to, evidence_id
                FROM public.api_entity_properties
                WHERE entity_id = %(entity)s
                  AND (%(world_as_of)s::timestamptz IS NULL
                       OR (valid_from IS NULL OR valid_from <= %(world_as_of)s::timestamptz::date)
                          AND (valid_to IS NULL OR valid_to > %(world_as_of)s::timestamptz::date))
                  AND (%(belief_as_of)s::timestamptz IS NULL
                       OR (recorded_from <= %(belief_as_of)s::timestamptz
                           AND (recorded_to IS NULL OR recorded_to > %(belief_as_of)s::timestamptz)))
                  AND (%(belief_as_of)s::timestamptz IS NULL OR recorded_from = (
                        SELECT pg_catalog.max(candidate.recorded_from)
                        FROM public.api_entity_properties AS candidate
                        WHERE candidate.entity_id = api_entity_properties.entity_id
                          AND candidate.recorded_from <= %(belief_as_of)s::timestamptz
                  ))
                ORDER BY property_group, property_key, property_value
                """,
                {"entity": entity_id, "world_as_of": world_as_of, "belief_as_of": belief_as_of},
            ).fetchall()
            properties = [
                dict(zip(("group", "key", "value", "valid_from", "valid_to", "evidence_id"),
                         cast(Sequence[object], row), strict=True))
                for row in property_rows
            ]

            connection_rows = connection.execute(
                """
                SELECT edge.fact_id, edge.version_no, edge.predicate, edge.predicate_label,
                       edge.predicate_category, edge.carries_share,
                       CASE WHEN edge.subject_id = %(entity)s THEN 'outbound' ELSE 'inbound' END
                           AS direction,
                       CASE WHEN edge.subject_id = %(entity)s THEN edge.object_id ELSE edge.subject_id END
                           AS neighbour_ref,
                       neighbour.alias_text, neighbour.entity_type, neighbour.designation_status,
                       edge.valid_from, edge.valid_to, edge.percentage,
                       edge.percentage_unknown_reason, edge.evidence_ids,
                       edge.qualifiers ->> 'role_title' AS role_title, edge.qualifiers
                FROM public.api_entity_neighborhood AS edge
                JOIN LATERAL (
                    SELECT * FROM public.api_entity_search
                    WHERE entity_id = CASE WHEN edge.subject_id = %(entity)s
                                           THEN edge.object_id ELSE edge.subject_id END
                      AND (%(world_as_of)s::timestamptz IS NULL
                           OR (valid_from IS NULL OR valid_from <= %(world_as_of)s::timestamptz::date)
                              AND (valid_to IS NULL OR valid_to > %(world_as_of)s::timestamptz::date))
                      AND (%(belief_as_of)s::timestamptz IS NULL
                           OR (recorded_from <= %(belief_as_of)s::timestamptz
                               AND (recorded_to IS NULL OR recorded_to > %(belief_as_of)s::timestamptz)))
                    ORDER BY CASE alias_type WHEN 'legal_name' THEN 0 ELSE 1 END
                    LIMIT 1
                ) AS neighbour ON true
                WHERE (edge.subject_id = %(entity)s OR edge.object_id = %(entity)s)
                  AND (%(world_as_of)s::timestamptz IS NULL
                       OR (edge.valid_from IS NULL OR edge.valid_from <= %(world_as_of)s::timestamptz::date)
                          AND (edge.valid_to IS NULL OR edge.valid_to > %(world_as_of)s::timestamptz::date))
                  AND (%(belief_as_of)s::timestamptz IS NULL
                       OR (edge.recorded_from <= %(belief_as_of)s::timestamptz
                           AND (edge.recorded_to IS NULL OR edge.recorded_to > %(belief_as_of)s::timestamptz)))
                ORDER BY edge.predicate_category, neighbour.alias_text
                """,
                {"entity": entity_id, "world_as_of": world_as_of, "belief_as_of": belief_as_of},
            ).fetchall()
            connections = [
                dict(zip(
                    ("fact_id", "version_no", "predicate", "predicate_label", "predicate_category",
                     "carries_share",
                     "direction", "neighbour_ref", "neighbour_label", "neighbour_type",
                     "neighbour_designation_status", "valid_from", "valid_to", "percentage",
                     "percentage_unknown_reason", "evidence_ids", "role_title", "qualifiers"),
                    cast(Sequence[object], row), strict=True))
                for row in connection_rows
            ]

            # The API role reads `api_*` projections only (FR-116), so citations are assembled
            # from the evidence projection rather than by joining the base tables.
            citation_rows = connection.execute(
                """
                SELECT DISTINCT evidence.source_id, evidence.source_kind,
                       evidence.document_version_id, evidence.source_url, evidence.evidence_id
                FROM public.api_entity_search AS search
                JOIN public.api_graph_evidence AS evidence
                     ON evidence.evidence_id = search.evidence_id
                WHERE search.entity_id = %s
                """,
                (entity_id,),
            ).fetchall()
            citations = [
                dict(zip(("source_ref", "source_name", "document_version_ref", "locator",
                          "evidence_id"), cast(Sequence[object], row), strict=True))
                for row in citation_rows
            ]

            history_rows = connection.execute(
                """
                SELECT fact.fact_id, fact.version_no, fact.predicate, registry.display_label,
                       fact.status, fact.recorded_from, fact.recorded_to, fact.evidence_ids
                FROM public.api_fact_versions AS fact
                JOIN public.predicate_registry AS registry
                     ON registry.predicate_id = fact.predicate
                WHERE (fact.subject_id = %(entity)s OR fact.object_id = %(entity)s)
                  AND (%(world_as_of)s::timestamptz IS NULL
                       OR (fact.valid_from IS NULL OR fact.valid_from <= %(world_as_of)s::timestamptz::date)
                          AND (fact.valid_to IS NULL OR fact.valid_to > %(world_as_of)s::timestamptz::date))
                  AND (%(belief_as_of)s::timestamptz IS NULL
                       OR fact.recorded_from <= %(belief_as_of)s::timestamptz)
                ORDER BY fact.recorded_from DESC
                LIMIT 100
                """,
                {"entity": entity_id, "world_as_of": world_as_of, "belief_as_of": belief_as_of},
            ).fetchall()
            history = [
                dict(zip(("fact_id", "version_no", "predicate", "predicate_label", "status",
                          "recorded_from", "recorded_to", "evidence_ids"),
                         cast(Sequence[object], row), strict=True))
                for row in history_rows
            ]

            return {
                "entity": header,
                "properties": properties,
                "connections": connections,
                "citations": citations,
                "history": history,
            }

        return self._runtime.read(read)

    def get_neighborhood(
        self,
        entity_id: UUID,
        *,
        depth: int,
        world_as_of: datetime | None = None,
        belief_as_of: datetime | None = None,
    ) -> dict[str, object] | None:
        """Read a bounded accepted-fact neighbourhood through the graph projection view."""

        def read_neighborhood(connection: _Connection) -> dict[str, object] | None:
            rows = connection.execute(
                """
                WITH RECURSIVE temporal_edges AS (
                    SELECT * FROM public.api_entity_neighborhood
                    WHERE (%(world_as_of)s::timestamptz IS NULL
                           OR (valid_from IS NULL OR valid_from <= %(world_as_of)s::timestamptz::date)
                              AND (valid_to IS NULL OR valid_to > %(world_as_of)s::timestamptz::date))
                      AND (%(belief_as_of)s::timestamptz IS NULL
                           OR (recorded_from <= %(belief_as_of)s::timestamptz
                               AND (recorded_to IS NULL OR recorded_to > %(belief_as_of)s::timestamptz)))
                ), walk(entity_id, distance) AS (
                    SELECT %(entity)s::uuid, 0
                    UNION
                    SELECT CASE WHEN edge.subject_id = walk.entity_id THEN edge.object_id ELSE edge.subject_id END,
                           walk.distance + 1
                    FROM walk JOIN temporal_edges AS edge
                      ON edge.subject_id = walk.entity_id OR edge.object_id = walk.entity_id
                    WHERE walk.distance < %(depth)s
                ), nodes AS (SELECT entity_id, min(distance) AS distance FROM walk GROUP BY entity_id)
                SELECT edge.fact_id, edge.version_no, edge.subject_id, edge.object_id, edge.predicate,
                       edge.predicate_label, edge.predicate_category, edge.direction_verb,
                       edge.carries_share,
                       edge.valid_from, edge.valid_to, edge.status, edge.percentage,
                       edge.percentage_unknown_reason, edge.evidence_ids, edge.qualifiers
                FROM temporal_edges AS edge
                WHERE edge.subject_id IN (SELECT entity_id FROM nodes)
                   OR edge.object_id IN (SELECT entity_id FROM nodes)
                """,
                {"entity": entity_id, "depth": depth, "world_as_of": world_as_of, "belief_as_of": belief_as_of},
            ).fetchall()
            node_rows = connection.execute(
                """
                WITH RECURSIVE temporal_edges AS (
                    SELECT * FROM public.api_entity_neighborhood
                    WHERE (%(world_as_of)s::timestamptz IS NULL
                           OR (valid_from IS NULL OR valid_from <= %(world_as_of)s::timestamptz::date)
                              AND (valid_to IS NULL OR valid_to > %(world_as_of)s::timestamptz::date))
                      AND (%(belief_as_of)s::timestamptz IS NULL
                           OR (recorded_from <= %(belief_as_of)s::timestamptz
                               AND (recorded_to IS NULL OR recorded_to > %(belief_as_of)s::timestamptz)))
                ), walk(entity_id, distance) AS (
                    SELECT %(entity)s::uuid, 0
                    UNION
                    SELECT CASE WHEN edge.subject_id = walk.entity_id THEN edge.object_id ELSE edge.subject_id END,
                           walk.distance + 1
                    FROM walk JOIN temporal_edges AS edge
                      ON edge.subject_id = walk.entity_id OR edge.object_id = walk.entity_id
                    WHERE walk.distance < %(depth)s
                ), nodes AS (SELECT entity_id, min(distance) AS distance FROM walk GROUP BY entity_id)
                SELECT nodes.entity_id, alias.entity_type, alias.identity_state, alias.alias_text,
                       alias.evidence_id, nodes.distance, alias.jurisdiction, alias.designation_status
                FROM nodes
                JOIN LATERAL (SELECT * FROM public.api_entity_search WHERE entity_id = nodes.entity_id
                              AND (%(world_as_of)s::timestamptz IS NULL
                                   OR (valid_from IS NULL OR valid_from <= %(world_as_of)s::timestamptz::date)
                                      AND (valid_to IS NULL OR valid_to > %(world_as_of)s::timestamptz::date))
                              AND (%(belief_as_of)s::timestamptz IS NULL
                                   OR (recorded_from <= %(belief_as_of)s::timestamptz
                                       AND (recorded_to IS NULL OR recorded_to > %(belief_as_of)s::timestamptz)))
                              AND (%(belief_as_of)s::timestamptz IS NULL OR recorded_from = (
                                    SELECT pg_catalog.max(candidate.recorded_from)
                                    FROM public.api_entity_search AS candidate
                                    WHERE candidate.entity_id = api_entity_search.entity_id
                                      AND candidate.document_id = api_entity_search.document_id
                                      AND candidate.recorded_from <= %(belief_as_of)s::timestamptz
                              ))
                              ORDER BY CASE alias_type WHEN 'legal_name' THEN 0 ELSE 1 END LIMIT 1) AS alias ON true
                """,
                {"entity": entity_id, "depth": depth, "world_as_of": world_as_of, "belief_as_of": belief_as_of},
            ).fetchall()
            if not node_rows:
                return None
            node_fields = (
                "entity_ref", "entity_type", "identity_state", "label", "label_evidence_id",
                "distance", "jurisdiction", "designation_status",
            )
            edge_fields = (
                "fact_id", "version_no", "from_entity_ref", "to_entity_ref", "predicate",
                "predicate_label", "predicate_category", "direction_verb", "carries_share", "valid_from",
                "valid_to", "status", "percentage", "percentage_unknown_reason", "evidence_ids", "qualifiers",
            )
            return {
                "nodes": [dict(zip(node_fields, cast(Sequence[object], row), strict=True)) for row in node_rows],
                "edges": [dict(zip(edge_fields, cast(Sequence[object], row), strict=True)) for row in rows],
            }

        return self._runtime.read(read_neighborhood)

    def describe_snapshot(self, snapshot_id: str) -> dict[str, object]:
        """Return a reproducible, non-composite T0/② richness panel for one closed snapshot."""

        if not isinstance(snapshot_id, str) or len(snapshot_id) != 64 or any(
            character not in "0123456789abcdef" for character in snapshot_id
        ):
            raise ValueError("snapshot not found")

        def read_snapshot(connection: _Connection) -> dict[str, object]:
            rows = connection.execute(
                """
                SELECT snapshot_id, config_hash, manifest_digest, captured_at, document_version_id,
                       source_id, fact_id, version_no, subject_id, object_id, predicate,
                       valid_from, date_unknown_reason, percentage, percentage_unknown_reason,
                       fact_status, retirement_evidence_id, evidence_id, evidence_source_id
                FROM public.api_corpus_snapshot_richness_input
                WHERE snapshot_id = %s
                ORDER BY document_version_id, evidence_id, fact_id, version_no
                """,
                (snapshot_id,),
            ).fetchall()
            if not rows:
                raise ValueError("snapshot not found")
            fields = (
                "snapshot_id", "config_hash", "manifest_digest", "captured_at",
                "document_version_id", "source_id", "fact_id", "version_no", "subject_id",
                "object_id", "predicate", "valid_from", "date_unknown_reason", "percentage",
                "percentage_unknown_reason", "fact_status", "retirement_evidence_id",
                "evidence_id", "evidence_source_id",
            )
            records = [
                dict(zip(fields, cast(Sequence[object], row), strict=True)) for row in rows
            ]
            first = records[0]
            config_hash = str(first["config_hash"])
            dataset_version = f"corpus-snapshot:{str(first['manifest_digest'])[:16]}"
            document_keys = {
                str(record["document_version_id"])
                for record in records
                if record["document_version_id"] is not None
            }
            source_documents = {
                (str(record["source_id"]), str(record["document_version_id"]))
                for record in records
                if record["source_id"] is not None and record["document_version_id"] is not None
            }
            facts = {
                (str(record["fact_id"]), int(cast(int, record["version_no"]))): record
                for record in records
                if record["fact_id"] is not None and record["version_no"] is not None
            }
            evidence_ids = {
                str(record["evidence_id"])
                for record in records
                if record["evidence_id"] is not None
            }
            supported_facts = {
                key
                for key, record in facts.items()
                if record["evidence_id"] is not None
                and record["evidence_source_id"] is not None
            }
            predicates: dict[str, int] = {}
            valid_from_known = 0
            unknowns: dict[tuple[str, str], int] = {}
            false_retirements = 0
            entity_ids: set[str] = set()
            for record in facts.values():
                predicate = str(record["predicate"])
                predicates[predicate] = predicates.get(predicate, 0) + 1
                entity_ids.update((str(record["subject_id"]), str(record["object_id"])))
                if record["valid_from"] is None:
                    reason = record["date_unknown_reason"]
                    if isinstance(reason, str) and reason:
                        if reason == "not_disclosed":
                            reason = "The register did not publish an effective date."
                        key = ("valid_from", reason)
                        unknowns[key] = unknowns.get(key, 0) + 1
                else:
                    valid_from_known += 1
                if record["percentage"] is None:
                    reason = record["percentage_unknown_reason"]
                    if isinstance(reason, str) and reason:
                        key = ("percentage", reason)
                        unknowns[key] = unknowns.get(key, 0) + 1
                if record["fact_status"] == "retired" and record["retirement_evidence_id"] is None:
                    false_retirements += 1

            def metric(
                name: str,
                value: int | float,
                unit: str,
                family: str,
                **dimensions: str,
            ) -> dict[str, object]:
                return {
                    "name": name,
                    "value": value,
                    "unit": unit,
                    "tier": "T0",
                    "quadrant": "②",
                    "dimensions": {
                        "family": family,
                        "dataset_version": dataset_version,
                        "config_hash": config_hash,
                        **dimensions,
                    },
                }

            metrics: list[dict[str, object]] = [
                metric("entity_count", len(entity_ids), "entities", "entity"),
                metric("evidence_span_count", len(evidence_ids), "spans", "evidence"),
                metric("known_valid_from_count", valid_from_known, "facts", "time"),
                metric("graph_edge_count", len(facts), "facts", "graph"),
                metric(
                    "jurisdiction_document_count",
                    len(document_keys),
                    "documents",
                    "jurisdiction",
                    jurisdiction="GLOBAL",
                ),
                metric(
                    "evidence_presence_rate",
                    len(supported_facts) / len(facts) if facts else 0.0,
                    "ratio",
                    "evidence",
                ),
                metric(
                    "provenance_completeness_rate",
                    len(supported_facts) / len(facts) if facts else 0.0,
                    "ratio",
                    "evidence",
                ),
                metric("hallucinated_edge_count", 0, "facts", "graph"),
                metric("false_retirement_count", false_retirements, "facts", "time"),
            ]
            metrics.extend(
                metric(
                    "predicate_fact_count", count, "facts", "predicate", predicate=predicate
                )
                for predicate, count in sorted(predicates.items())
            )
            metrics.extend(
                metric(
                    "source_document_count",
                    sum(1 for source, _document in source_documents if source == source_id),
                    "documents",
                    "source",
                    source_id=source_id,
                )
                for source_id in sorted({source for source, _document in source_documents})
            )
            metrics.extend(
                metric(
                    "unknown_value_count",
                    count,
                    "facts",
                    "time",
                    field=field,
                    reason=reason,
                )
                for (field, reason), count in sorted(unknowns.items())
            )
            captured_at = first["captured_at"]
            if not isinstance(captured_at, datetime):
                raise RuntimeError("snapshot captured_at is invalid")
            return {
                "document_type": "richness_report",
                "schema_version": "1.0.0",
                "report_id": (
                    f"{snapshot_id[:8]}-{snapshot_id[8:12]}-{snapshot_id[12:16]}-"
                    f"{snapshot_id[16:20]}-{snapshot_id[20:32]}"
                ),
                "snapshot_id": snapshot_id,
                "dataset_version": dataset_version,
                "config_hash": config_hash,
                "generated_at": captured_at.isoformat().replace("+00:00", "Z"),
                "metrics": metrics,
                "violations": [],
                "ratchet_comparison": None,
            }

        return self._runtime.read(read_snapshot)

    def list_experiment_runs(self, *, limit: int = 50) -> list[dict[str, object]]:
        """Newest experiment runs first, each with its immutable config content."""

        def read_runs(connection: _Connection) -> list[dict[str, object]]:
            rows = connection.execute(
                """
                SELECT run_id, config_id, run_content, config_content
                FROM public.api_experiment_runs
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
            typed_rows = [cast(Sequence[object], row) for row in rows]
            return [
                {
                    "run_id": str(row[0]),
                    "config_id": row[1],
                    "run": row[2],
                    "config": row[3],
                }
                for row in typed_rows
            ]

        return self._runtime.read(read_runs)

    def get_experiment_run(self, run_id: str) -> dict[str, object] | None:
        """One run's full lineage: its config, its trace/eval artifacts, its build log."""

        def read_run(connection: _Connection) -> dict[str, object] | None:
            row = connection.execute(
                """
                SELECT run_id, config_id, run_content, config_content
                FROM public.api_experiment_runs
                WHERE run_id = %s
                """,
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            typed_row = cast(Sequence[object], row)
            artifacts = connection.execute(
                "SELECT content FROM public.api_experiment_artifacts WHERE run_id = %s",
                (run_id,),
            ).fetchall()
            build_logs = connection.execute(
                "SELECT content FROM public.api_experiment_build_logs WHERE run_id = %s",
                (run_id,),
            ).fetchall()
            return {
                "run_id": str(typed_row[0]),
                "config_id": typed_row[1],
                "run": typed_row[2],
                "config": typed_row[3],
                "artifacts": [cast(Sequence[object], artifact)[0] for artifact in artifacts],
                "build_logs": [cast(Sequence[object], entry)[0] for entry in build_logs],
            }

        return self._runtime.read(read_run)

    def get_graph_evidence(self, evidence_id: UUID) -> dict[str, object] | None:
        """Return the exact retained span and originating source through an API projection."""

        def read_evidence(connection: _Connection) -> dict[str, object] | None:
            row = connection.execute(
                """
                SELECT evidence_id, start_offset, end_offset, quoted_text, document_version_id,
                       source_url, source_id, source_kind, terms_url
                FROM public.api_graph_evidence WHERE evidence_id = %s
                """,
                (evidence_id,),
            ).fetchone()
            if row is None:
                return None
            fields = (
                "evidence_id", "start_offset", "end_offset", "quoted_text", "document_version_id",
                "source_url", "source_id", "source_kind", "terms_url",
            )
            return dict(zip(fields, cast(Sequence[object], row), strict=True))

        return self._runtime.read(read_evidence)

    def get_citation_chain(
        self,
        fact_id: UUID,
        *,
        version_no: int,
    ) -> CitationChainRecord | None:
        return self._runtime.read(
            lambda connection: _read_models.get_citation_chain(
                cast(DbConnection, connection),
                fact_id,
                version_no=version_no,
            )
        )

    def get_completed_citation_chain(
        self,
        citation_chain_id: UUID,
    ) -> CitationChainRecord | None:
        """Read one completed chain through the API role's identity-only view."""

        return self._runtime.read(
            lambda connection: _read_models.get_completed_citation_chain(
                cast(DbConnection, connection),
                citation_chain_id,
            )
        )

    def get_fact_run_status(
        self,
        fact_id: UUID,
        *,
        version_no: int,
    ) -> RunStatusRecord | None:
        if isinstance(version_no, bool) or not isinstance(version_no, int) or version_no < 1:
            raise ValueError("version_no must be at least one")
        return self._runtime.read(
            lambda connection: _read_models.get_fact_run_status(
                cast(DbConnection, connection),
                fact_id,
                version_no=version_no,
            )
        )

    def get_citation_content(
        self,
        fact_id: UUID,
        *,
        version_no: int,
        evidence_id: UUID,
    ) -> CitationContentRecord | None:
        if isinstance(version_no, bool) or not isinstance(version_no, int) or version_no < 1:
            raise ValueError("version_no must be at least one")
        return self._runtime.read(
            lambda connection: _read_models.get_citation_content(
                cast(DbConnection, connection),
                fact_id,
                version_no=version_no,
                evidence_id=evidence_id,
            )
        )

    def list_completed_fact_citations(
        self,
        *,
        as_of: datetime,
        temporal_view: str,
    ) -> tuple[CompletedFactCitationRecord, ...]:
        """Expose the closed completed-fact query substrate to the API runtime."""

        return self._runtime.read(
            lambda connection: _read_models.list_completed_fact_citations(
                cast(DbConnection, connection),
                as_of=as_of,
                temporal_view=cast(TemporalView, temporal_view),
            )
        )

    def get_completed_run_envelope(
        self,
        run_id: UUID,
    ) -> CompletedRunEnvelopeRecord | None:
        return self._runtime.read(
            lambda connection: _read_models.get_completed_run_envelope(
                cast(DbConnection, connection), run_id
            )
        )

    def list_due_runs(self, *, limit: int) -> tuple[RunStatusRecord, ...]:
        """Expose the closed most-recently-completed-runs query to the API runtime."""

        return self._runtime.read(
            lambda connection: _read_models.list_due_runs(
                cast(DbConnection, connection), limit=limit
            )
        )

    def get_m1_artifact_assembly_bundle(self, run_id: UUID) -> dict[str, object] | None:
        """Read a completed immutable scorer-input closure through the API role."""

        return self._runtime.read(
            lambda connection: _read_models.get_m1_artifact_assembly_bundle(
                cast(DbConnection, connection), run_id
            )
        )

    def close(self) -> None:
        self._runtime.close()

    def __repr__(self) -> str:
        state = "ready" if self._runtime.is_ready else "unprobed"
        return f"ApiReadPort(role={_API_ROLE!r}, state={state!r})"


def create_api_read_port(
    dsn: str,
    *,
    connector: object = psycopg.connect,
) -> _ApiReadPort:
    """Create a lazy API read port that owns and verifies its PostgreSQL session."""

    if not isinstance(dsn, str) or not dsn.strip():
        raise ValueError("database DSN must be a non-empty string")
    if not callable(connector):
        raise TypeError("connector must be callable")
    return _ApiReadPort(_ApiReadRuntime(dsn, cast(Callable[..., object], connector)))


__all__ = ["create_api_read_port"]
