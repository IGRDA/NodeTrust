"""`nodetrust corpus refresh` and `nodetrust corpus delta` — the second point in time.

A corpus captured once can say what is true. Saying *what changed today, and why* needs a
second observation of the same documents and an honest account of the difference between
them. DOM-003 names three different things that a naive diff renders identically:

* **effective** — the register publishes something different. The world moved.
* **discovery** — the document is newly available to us. We only just looked.
* **interpretation** — the bytes are the same and our extractor reads them differently.

Only the first is a change in the world, and only the first may retire a belief. The three are
kept apart here by extracting three times: what the database currently accepts, what the
*retained* bytes yield under today's extractor, and what the *refreshed* bytes yield under the
same extractor. The retained re-extraction is the control — anything it explains is ours, not
the register's.

`refresh` observes and retains; it never touches a fact. `delta` classifies and commits through
`commit_corpus_batch` (creations) and `commit_corpus_delta` (supersessions and retirements).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import psycopg
from psycopg.types.json import Jsonb

from .corpus import (
    EDGAR_SOURCE,
    GLEIF_SOURCE,
    CorpusBatch,
    CorpusFetcher,
    FetchFailure,
    build_corpus_batch,
    cache_fetcher,
    corpus_database_url,
    derived_uuid,
    live_fetcher,
    load_manifest,
    retained_path,
)
from .dev import DevCommandError

_CACHE = Path(
    os.environ.get(
        "NODETRUST_CORPUS_CACHE_DIR",
        Path(__file__).resolve().parents[4] / ".dev-secrets" / "corpus-cache",
    )
)
_VERSIONS = _CACHE / "versions"
_JOURNALS = _CACHE / "refresh"

# A retirement quotes the whole replacing document, because the evidence for "the register no
# longer publishes this" is the complete replacing record, not any span inside it. Beyond this
# bound we refuse to retire and raise a review instead, rather than quote something we did not
# actually read as a whole.
_RETIREMENT_QUOTE_BOUND = 200_000

# Which registers publish a *complete* statement of a subject, so that a relationship's absence
# from a successfully re-fetched record is the register positively saying it ended. DOM-003 is
# blunt that a leadership page which no longer lists someone retires nothing; the difference is
# that these documents are the register's whole current answer for that subject, not a page
# that happens to mention them.
_COMPLETE_SOURCES: Mapping[str, str] = {
    str(GLEIF_SOURCE): (
        "A GLEIF LEI record is the register's complete current statement of that LEI's Level-1 "
        "structure and Level-2 parents, so a successfully re-fetched record without a "
        "relationship is the register publishing its end."
    ),
    str(EDGAR_SOURCE): (
        "A Form 3/4/5 document enumerates every reporting owner and relationship it asserts, so "
        "a successfully re-fetched accession without one no longer asserts it."
    ),
}

_VERDICTS = ("created", "retired", "superseded", "unchanged", "interpretation_changed")


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


# Register bookkeeping that moves without the record moving. GLEIF stamps every response with
# the golden-copy publish time, so a byte digest reports all 26 root records as "changed" eight
# hours after a seed while not one fact has moved. That is a real observation about the bytes
# and it must still be retained, but it is not a change in the register's answer.
_VOLATILE_KEYS = frozenset({"meta"})


def _canonical(value: object) -> object:
    """A document's content, with the register's own volatile framing removed.

    Two things are stripped: response metadata, and the order of a JSON:API record array.
    GLEIF's `/direct-children` pages return the same LEIs in a different order between calls,
    which is the server's business and not the register's answer.
    """

    if isinstance(value, Mapping):
        return {
            key: _canonical(item)
            for key, item in sorted(value.items())
            if key not in _VOLATILE_KEYS
        }
    if isinstance(value, list):
        items = [_canonical(item) for item in value]
        if items and all(isinstance(item, Mapping) and "id" in item for item in items):
            return sorted(items, key=lambda item: json.dumps(item, sort_keys=True, default=str))
        return items
    return value


def _content_digest(payload: bytes) -> str:
    """The digest of what the document *says*, as distinct from the bytes it arrived in."""

    try:
        parsed = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _digest(payload)
    canonical = json.dumps(
        _canonical(parsed), sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class DocumentObservation:
    """One re-fetch of one manifest document, compared with what we retained."""

    name: str
    url: str
    # unchanged: byte-identical. restated: the bytes moved and the content did not.
    # changed: the register's answer moved. new: nothing was retained before. unavailable: the
    # re-fetch failed, which is never evidence about the world.
    status: str
    retained_digest: str | None
    observed_digest: str | None
    reason: str | None = None
    retained_content_digest: str | None = None
    observed_content_digest: str | None = None

    def as_json(self) -> dict[str, object]:
        return {
            "name": self.name,
            "url": self.url,
            "status": self.status,
            "retained_digest": self.retained_digest,
            "observed_digest": self.observed_digest,
            "retained_content_digest": self.retained_content_digest,
            "observed_content_digest": self.observed_content_digest,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class DeltaEntry:
    """One difference between what we believe and what the register now publishes."""

    fact_id: str
    subject_id: str
    predicate: str
    object_id: str
    classification: str  # created | retired | superseded | unchanged
    cause: str  # effective | discovery | interpretation
    operation: str  # create | retire | supersede | review | none
    reason: str
    document_id: str | None = None
    evidence_id: str | None = None

    @property
    def verdict(self) -> str:
        """The single word a reader wants: our reading moved, or the world did."""

        return "interpretation_changed" if self.cause == "interpretation" else self.classification

    def as_json(self) -> dict[str, object]:
        return {
            "fact_id": self.fact_id,
            "subject_id": self.subject_id,
            "predicate": self.predicate,
            "object_id": self.object_id,
            "classification": self.classification,
            "cause": self.cause,
            "verdict": self.verdict,
            "operation": self.operation,
            "reason": self.reason,
            "document_id": self.document_id,
            "evidence_id": self.evidence_id,
        }


class _VersionStore:
    """Content-addressed retention of every observed version, keyed the way blobs already are."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = root or _VERSIONS

    def put(self, payload: bytes) -> str:
        digest = _digest(payload)
        self._root.mkdir(parents=True, exist_ok=True)
        target = self._root / digest
        if not target.is_file():
            target.write_bytes(payload)
            target.chmod(0o600)
        return digest

    def get(self, digest: str) -> bytes | None:
        target = self._root / digest
        return target.read_bytes() if target.is_file() else None


