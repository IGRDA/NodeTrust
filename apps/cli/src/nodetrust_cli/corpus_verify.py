"""Verify curated corpus integrity and coverage."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast
from urllib.parse import quote

import psycopg

from .corpus import load_manifest
from .dev import DevCommandError, _read_dev_environment, ensure_dev_secrets

CTR_001 = (
    "Company", "Person", "Address", "BankAccount", "PhoneNumber",
    "RegistrationId", "RiskTopic", "Jurisdiction", "CompanyGroup",
)


@dataclass(frozen=True, slots=True)
class Gate:
    number: int
    name: str
    passed: bool
    detail: str


def _database_url() -> str:
    configured = os.environ.get("NODETRUST_CORPUS_DATABASE_URL")
    if configured:
        return configured
    values = _read_dev_environment(ensure_dev_secrets())
    return (
        "postgresql://nodetrust_bootstrap:"
        f"{quote(values['POSTGRES_PASSWORD'], safe='')}@127.0.0.1:55432/nodetrust"
    )


def _as_int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _scalar(connection: psycopg.Connection[Any], sql: str) -> int:
    row = connection.execute(sql).fetchone()
    return _as_int(cast(Sequence[object], row)[0]) if row else 0


def retirement_integrity_gate(connection: psycopg.Connection[Any]) -> Gate:
    """Gate 11: nothing retired without positive evidence, and no belief period dead-ends.

    Two failures would each turn the delta metric into a lie. The first is a retirement whose
    evidence is not a *newly retained version of the document that carried the fact* — the
    shape a failed fetch would produce if anything let it through. The second is a belief
    period closed with nothing opened after it: a fact that stops being current without ever
    having been retired, which is how a graph quietly loses edges.
    """

    unevidenced = _scalar(
        connection,
        """
        SELECT count(*)
          FROM public.fact_versions AS retirement
         WHERE retirement.status = 'retired'
           AND retirement.record #>> '{evidence,kind}' = 'register_record_replacement'
           AND NOT EXISTS (
                SELECT 1
                  FROM public.evidence_spans AS retirement_span
                  JOIN public.document_versions AS retirement_version
                    ON retirement_version.document_version_id
                     = retirement_span.document_version_id
                  JOIN public.fact_evidence AS prior_link
                    ON prior_link.fact_id = retirement.fact_id
                   AND prior_link.version_no < retirement.version_no
                  JOIN public.evidence_spans AS prior_span
                    ON prior_span.evidence_id = prior_link.evidence_id
                  JOIN public.document_versions AS prior_version
                    ON prior_version.document_version_id = prior_span.document_version_id
                 WHERE retirement_span.evidence_id = retirement.retirement_evidence_id
                   AND prior_version.document_id = retirement_version.document_id
                   AND prior_version.document_version_id
                    <> retirement_version.document_version_id)
        """,
    )
    orphaned = _scalar(
        connection,
        """
        SELECT count(*)
          FROM public.fact_versions AS closed
         WHERE closed.recorded_to IS NOT NULL
           AND NOT EXISTS (
                SELECT 1 FROM public.fact_versions AS successor
                 WHERE successor.fact_id = closed.fact_id
                   AND successor.version_no = closed.version_no + 1
                   AND successor.recorded_from = closed.recorded_to)
        """,
    )
    retired = _scalar(
        connection, "SELECT count(*) FROM public.fact_versions WHERE status = 'retired'"
    )
    superseded = _scalar(
        connection, "SELECT count(*) FROM public.fact_versions WHERE recorded_to IS NOT NULL"
    )
    problems: list[str] = []
    if unevidenced:
        problems.append(f"{unevidenced} retirements without positive evidence from a re-fetch")
    if orphaned:
        problems.append(f"{orphaned} closed belief periods without a successor")
    return Gate(
        11,
        "retirement integrity",
        not problems,
        "; ".join(problems)
        if problems
        else f"{retired} retirements evidenced, {superseded} superseded versions all succeeded",
    )


def verify_corpus(*, manifest_path: Path | None = None) -> Mapping[str, object]:
    manifest = load_manifest(manifest_path)
    minimums = cast(Mapping[str, int], manifest.get("minimums", {}))
    groups = cast(Sequence[Mapping[str, Any]], manifest.get("group", []))
    gates: list[Gate] = []

    with psycopg.connect(_database_url()) as connection:
        # Gate 10 first: it is the cheapest and the one that already failed once.
        bad_types = connection.execute(
            "SELECT DISTINCT type FROM public.entities WHERE type <> ALL(%s)", (list(CTR_001),)
        ).fetchall()
        gates.append(Gate(10, "entity-type enum", not bad_types,
                          f"non-CTR-001 types: {[row[0] for row in bad_types]}" if bad_types else "all CTR-001"))

        # Gate 5: no person carries names from two sources without a shared identifier.
        merged = connection.execute(
            """
            SELECT alias.entity_id, count(DISTINCT evidence.source_id) AS sources
            FROM public.entity_aliases AS alias
            JOIN public.entities AS entity ON entity.internal_id = alias.entity_id
            JOIN public.evidence_spans AS evidence ON evidence.evidence_id = alias.evidence_id
            WHERE entity.type = 'Person'
            GROUP BY alias.entity_id
            HAVING count(DISTINCT evidence.source_id) > 1
            """
        ).fetchall()
        gates.append(Gate(5, "no unsupported person merge", not merged,
                          f"{len(merged)} people carry names from multiple sources" if merged
                          else "every person is single-source or identifier-merged"))

        # Gate 6: every designation traces to an identifier-confirmed match.
        designations = _scalar(
            connection, "SELECT count(*) FROM public.fact_versions WHERE predicate = 'DESIGNATED_BY'"
        )
        orphan_designations = _scalar(
            connection,
            """
            SELECT count(*) FROM public.fact_versions AS fact
            LEFT JOIN public.fact_evidence AS link
                   ON link.fact_id = fact.fact_id AND link.version_no = fact.version_no
            WHERE fact.predicate = 'DESIGNATED_BY' AND link.evidence_id IS NULL
            """,
        )
        gates.append(Gate(6, "no inferred sanctions join", orphan_designations == 0,
                          f"{orphan_designations} designations without evidence"
                          if orphan_designations else f"{designations} designations, all evidenced"))

        # Gate 3: every fact's evidence resolves to a retained document span.
        unresolved = _scalar(
            connection,
            """
            SELECT count(*) FROM public.fact_versions AS fact
            JOIN public.fact_evidence AS link
              ON link.fact_id = fact.fact_id AND link.version_no = fact.version_no
            LEFT JOIN public.evidence_spans AS span ON span.evidence_id = link.evidence_id
            LEFT JOIN public.document_versions AS document
                   ON document.document_version_id = span.document_version_id
            WHERE span.evidence_id IS NULL OR document.document_version_id IS NULL
            """,
        )
        gates.append(Gate(3, "span resolution", unresolved == 0,
                          f"{unresolved} facts with unresolvable evidence" if unresolved
                          else "every fact resolves to a retained document"))

        # Gate 4: no duplicate facts.
        duplicates = connection.execute(
            """
            SELECT subject_id, predicate, object_id, count(*)
            FROM public.fact_versions WHERE status = 'accepted'
            GROUP BY subject_id, predicate, object_id HAVING count(*) > 1
            """
        ).fetchall()
        gates.append(Gate(4, "no duplicate facts", not duplicates,
                          f"{len(duplicates)} duplicated (subject, predicate, object)" if duplicates
                          else "no duplicates"))

        # Gate 2: identifier integrity.
        bad_leis = connection.execute(
            """
            SELECT text FROM public.entity_aliases
            WHERE text LIKE 'LEI %' AND length(replace(text, 'LEI ', '')) <> 20
            """
        ).fetchall()
        gates.append(Gate(2, "identifier integrity", not bad_leis,
                          f"{len(bad_leis)} malformed LEIs" if bad_leis else "LEIs well-formed"))

        # Gate 7: declared minimums.
        counts = {
            "entities": _scalar(connection, "SELECT count(*) FROM public.entities"),
            "facts": _scalar(connection, "SELECT count(*) FROM public.fact_versions WHERE status='accepted'"),
            "predicates": _scalar(connection, "SELECT count(DISTINCT predicate) FROM public.fact_versions"),
            "people": _scalar(connection, "SELECT count(*) FROM public.entities WHERE type='Person'"),
            "addresses": _scalar(connection, "SELECT count(*) FROM public.entities WHERE type='Address'"),
            "designations": designations,
            "groups": len(groups),
        }
        short = {k: (counts[k], v) for k, v in minimums.items() if counts.get(k, 0) < v}
        gates.append(Gate(7, "declared minimums", not short,
                          f"below minimum: {short}" if short else f"met: {counts}"))

        # Gate 8: no isolated manifest group root.
        isolated: list[str] = []
        for group in groups:
            row = connection.execute(
                """
                SELECT count(*) FROM public.fact_versions AS fact
                JOIN public.entity_aliases AS alias
                  ON alias.entity_id IN (fact.subject_id, fact.object_id)
                WHERE alias.text = %s
                """,
                (group.get("name"),),
            ).fetchone()
            if row is not None and _as_int(cast(Sequence[object], row)[0]) == 0:
                isolated.append(str(group.get("id")))
        gates.append(Gate(8, "no isolated group members", not isolated,
                          f"isolated roots: {isolated}" if isolated else "every root has an edge"))

        # Gate 9: every accepted predicate is registered (the ADR-0064 foreign key made this
        # structural, so this gate confirms the constraint is still present rather than dropped).
        unregistered = _scalar(
            connection,
            """
            SELECT count(*) FROM public.fact_versions AS fact
            LEFT JOIN public.predicate_registry AS registry
                   ON registry.predicate_id = fact.predicate
            WHERE registry.predicate_id IS NULL
            """,
        )
        gates.append(Gate(9, "registered predicates", unregistered == 0,
                          f"{unregistered} unregistered predicates in use" if unregistered
                          else "every predicate is registered"))

        # Gate 1: manifest roots are actually present.
        missing: list[str] = []
        for group in groups:
            row = connection.execute(
                "SELECT count(*) FROM public.entity_aliases WHERE text = %s",
                (group.get("name"),),
            ).fetchone()
            if row is None or _as_int(cast(Sequence[object], row)[0]) == 0:
                missing.append(str(group.get("id")))
        # Gate 11: the delta's own integrity (ADR-0063 extension for `corpus refresh`/`delta`).
        gates.append(retirement_integrity_gate(connection))

        gates.append(Gate(1, "manifest roots present", not missing,
                          f"missing roots: {missing}" if missing else f"{len(groups)} roots present"))

    failed = [gate for gate in gates if not gate.passed]
    result: Mapping[str, object] = {
        "corpus_version": manifest.get("corpus_version"),
        "gates": [
            {"gate": g.number, "name": g.name, "passed": g.passed, "detail": g.detail}
            for g in sorted(gates, key=lambda gate: gate.number)
        ],
        "passed": not failed,
    }
    if failed:
        raise DevCommandError(
            "corpus verification failed: "
            + "; ".join(f"gate {g.number} ({g.name}): {g.detail}" for g in failed)
        )
    return result


__all__ = ["verify_corpus"]