class _RefreshFetcher:
    """Re-fetch every manifest document and record how each response compares with the retained one.

    On failure the traversal continues on the retained bytes. That is deliberate: a GLEIF root
    that 503s must not silently drop its children from the inventory, and returning the retained
    bytes means the batch for that document is byte-identical to what we already hold, so the
    failure can produce no new document version and therefore no delta scope. Fail closed by
    construction rather than by remembering to check.
    """

    def __init__(
        self,
        live: CorpusFetcher,
        *,
        store: _VersionStore | None = None,
        retained_bytes: Mapping[str, bytes] | None = None,
    ) -> None:
        self._live = live
        self._store = store or _VersionStore()
        self._retained_bytes = retained_bytes
        self.observations: dict[str, DocumentObservation] = {}

    def _retained(self, name: str) -> bytes | None:
        if self._retained_bytes is not None:
            return self._retained_bytes.get(name)
        target = retained_path(name)
        return target.read_bytes() if target.is_file() else None

    def __call__(self, name: str, url: str, accept: str) -> bytes:
        retained = self._retained(name)
        retained_digest: str | None = None
        retained_content: str | None = None
        if retained is not None:
            retained_digest = self._store.put(retained)
            retained_content = _content_digest(retained)
        try:
            payload = self._live(name, url, accept)
        except (FetchFailure, OSError, ValueError) as error:
            self.observations[name] = DocumentObservation(
                name, url, "unavailable", retained_digest, None, str(error), retained_content, None
            )
            if retained is None:
                raise
            return retained
        digest = self._store.put(payload)
        content = _content_digest(payload)
        if retained_digest is None:
            status = "new"
        elif digest == retained_digest:
            status = "unchanged"
        elif content == retained_content:
            status = "restated"
        else:
            status = "changed"
        self.observations[name] = DocumentObservation(
            name, url, status, retained_digest, digest, None, retained_content, content
        )
        return payload


def _observation_sort_key(observation: DocumentObservation) -> tuple[int, str]:
    order = {"changed": 0, "new": 1, "unavailable": 2, "restated": 3, "unchanged": 4}
    return (order.get(observation.status, 4), observation.name)


def refresh_corpus(
    *,
    manifest: Mapping[str, Any] | None = None,
    manifest_path: Path | None = None,
    fetch: CorpusFetcher | None = None,
    commit: bool = True,
    now: str | None = None,
    journal_root: Path | None = None,
    retained_bytes: Mapping[str, bytes] | None = None,
    store: _VersionStore | None = None,
) -> Mapping[str, object]:
    """Re-fetch every manifest document and report how each compares with what we retained.

    Refresh is an observation. It retains a new `document_version` for a changed document — so
    that both points in time exist as citable evidence — and writes no fact.
    """

    declared = manifest if manifest is not None else load_manifest(manifest_path)
    refresher = _RefreshFetcher(
        fetch or live_fetcher(), store=store, retained_bytes=retained_bytes
    )
    batch, counts = build_corpus_batch(declared, fetch=refresher)
    observations = tuple(sorted(refresher.observations.values(), key=_observation_sort_key))
    refreshed_at = now or _now()

    committed: Mapping[str, object] | None = None
    snapshot: Mapping[str, object] | None = None
    if commit:
        committed = _commit_documents(batch)
        snapshot = _close_snapshot(
            batch=batch,
            observations=observations,
            manifest=declared,
            refreshed_at=refreshed_at,
            store=refresher._store,
        )
    journal = _write_journal(
        refreshed_at, declared, observations, root=journal_root or _JOURNALS
    )

    tally: dict[str, int] = {
        status: 0
        for status in ("unchanged", "restated", "changed", "new", "unavailable")
    }
    for observation in observations:
        tally[observation.status] = tally.get(observation.status, 0) + 1
    return {
        "corpus_version": declared.get("corpus_version"),
        "refreshed_at": refreshed_at,
        "counts": tally,
        "traversal": counts,
        "changed": [
            observation.name for observation in observations if observation.status == "changed"
        ],
        "restated": [
            observation.name for observation in observations if observation.status == "restated"
        ],
        "unavailable": [
            observation.name for observation in observations if observation.status == "unavailable"
        ],
        "observations": [observation.as_json() for observation in observations],
        "journal": str(journal),
        "retained_documents": dict(committed) if committed is not None else None,
        "snapshot": dict(snapshot) if snapshot is not None else None,
    }


def _commit_documents(batch: CorpusBatch) -> Mapping[str, object]:
    """Retain the observed document versions and nothing else."""

    payload = batch.payload()
    return _commit_corpus(
        {
            "sources": payload["sources"],
            "documents": payload["documents"],
            "entities": [],
            "evidence": [],
            "aliases": [],
            "facts": [],
        }
    )


def _write_journal(
    refreshed_at: str,
    manifest: Mapping[str, Any],
    observations: Sequence[DocumentObservation],
    *,
    root: Path,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    stamp = re.sub(r"[^0-9A-Za-z]", "", refreshed_at)
    target = root / f"{stamp}.json"
    target.write_text(
        json.dumps(
            {
                "refreshed_at": refreshed_at,
                "corpus_version": manifest.get("corpus_version"),
                "observations": [observation.as_json() for observation in observations],
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return target


def read_journals(*, since: str, root: Path | None = None) -> dict[str, DocumentObservation]:
    """The most recent observation of each document at or after `since`."""

    directory = root or _JOURNALS
    if not directory.is_dir():
        return {}
    latest: dict[str, tuple[str, DocumentObservation]] = {}
    for path in sorted(directory.glob("*.json")):
        try:
            payload = cast(Mapping[str, Any], json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as error:
            raise DevCommandError(f"refresh journal {path} is unreadable: {error}") from error
        refreshed_at = str(payload.get("refreshed_at", ""))
        if refreshed_at < since:
            continue
        for row in cast(Sequence[Mapping[str, Any]], payload.get("observations", [])):
            observation = DocumentObservation(
                name=str(row["name"]),
                url=str(row["url"]),
                status=str(row["status"]),
                retained_digest=cast("str | None", row.get("retained_digest")),
                observed_digest=cast("str | None", row.get("observed_digest")),
                reason=cast("str | None", row.get("reason")),
                retained_content_digest=cast("str | None", row.get("retained_content_digest")),
                observed_content_digest=cast("str | None", row.get("observed_content_digest")),
            )
            previous = latest.get(observation.name)
            if previous is None or previous[0] <= refreshed_at:
                latest[observation.name] = (refreshed_at, observation)
    return {name: observation for name, (_, observation) in latest.items()}


def scope_document_ids(
    batches: Iterable[CorpusBatch], *, changed_digests: frozenset[str]
) -> frozenset[str]:
    """Every document identity carried by the bytes that changed."""

    scoped: set[str] = set()
    for batch in batches:
        for document in batch.documents.values():
            if str(document["sha256"]) in changed_digests:
                scoped.add(str(document["document_id"]))
    return frozenset(scoped)


def facts_in_scope(
    batch: CorpusBatch, document_ids: frozenset[str]
) -> dict[str, dict[str, object]]:
    """The prepared facts this batch derives from the in-scope documents."""

    versions = {
        version_id
        for version_id, document in batch.documents.items()
        if str(document["document_id"]) in document_ids
    }
    scoped: dict[str, dict[str, object]] = {}
    for fact_id, fact in batch.facts.items():
        span = batch.evidence.get(str(fact["evidence_id"]))
        if span is None:
            continue
        version_id = str(span["document_version_id"])
        if version_id not in versions:
            continue
        scoped[fact_id] = {
            **fact,
            "document_version_id": version_id,
            "document_id": str(batch.documents[version_id]["document_id"]),
        }
    return scoped


def _comparable(fact: Mapping[str, object]) -> tuple[object, ...]:
    """The value of a fact, independent of which document version evidences it."""

    valid_from = fact.get("valid_from")
    percentage = fact.get("percentage")
    qualifiers = fact.get("qualifiers") or {}
    return (
        str(valid_from) if valid_from is not None else None,
        str(percentage) if percentage is not None else None,
        json.dumps(qualifiers, sort_keys=True, default=str),
        str(fact.get("policy_version") or ""),
        str(fact.get("extractor_version") or ""),
    )


def classify_delta(
    *,
    accepted: Mapping[str, Mapping[str, object]],
    retained: Mapping[str, Mapping[str, object]],
    refreshed: Mapping[str, Mapping[str, object]],
    discovered_documents: frozenset[str] = frozenset(),
) -> tuple[DeltaEntry, ...]:
    """Classify every difference, and attribute each one to the world or to ourselves.

    `retained` is the control: today's extractor run over yesterday's bytes. Anything the
    control already explains is our reading moving, not the register's. Without it every
    extractor improvement would read as a wave of creations and retirements, and the delta
    metric that carries T1 would count our own churn as change in the world.
    """

    entries: list[DeltaEntry] = []
    for fact_id in sorted(set(accepted) | set(refreshed)):
        belief = accepted.get(fact_id)
        current = refreshed.get(fact_id)
        control = retained.get(fact_id)
        anchor = current or belief
        assert anchor is not None
        document_id = cast("str | None", anchor.get("document_id"))
        evidence_id = cast("str | None", current.get("evidence_id")) if current else None

        triple = (str(anchor["subject_id"]), str(anchor["predicate"]), str(anchor["object_id"]))

        def entry(classification: str, cause: str, operation: str, reason: str) -> DeltaEntry:
            return DeltaEntry(
                fact_id=fact_id,
                subject_id=triple[0],
                predicate=triple[1],
                object_id=triple[2],
                classification=classification,
                cause=cause,
                operation=operation,
                reason=reason,
                document_id=document_id,
                evidence_id=evidence_id,
            )

        if belief is not None and current is not None:
            if _comparable(belief) == _comparable(current):
                entries.append(
                    entry("unchanged", "none", "none", "the register still publishes this fact")
                )
                continue
            if control is not None and _comparable(control) == _comparable(current):
                entries.append(
                    entry(
                        "superseded",
                        "interpretation",
                        "supersede",
                        "today's extractor reads the retained bytes this way too, so the "
                        "difference is ours and not the register's",
                    )
                )
                continue
            entries.append(
                entry(
                    "superseded",
                    "effective",
                    "supersede",
                    "the register republished this relationship with different attributes",
                )
            )
            continue

        if belief is not None:
            if control is None:
                entries.append(
                    entry(
                        "retired",
                        "interpretation",
                        "review",
                        "today's extractor does not derive this fact from the retained bytes "
                        "either, so its absence is our reading changing and cannot retire a "
                        "belief",
                    )
                )
                continue
            entries.append(
                entry(
                    "retired",
                    "effective",
                    "retire",
                    "the retained document published this relationship and the successfully "
                    "re-fetched document does not",
                )
            )
            continue

        if document_id is not None and document_id in discovered_documents:
            entries.append(
                entry(
                    "created",
                    "discovery",
                    "create",
                    "this document had no retained version; we are only now able to read it",
                )
            )
            continue
        if control is not None:
            entries.append(
                entry(
                    "created",
                    "interpretation",
                    "create",
                    "today's extractor derives this fact from the retained bytes as well, so we "
                    "read the same document differently rather than the register changing",
                )
            )
            continue
        entries.append(
            entry(
                "created",
                "effective",
                "create",
                "the re-fetched document publishes a relationship the retained one did not",
            )
        )
    return tuple(entries)


def _retirement_evidence(
    refreshed_batch: CorpusBatch, *, document_id: str, payload: bytes
) -> dict[str, object] | None:
    """The whole replacing record, as one citable span.

    A relationship that ended leaves no span of its own behind. What we can cite honestly is
    the register's complete replacing answer, so the span is the document in full and the quote
    is the document in full — never a convenient fragment standing in for bytes we did not read.
    """

    version = next(
        (
            document
            for document in refreshed_batch.documents.values()
            if str(document["document_id"]) == document_id
        ),
        None,
    )
    if version is None or not payload or len(payload) > _RETIREMENT_QUOTE_BOUND:
        return None
    if str(version["source_id"]) not in _COMPLETE_SOURCES:
        return None
    version_id = str(version["document_version_id"])
    return {
        "evidence_id": derived_uuid("evidence", f"corpus-retirement:{version_id}"),
        "document_version_id": version_id,
        "source_id": str(version["source_id"]),
        "start": 0,
        "end": len(payload),
        "quoted_text": payload.decode("utf-8", errors="replace"),
        "script": "Latn",
        "language": None,
        "independence_group": f"corpus-refresh:{document_id}",
        "method": "corpus-refresh-v1",
        "kind": "register_record_replacement",
    }


def build_delta_payloads(
    entries: Sequence[DeltaEntry],
    *,
    refreshed_batch: CorpusBatch,
    document_bytes: Mapping[str, bytes],
    recorded_from: str,
    scope: frozenset[str] | None = None,
) -> tuple[dict[str, object], dict[str, object]]:
    """Turn a classification into the two commit-door payloads it implies.

    Creations go through the seeding door as version 1. Supersessions and retirements go
    through `commit_corpus_delta`, which closes the prior belief period rather than editing it.
    An entry whose operation is `review` writes an observation of absence and nothing else.
    """

    scoped = scope or frozenset(
        entry.document_id for entry in entries if entry.document_id is not None
    )
    versions = {
        version_id
        for version_id, document in refreshed_batch.documents.items()
        if str(document["document_id"]) in scoped
    }
    evidence = [
        dict(span)
        for span in refreshed_batch.evidence.values()
        if str(span["document_version_id"]) in versions
    ]
    evidence_ids = {str(span["evidence_id"]) for span in evidence}
    aliases = [
        dict(alias)
        for alias in refreshed_batch.aliases.values()
        if str(alias["evidence_id"]) in evidence_ids
    ]

    created: list[dict[str, object]] = []
    supersede: list[dict[str, object]] = []
    retire: list[dict[str, object]] = []
    absence: list[dict[str, object]] = []

    for entry in entries:
        if entry.operation == "none":
            continue
        if entry.operation == "create":
            fact = refreshed_batch.facts.get(entry.fact_id)
            if fact is not None:
                created.append({**fact, "delta_cause": entry.cause})
            continue
        if entry.operation == "supersede":
            fact = refreshed_batch.facts.get(entry.fact_id)
            if fact is None or entry.evidence_id is None:
                continue
            digest = hashlib.sha256(
                json.dumps(_comparable(fact), sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()
            supersede.append(
                {
                    "fact_id": entry.fact_id,
                    "delta_key": derived_uuid(
                        "corpus-delta", f"{entry.fact_id}:{entry.document_id}:{digest}"
                    ),
                    "evidence_id": entry.evidence_id,
                    "cause": entry.cause,
                    "valid_from": fact.get("valid_from"),
                    "percentage": fact.get("percentage"),
                    "percentage_unknown_reason": fact.get("percentage_unknown_reason"),
                    "qualifiers": fact.get("qualifiers") or {},
                    "policy_version": fact.get("policy_version"),
                    "extractor_version": fact.get("extractor_version"),
                    "reason": entry.reason,
                }
            )
            continue

        # Everything left is an absence: either a justified retirement or a review.
        if entry.document_id is None:
            continue
        span = _retirement_evidence(
            refreshed_batch,
            document_id=entry.document_id,
            payload=document_bytes.get(entry.document_id, b""),
        )
        if span is None:
            continue
        coverage = _COMPLETE_SOURCES[str(span["source_id"])]
        version_id = str(span["document_version_id"])
        absence.append(
            {
                "observation_id": derived_uuid(
                    "absence-observation", f"{entry.fact_id}:{version_id}"
                ),
                "prior_fact_id": entry.fact_id,
                "entity_id": entry.subject_id,
                "predicate": entry.predicate,
                "observed_at": recorded_from,
                "source_id": str(span["source_id"]),
                "document_version_id": version_id,
                "coverage": coverage,
                "note": entry.reason,
            }
        )
        if entry.operation != "retire":
            continue
        if span["evidence_id"] not in evidence_ids:
            evidence.append(span)
            evidence_ids.add(str(span["evidence_id"]))
        retire.append(
            {
                "fact_id": entry.fact_id,
                "evidence_id": span["evidence_id"],
                "kind": "register_record_replacement",
                "cause": entry.cause,
                "coverage": coverage,
                "note": entry.reason,
            }
        )

    payload = refreshed_batch.payload()
    corpus_payload: dict[str, object] = {
        "sources": payload["sources"],
        "documents": [
            dict(document)
            for document in refreshed_batch.documents.values()
            if str(document["document_id"]) in scoped
        ],
        "entities": [dict(item) for item in refreshed_batch.entities.values()],
        "evidence": evidence,
        "aliases": aliases,
        "facts": created,
    }
    delta_payload: dict[str, object] = {
        "recorded_from": recorded_from,
        "supersede": supersede,
        "retire": retire,
        "absence": absence,
    }
    return corpus_payload, delta_payload


def _accepted_facts(document_ids: frozenset[str]) -> dict[str, dict[str, object]]:
    """What the database currently believes about the in-scope documents."""

    if not document_ids:
        return {}
    statement = """
        SELECT DISTINCT ON (fact.fact_id)
               fact.fact_id, fact.subject_id, fact.predicate, fact.object_id,
               fact.valid_from, fact.percentage, fact.qualifiers,
               fact.policy_version, fact.extractor_version, document.document_id
          FROM public.fact_versions AS fact
          JOIN public.fact_evidence AS link
            ON link.fact_id = fact.fact_id AND link.version_no = fact.version_no
          JOIN public.evidence_spans AS span ON span.evidence_id = link.evidence_id
          JOIN public.document_versions AS document
            ON document.document_version_id = span.document_version_id
         WHERE fact.recorded_to IS NULL
           AND fact.status = 'accepted'
           AND document.document_id = ANY(%s::uuid[])
         ORDER BY fact.fact_id, fact.version_no DESC
    """
    accepted: dict[str, dict[str, object]] = {}
    try:
        with psycopg.connect(corpus_database_url()) as connection:
            for row in connection.execute(statement, (sorted(document_ids),)).fetchall():
                accepted[str(row[0])] = {
                    "fact_id": str(row[0]),
                    "subject_id": str(row[1]),
                    "predicate": str(row[2]),
                    "object_id": str(row[3]),
                    "valid_from": row[4],
                    "percentage": row[5],
                    "qualifiers": row[6] or {},
                    "policy_version": row[7],
                    "extractor_version": row[8],
                    "document_id": str(row[9]),
                }
    except psycopg.Error as error:
        raise DevCommandError(f"reading accepted corpus facts failed: {error}") from error
    return accepted


def delta_corpus(
    *,
    since: str,
    manifest_path: Path | None = None,
    commit: bool = True,
    now: str | None = None,
    journal_root: Path | None = None,
    store: _VersionStore | None = None,
    manifest: Mapping[str, Any] | None = None,
    retained_bytes: Mapping[str, bytes] | None = None,
) -> Mapping[str, object]:
    """Diff the refreshed documents against what we currently accept, and commit the difference."""

    declared = manifest if manifest is not None else load_manifest(manifest_path)
    versions = store or _VersionStore()
    observations = read_journals(since=since, root=journal_root)
    moved = {
        name: observation
        for name, observation in observations.items()
        if observation.status in ("changed", "new")
    }
    unavailable = sorted(
        name for name, observation in observations.items() if observation.status == "unavailable"
    )
    restated = sorted(
        name for name, observation in observations.items() if observation.status == "restated"
    )
    recorded_from = now or _now()
    if not moved:
        return {
            "since": since,
            "recorded_from": recorded_from,
            # Said plainly rather than dressed up: nothing moved, so there is nothing to commit.
            "note": (
                "no refreshed document said anything different from the retained one; "
                f"{len(restated)} were republished with identical content and "
                f"{len(unavailable)} could not be re-fetched"
            ),
            "documents": {
                "changed": [],
                "restated": restated,
                "unavailable": unavailable,
            },
            "counts": {verdict: 0 for verdict in _VERDICTS},
            "entries": [],
            "committed": None,
        }

    overrides: dict[str, bytes] = {}
    for name, observation in moved.items():
        digest = observation.observed_digest or ""
        payload = versions.get(digest)
        if payload is None:
            raise DevCommandError(
                f"refresh observed {name} at {digest} but the bytes were not retained; "
                "re-run `nodetrust corpus refresh` before taking a delta"
            )
        overrides[name] = payload

    cached = cache_fetcher(from_cache=True)

    def retained_fetch(name: str, url: str, accept: str) -> bytes:
        if retained_bytes is None:
            return cached(name, url, accept)
        payload = retained_bytes.get(name)
        if payload is None:
            raise FetchFailure(f"no retained bytes for {name}")
        return payload

    def refreshed_fetch(name: str, url: str, accept: str) -> bytes:
        override = overrides.get(name)
        return override if override is not None else retained_fetch(name, url, accept)

    retained_batch, _ = build_corpus_batch(declared, fetch=retained_fetch)
    refreshed_batch, _ = build_corpus_batch(declared, fetch=refreshed_fetch)

    digests = frozenset(
        {observation.observed_digest for observation in moved.values() if observation.observed_digest}
        | {observation.retained_digest for observation in moved.values() if observation.retained_digest}
    )
    scope = scope_document_ids((retained_batch, refreshed_batch), changed_digests=digests)
    discovered = frozenset(
        str(document["document_id"])
        for document in refreshed_batch.documents.values()
        if str(document["document_id"]) in scope
    ) - frozenset(
        str(document["document_id"]) for document in retained_batch.documents.values()
    )

    entries = classify_delta(
        accepted=_accepted_facts(scope),
        retained=facts_in_scope(retained_batch, scope),
        refreshed=facts_in_scope(refreshed_batch, scope),
        discovered_documents=discovered,
    )
    document_bytes = {
        str(document["document_id"]): versions.get(str(document["sha256"])) or b""
        for document in refreshed_batch.documents.values()
        if str(document["document_id"]) in scope
    }
    corpus_payload, delta_payload = build_delta_payloads(
        entries,
        refreshed_batch=refreshed_batch,
        document_bytes=document_bytes,
        recorded_from=recorded_from,
        scope=scope,
    )

    committed: dict[str, object] | None = None
    if commit:
        committed = {
            "created": dict(_commit_corpus(corpus_payload)),
            "delta": dict(_commit_delta(delta_payload)),
        }

    tally = {verdict: 0 for verdict in _VERDICTS}
    for entry in entries:
        tally[entry.verdict] = tally.get(entry.verdict, 0) + 1
    return {
        "since": since,
        "recorded_from": recorded_from,
        "documents": {
            "changed": sorted(moved),
            "restated": restated,
            "unavailable": unavailable,
        },
        "scope": {"documents": len(scope), "discovered": len(discovered)},
        "counts": tally,
        "entries": [entry.as_json() for entry in entries if entry.operation != "none"],
        "committed": committed,
    }


def _close_snapshot(
    *,
    batch: CorpusBatch,
    observations: Sequence[DocumentObservation],
    manifest: Mapping[str, Any],
    refreshed_at: str,
    store: _VersionStore,
) -> Mapping[str, object] | None:
    """Close one `corpus_snapshots` row over the documents this refresh just retained.

    A snapshot is a read-model index over documents `_commit_documents` already retained,
    not a new belief: nothing here writes a fact. Closing it is what makes
    `nodetrust data report` addressable (CTR-040) — before this, `describe_snapshot` had a
    working reader and nothing to read.
    """

    documents = list(batch.documents.values())
    if not documents:
        return None
    document_version_ids = sorted(
        {str(document["document_version_id"]) for document in documents}
    )

    url_to_source = {str(document["url"]): str(document["source_id"]) for document in documents}
    by_source: dict[str, list[DocumentObservation]] = {}
    for observation in observations:
        source_id = url_to_source.get(observation.url)
        if source_id is not None:
            by_source.setdefault(source_id, []).append(observation)

    source_outcomes: list[dict[str, object]] = []
    for source_id, source_observations in sorted(by_source.items()):
        statuses = {observation.status for observation in source_observations}
        if statuses <= {"unavailable"}:
            status = "unavailable"
        elif "unavailable" in statuses:
            status = "partial"
        else:
            status = "completed"
        byte_count = 0
        for observation in source_observations:
            digest = observation.observed_digest or observation.retained_digest
            content = store.get(digest) if digest else None
            byte_count += len(content) if content is not None else 0
        source_outcomes.append(
            {
                "source_id": source_id,
                "status": status,
                "request_count": len(source_observations),
                "byte_count": byte_count,
            }
        )
    if not source_outcomes:
        return None

    manifest_digest = _digest(
        json.dumps(_canonical(manifest), sort_keys=True, default=str).encode("utf-8")
    )
    # The corpus seed has no RunConfig (CTR-015) — it is not a model-run process. This
    # names the manifest-driven seed path itself, distinct from any live-agent config_hash,
    # so a real corpus snapshot can still be addressed by a real 64-hex value.
    config_hash = _digest(
        json.dumps(
            {"kind": "corpus-manifest-refresh-v1", "sources": sorted(url_to_source.values())},
            sort_keys=True,
        ).encode("utf-8")
    )
    payload = {
        "predecessor_snapshot_id": _latest_closed_snapshot_id(),
        "captured_at": refreshed_at,
        "published_cutoff": refreshed_at,
        "as_of": refreshed_at,
        "manifest_digest": manifest_digest,
        "config_hash": config_hash,
        "document_version_ids": document_version_ids,
        "source_outcomes": source_outcomes,
    }
    return _call_door("SELECT public.commit_corpus_snapshot(%s::jsonb)", payload)


def _latest_closed_snapshot_id() -> str | None:
    try:
        with psycopg.connect(corpus_database_url()) as connection:
            row = connection.execute(
                "SELECT snapshot_id FROM public.corpus_snapshots"
                " WHERE state = 'closed' ORDER BY captured_at DESC LIMIT 1"
            ).fetchone()
    except psycopg.Error as error:
        raise DevCommandError(f"corpus snapshot lookup failed: {error}") from error
    return str(row[0]) if row is not None else None


def _commit_corpus(payload: Mapping[str, object]) -> Mapping[str, object]:
    return _call_door("SELECT public.commit_corpus_batch(%s::jsonb)", payload)


def _commit_delta(payload: Mapping[str, object]) -> Mapping[str, object]:
    return _call_door("SELECT public.commit_corpus_delta(%s::jsonb)", payload)


def _call_door(statement: str, payload: Mapping[str, object]) -> Mapping[str, object]:
    try:
        with psycopg.connect(corpus_database_url()) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            row = connection.execute(statement, (Jsonb(payload),)).fetchone()
            connection.commit()
            if row is None or not isinstance(row[0], Mapping):
                raise DevCommandError("corpus commit returned an invalid result")
            return cast(Mapping[str, object], row[0])
    except psycopg.Error as error:
        raise DevCommandError(f"corpus commit failed: {error}") from error


__all__ = [
    "DeltaEntry",
    "DocumentObservation",
    "build_delta_payloads",
    "classify_delta",
    "delta_corpus",
    "facts_in_scope",
    "read_journals",
    "refresh_corpus",
    "scope_document_ids",
]
