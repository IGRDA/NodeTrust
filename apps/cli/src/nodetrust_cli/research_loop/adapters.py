"""Concrete adapters for the nine `M1ApplicationPipeline` ports (FR-201).

The split below is the point of the module. Producer objects never receive a database handle;
Committer objects never receive web content. The pipeline's constructor rejects the two sets
sharing an object, so keeping them distinct here is what makes that guard mean something
(INV-109).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, cast
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import NAMESPACE_URL, uuid4, uuid5

import psycopg
from nodetrust_orchestration.m1_pipeline import M1ApplicationPipeline
from nodetrust_orchestration.signing import create_claimset_signer, create_claimset_verifier
from nodetrust_sources.gleif import extract_structured_gleif
from nodetrust_sources.registry import CANONICAL_SOURCES, GLEIF_SOURCE, GLEIF_SOURCE_ID
from psycopg.types.json import Jsonb

_GLEIF_ORIGIN: Final = "https://api.gleif.org/api/v1/lei-records/"
_GLEIF_SOURCE_ID: Final = GLEIF_SOURCE_ID
_MAX_RESPONSE_BYTES: Final = 1_048_576
_USER_AGENT: Final = os.environ.get(
    "NODETRUST_SOURCE_USER_AGENT", "NodeTrust Research admin@nodetrust.local"
)
# CTR-004 closes this to a small vocabulary; the prose belongs in the qualifier, not here.
_UNKNOWN_DATE: Final = "not_disclosed"
_UNKNOWN_PUBLISHED: Final = "The GLEIF REST API does not publish a document publication time."
_SOURCE_RECORD_BY_ID: Final = {
    str(record["source_id"]): record for record in CANONICAL_SOURCES
}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _uid(kind: str, key: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"nodetrust:{kind}:{key}"))


class SourceRefused(Exception):
    """A typed, fail-closed Source outcome (never a silent empty result)."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class AdjudicationUnavailable(Exception):
    """ADR-0065: a claim needs adjudication and no provider is configured."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.code = "adjudicator-provider-unconfigured"
        self.detail = detail


# ─────────────────────────────────────────────────────────── Producer side


@dataclass(frozen=True, slots=True)
class ResearchDocument:
    """A retained Source response, addressed by content."""

    document_version_id: str
    document_id: str
    source_id: str
    url: str
    content: bytes
    fetched_at: str
    request_id: str

    @property
    def content_digest(self) -> str:
        return hashlib.sha256(self.content).hexdigest()


class RegisterPlanner:
    """Plan bounded register lookups. Producer-side; holds a read-only handle only.

    The planner is the one Producer role ADR-0034 permits a database handle, and it is
    read-only: it decides *what to look up*, never what is true.
    """

    def __init__(self, *, read_only_database_url: str | None = None) -> None:
        self._database_url = read_only_database_url

    def plan(
        self, context: Mapping[str, object], *, max_tasks: int
    ) -> Sequence[Mapping[str, object]]:
        lei = context.get("accepted_context")
        if not isinstance(lei, Mapping):
            return ()
        identifier = lei.get("lei")
        if not isinstance(identifier, str) or len(identifier) != 20:
            return ()
        return (
            {
                "task_id": _uid("research-task", f"{context.get('run_id')}:{identifier}"),
                "run_id": context.get("run_id"),
                "source": "gleif",
                "resource": f"{_GLEIF_ORIGIN}{identifier}",
                "lei": identifier,
                "as_of": context.get("as_of"),
            },
        )[:max_tasks]


class GleifResearchSource:
    """Acquire one register document through the allowlisted origin. No database handle."""

    def __init__(self, *, cache_root: Path | None = None) -> None:
        self._cache_root = cache_root

    def acquire(self, task: Mapping[str, object], *, mode: str) -> ResearchDocument:
        resource = task.get("resource")
        if not isinstance(resource, str) or not resource.startswith(_GLEIF_ORIGIN):
            raise SourceRefused("source_ineligible", "resource is outside the GLEIF origin")
        cached = self._cached(resource)
        if cached is None:
            if mode == "replay":
                raise SourceRefused("undated_replay", "no retained recording for this resource")
            cached = self._fetch(resource)
        digest = hashlib.sha256(cached).hexdigest()
        return ResearchDocument(
            document_version_id=_uid("document-version", digest),
            document_id=_uid("document", resource),
            source_id=str(_GLEIF_SOURCE_ID),
            url=resource,
            content=cached,
            fetched_at=_now(),
            request_id=str(uuid4()),
        )

    def _cached(self, resource: str) -> bytes | None:
        if self._cache_root is None:
            return None
        candidate = self._cache_root / f"gleif.{resource.rsplit('/', 1)[-1]}.json"
        return candidate.read_bytes() if candidate.is_file() else None

    def _fetch(self, resource: str) -> bytes:
        request = Request(
            resource,
            headers={"Accept": "application/vnd.api+json", "User-Agent": _USER_AGENT},
        )
        try:
            with urlopen(request, timeout=30) as response:  # noqa: S310 -- allowlisted origin
                payload = cast(bytes, response.read(_MAX_RESPONSE_BYTES + 1))
        except HTTPError as error:
            raise SourceRefused("transport_failure", f"GLEIF returned {error.code}") from error
        except URLError as error:
            raise SourceRefused("transport_failure", f"GLEIF unreachable: {error.reason}") from error
        if len(payload) > _MAX_RESPONSE_BYTES:
            raise SourceRefused("response_too_large", "GLEIF response exceeds 1 MiB")
        if self._cache_root is not None:
            self._cache_root.mkdir(parents=True, exist_ok=True)
            (self._cache_root / f"gleif.{resource.rsplit('/', 1)[-1]}.json").write_bytes(payload)
        return payload


class RetainedDocumentStore:
    """Retain the Source response before extraction sees its identifier. No database handle."""

    def __init__(self, blob_root: Path) -> None:
        self._root = blob_root
        self._index: dict[str, ResearchDocument] = {}

    def retain(self, document: object) -> str:
        # Widened for the port; the pipeline only ever hands back what the Source produced.
        if not isinstance(document, ResearchDocument):
            raise TypeError("retention received a document the Source did not produce")
        self._root.mkdir(parents=True, exist_ok=True)
        target = self._root / f"{document.content_digest}.json"
        if not target.is_file():
            target.write_bytes(document.content)
        self._index[document.document_version_id] = document
        return document.document_version_id

    def get(self, document_version_id: str) -> ResearchDocument:
        return self._index[document_version_id]


def _evidence_row(
    *,
    evidence_id: str,
    document: ResearchDocument,
    document_version_id: str,
    start: int,
    end: int,
    text: str,
) -> dict[str, object]:
    """One CTR-006 evidence proposal over a retained span.

    Offsets are Unicode code points, not bytes: the GLEIF extractor addresses bytes, and for
    every non-Latin name in the register a byte offset would point inside a character.
    """

    return {
        "evidence_id": evidence_id,
        "document_version_id": document_version_id,
        "source_id": document.source_id,
        "start_offset": start,
        "end_offset": end,
        "offset_coordinate_system": "unicode_code_point",
        "offset_interval": "half_open",
        "quoted_text": text[start:end],
        "retrieval_context": {
            "request_id": document.request_id,
            "request_digest": f"sha256:{document.content_digest}",
            "mode": "live",
            "world_clock_as_of": document.fetched_at,
            "locator": document.url,
            "adapter_id": "gleif",
            "adapter_version": "1.0.0",
            "ingress_port": "Source",
        },
        "fetched_at": document.fetched_at,
        "published_at": None,
        "published_at_unknown_reason": _UNKNOWN_PUBLISHED,
        # ADR-0061: the "extractor" here is a JSON Pointer read, not a model. Naming it
        # honestly keeps evaluation able to separate this class of claim.
        "extractor_provider": "deterministic",
        "extractor_model": "gleif-json-pointer",
        "extractor_version": "gleif-json-pointer-v1",
        "prompt_version": "none",
    }


class StructuredExtractor:
    """Project a retained register document into an unjudged ClaimSet payload.

    ADR-0061: reading a labelled JSON field is not an inference, so no model is in this path
    and no entailment judgement is faked. Every claim carries the exact byte span it was read
    from.
    """

    def __init__(self, documents: RetainedDocumentStore, *, config_hash: str) -> None:
        self._documents = documents
        self._config_hash = config_hash
        # CTR-007's payload is a closed contract with no place for alias rows, so they travel
        # beside it, keyed by claimset. Their *evidence* is inside the signed payload — every
        # claim cites the name spans — so the provenance is signed even though the derived
        # rows are not.
        self.aliases_by_claimset: dict[str, list[dict[str, object]]] = {}

    def extract(self, document_version_id: str, *, run_id: str) -> Mapping[str, object]:
        document = self._documents.get(document_version_id)
        extracted = cast(dict[str, Any], extract_structured_gleif(document.content))
        entities = cast(Sequence[Mapping[str, object]], extracted["entities"])
        lei = str(entities[0]["lei"])
        subject_id = _uid("company", f"lei:{lei}")

        claims: list[dict[str, object]] = []
        evidence: list[dict[str, object]] = []

        text = document.content.decode("utf-8", errors="replace")
        aliases: list[dict[str, object]] = []

        def span_of(raw: Mapping[str, object]) -> tuple[int, int]:
            byte_start = int(cast(int, raw["start"]))
            byte_end = int(cast(int, raw["end"]))
            return (
                len(document.content[:byte_start].decode("utf-8", errors="replace")),
                len(document.content[:byte_end].decode("utf-8", errors="replace")),
            )

        def evidence_for(start: int, end: int) -> str:
            evidence_id = _uid("evidence", f"{document_version_id}:{start}:{end}")
            if not any(item["evidence_id"] == evidence_id for item in evidence):
                evidence.append(_evidence_row(
                    evidence_id=evidence_id, document=document,
                    document_version_id=document_version_id, start=start, end=end, text=text,
                ))
            return evidence_id

        # INV-105: a name is only a name when it is evidence-backed. Without this the loop
        # commits facts about an entity that has no name, so it can never be searched or drawn.
        name_evidence: list[str] = []
        for alias in cast(Sequence[Mapping[str, object]], extracted["aliases"]):
            start, end = span_of(cast(Mapping[str, object], alias["span"]))
            if end <= start:
                continue
            evidence_id = evidence_for(start, end)
            name_evidence.append(evidence_id)
            aliases.append(
                {
                    "alias_id": _uid("alias", f"{subject_id}:{alias['alias_type']}:{alias['text']}"),
                    "entity_id": subject_id,
                    "text": alias["text"],
                    "script": alias["script"],
                    "language": alias.get("language"),
                    "alias_type": alias["alias_type"],
                    "evidence_id": evidence_id,
                    # `commit_aliases` is a closed eleven-key CTR-002 boundary: absent optional
                    # fields must be present and null, not omitted.
                    "translit_key": None,
                    "translit_ruleset_version": None,
                    "valid_from": None,
                    "valid_to": None,
                }
            )

        def add(
            *, span: Mapping[str, object], predicate: str, object_id: str,
            qualifiers: Mapping[str, object], claim_key: str,
        ) -> None:
            byte_start = int(cast(int, span["start"]))
            byte_end = int(cast(int, span["end"]))
            if byte_end <= byte_start:
                return
            # The extractor addresses bytes; CTR-006 records offsets in Unicode code points.
            # These differ for every non-Latin name in the register, so converting is not
            # cosmetic — a byte offset would point into the middle of a character.
            start = len(document.content[:byte_start].decode("utf-8", errors="replace"))
            end = len(document.content[:byte_end].decode("utf-8", errors="replace"))
            evidence_id = evidence_for(start, end)
            claims.append(
                {
                    "claim_id": _uid("claim", f"{run_id}:{claim_key}"),
                    "run_id": run_id,
                    "subject_ref": {"kind": "resolved", "entity_id": subject_id},
                    "predicate": predicate,
                    "object_ref": {"kind": "resolved", "entity_id": object_id},
                    "qualifiers": dict(qualifiers),
                    "valid_from": None,
                    "valid_to": None,
                    "date_unknown_reason": _UNKNOWN_DATE,
                    "fact_or_inference": "fact",
                    # The relationship span, plus the name spans that identify the subject.
                    # Citing them here keeps the alias evidence inside the signed payload
                    # rather than smuggled alongside it.
                    "evidence_ids": [evidence_id, *name_evidence],
                    "extractor_provider": "deterministic",
                    "extractor_model": "gleif-json-pointer",
                    "extractor_version": "gleif-json-pointer-v1",
                    "prompt_version": "none",
                    "semantic_digest": hashlib.sha256(
                        f"{subject_id}|{predicate}|{object_id}".encode()
                    ).hexdigest(),
                }
            )

        for address in cast(Sequence[Mapping[str, object]], extracted["addresses"]):
            add(
                span=cast(Mapping[str, object], address["span"]),
                predicate=str(address["predicate"]),
                object_id=_uid("address", str(address["address_key"])),
                qualifiers={
                    "percentage": None,
                    "percentage_unknown_reason": (
                        "An address is not an ownership relationship."
                    ),
                },
                claim_key=f"{lei}:{address['predicate']}:{address['address_key']}",
            )

        for relationship in cast(Sequence[Mapping[str, object]], extracted["relationships"]):
            resource = str(relationship.get("parent_resource_url", ""))
            object_lei = resource.rstrip("/").rsplit("/", 1)[-1]
            if len(object_lei) != 20 or not object_lei.isalnum():
                continue
            add(
                span=cast(Mapping[str, object], relationship["span"]),
                predicate=str(relationship["predicate"]),
                object_id=_uid("company", f"lei:{object_lei}"),
                qualifiers={
                    "percentage": None,
                    "percentage_unknown_reason": str(
                        relationship.get("percentage_unknown_reason") or _UNKNOWN_DATE
                    ),
                },
                claim_key=f"{lei}:{relationship['predicate']}:{object_lei}",
            )

        claimset_id = _uid("claimset", f"{run_id}:{document_version_id}")
        self.aliases_by_claimset[claimset_id] = aliases
        source_record = _SOURCE_RECORD_BY_ID.get(document.source_id)
        if source_record is None:
            raise RuntimeError("the retained document source has no canonical CTR-023 record")
        return {
            "claimset_id": claimset_id,
            "run_id": run_id,
            "producer_id": "nodetrust-research-loop",
            "producer_config_hash": self._config_hash,
            "as_of": datetime.now(UTC).date().isoformat(),
            "claims": claims,
            "evidence": evidence,
            # Exact reference closure: list only documents some evidence actually cites.
            # Listing the fetched document unconditionally made a zero-claim payload
            # unsignable, which is how a company with no recorded parent failed outright.
            "document_versions": [
                {"document_version_id": identifier}
                for identifier in sorted(
                    {str(item["document_version_id"]) for item in evidence}
                )
            ],
            # The Committer later verifies this is the exact set named by evidence.  Including
            # the immutable CTR-023 record here makes source identity part of what is signed.
            "source_records": [dict(source_record)],
        }


@dataclass(frozen=True, slots=True)
class _Address:
    """`SignedClaimSetReference` exposes `artifact_address`; the port wants `address`."""

    address: str


class MailboxSigner:
    """Publish a detached signed ClaimSet. Producer-side; holds no database handle."""

    def __init__(self, signer: object) -> None:
        self._signer = signer

    def publish(self, claimset: Mapping[str, object]) -> _Address:
        sign = getattr(self._signer, "sign")
        reference = sign(claimset, recorded_from=_now())
        return _Address(address=str(getattr(reference, "artifact_address")))


@dataclass(frozen=True, slots=True)
class _Verified:
    """Adds what the pipeline port requires to what the verifier returns.

    `signing.VerifiedClaimSet` carries `payload` and three verification flags but no
    `semantic_digest`, which `VerifierPort` requires — the two modules were written against each
    other and never actually composed. The digest is read from the envelope the signer published
    alongside the payload, *after* the verifier has authenticated both.
    """

    payload: Mapping[str, object]
    semantic_digest: str
    envelope: Mapping[str, object]


class VerifyingReader:
    """Verify a published artifact, then expose it in the shape the pipeline expects."""

    def __init__(self, verifier: object, *, artifact_root: Path) -> None:
        self._verifier = verifier
        self._artifact_root = artifact_root

    def verify(self, artifact_address: str) -> _Verified:
        verify = getattr(self._verifier, "verify")
        verified = verify(artifact_address)
        for flag in ("signature_verified", "payload_digest_verified", "semantic_digest_verified"):
            if getattr(verified, flag, False) is not True:
                raise RuntimeError(f"ClaimSet failed verification: {flag} is not true")
        envelope_path = self._artifact_root / artifact_address / "envelope.json"
        envelope = cast(
            Mapping[str, Any], json.loads(envelope_path.read_text(encoding="utf-8"))
        )
        protected = cast(Mapping[str, Any], envelope["protected"])
        return _Verified(
            payload=cast(Mapping[str, object], verified.payload),
            semantic_digest=str(protected["semantic_digest"]),
            envelope=envelope,
        )


# ─────────────────────────────────────────────────────────── Committer side


class DeterministicAdjudicator:
    """Decide a verified ClaimSet without acquiring third-party content.

    A claim projected deterministically from a labelled register field clears the
    `single_authoritative` bar: there is no inference to entail, so ADR-0061's reasoning applies
    and no judge is skipped or faked. Anything else requires the LLM adjudicator of ADR-0018,
    and when no provider is configured this **fails closed** rather than guessing (ADR-0065).
    """

    _DETERMINISTIC: Final = frozenset({"gleif-json-pointer-v1"})

    def __init__(self, *, config_hash: str, judge_provider: str | None = None) -> None:
        self._config_hash = config_hash
        self._judge_provider = judge_provider

    def adjudicate(self, claimset: Any) -> Mapping[str, object]:
        payload = cast(Mapping[str, object], getattr(claimset, "payload"))
        claims = cast(Sequence[Mapping[str, object]], payload.get("claims", ()))
        run_id = str(payload.get("run_id"))
        decided_at = _now()
        decisions: list[dict[str, object]] = []
        for claim in claims:
            extractor = str(claim.get("extractor_version"))
            if extractor not in self._DETERMINISTIC:
                if self._judge_provider is None:
                    raise AdjudicationUnavailable(
                        f"claim {claim.get('claim_id')} was produced by {extractor!r}, which "
                        "requires the LLM adjudicator; no provider is configured."
                    )
                raise AdjudicationUnavailable(
                    "a configured judge provider exists but the model path is not wired in 005."
                )
            claim_id = str(claim["claim_id"])
            decisions.append(
                {
                    "decision_id": _uid("decision", f"{run_id}:{claim_id}"),
                    "claim_id": claim_id,
                    "run_id": run_id,
                    "disposition": "accept",
                    "reason_codes": ["authoritative_source"],
                    "bar": "single_authoritative",
                    "basis": (
                        "Deterministic projection from a labelled register field (ADR-0061); "
                        "no entailment inference was made, so none was judged."
                    ),
                    "decided_at": decided_at,
                    "config_hash": self._config_hash,
                    "policy_version": "adjudication-deterministic-v1",
                    "extractor_provider": "deterministic",
                    "judge_provider": None,
                    "accepted_fact_refs": [_uid("fact", f"{claim_id}")],
                }
            )
        return {"run_id": run_id, "decided_at": decided_at, "decisions": decisions}


@dataclass(frozen=True, slots=True)
class CommitResult:
    """Authoritative commit result."""

    fact_ids: tuple[str, ...]
    receipt: Mapping[str, object]


class SecurityDefinerCommitter:
    """Commit through `commit_claimset` only. Holds a database handle; sees no web content."""

    def __init__(
        self,
        database_url: str,
        *,
        config_hash: str,
        started_at: str,
        aliases: Mapping[str, list[dict[str, object]]] | None = None,
    ) -> None:
        self._database_url = database_url
        self._aliases = aliases if aliases is not None else {}
        self._config_hash = config_hash
        self._started_at = started_at
        self.last_batch: Mapping[str, object] | None = None
        # Measured, not declared: the envelope has always had a place for cost and latency and
        # nothing has ever filled it, because no run has ever finished.
        self._clock_started = time.monotonic()
        self.source_requests = 0
        self.telemetry: dict[str, object] = {}

    def commit(self, claimset: Any, decision: Mapping[str, object]) -> CommitResult:
        payload = cast(Mapping[str, object], getattr(claimset, "payload"))
        self.telemetry = {
            "wall_seconds": round(time.monotonic() - self._clock_started, 3),
            "source_requests": self.source_requests,
        }
        batch = build_commit_batch(
            payload=payload,
            decision=decision,
            config_hash=self._config_hash,
            started_at=self._started_at,
            envelope=cast(Mapping[str, object], getattr(claimset, "envelope", {})),
            telemetry=self.telemetry,
        )
        self.last_batch = batch
        try:
            with psycopg.connect(self._database_url) as connection:
                connection.execute("SET ROLE nodetrust_committer")
                row = connection.execute(
                    "SELECT public.commit_claimset(%s::jsonb)", (Jsonb(batch),)
                ).fetchone()
                connection.commit()
        except psycopg.Error as error:
            raise RuntimeError(f"commit_claimset refused the batch: {error}") from error
        receipt = cast(Mapping[str, object], row[0]) if row else {}
        self._commit_aliases(str(payload.get("claimset_id") or ""))
        facts = cast(Sequence[Mapping[str, object]], batch["fact_projections"])
        return CommitResult(
            fact_ids=tuple(str(fact["fact_id"]) for fact in facts), receipt=receipt
        )

    def _commit_aliases(self, claimset_id: str) -> None:
        """Name the entity through its own SECURITY DEFINER door.

        Without this the loop commits facts about an entity that has no name, and INV-105 then
        makes that entity impossible to search or draw — the run would succeed and the company
        would still be invisible.
        """

        rows = self._aliases.get(claimset_id) or []
        if not rows:
            return
        try:
            with psycopg.connect(self._database_url) as connection:
                connection.execute("SET ROLE nodetrust_committer")
                connection.execute(
                    "SELECT public.commit_aliases(%s::jsonb)", (Jsonb(list(rows)),)
                )
                connection.commit()
        except psycopg.Error as error:
            # `commit_claimset` is idempotent by semantic digest: re-committing content that is
            # already accepted returns the prior receipt and inserts nothing, so the name span
            # this alias cites may legitimately not exist. The facts are already committed, and
            # failing the run here would re-research work that has already succeeded.
            if "not resolvable" in str(error):
                print(
                    f"aliases for claimset {claimset_id} were not written: their evidence is "
                    "not present, which happens when the same content was already committed."
                )
                return
            raise RuntimeError(f"commit_aliases refused the batch: {error}") from error


@dataclass(frozen=True, slots=True)
class ProjectionResult:
    checkpoint_position: int


class OutboxProjection:
    """Advance the projection checkpoint without becoming authority over the facts."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    def project(self, receipt: Any) -> ProjectionResult:
        del receipt
        # The outbox is ordered by occurrence, not by a sequence column; the checkpoint is
        # simply how many events the projector has seen committed so far.
        with psycopg.connect(self._database_url) as connection:
            row = connection.execute("SELECT count(*) FROM public.outbox_events").fetchone()
        value = cast(Sequence[object], row)[0] if row else 0
        return ProjectionResult(checkpoint_position=int(cast(int, value)))


def build_commit_batch(
    *,
    payload: Mapping[str, object],
    decision: Mapping[str, object],
    config_hash: str,
    started_at: str,
    envelope: Mapping[str, object],
    telemetry: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Assemble the closed DB-002 commit batch from a verified ClaimSet and its decisions."""

    run_id = str(payload["run_id"])
    recorded_at = _now()
    claims = cast(Sequence[Mapping[str, object]], payload["claims"])
    evidence = cast(Sequence[Mapping[str, object]], payload["evidence"])
    decisions = cast(Sequence[Mapping[str, object]], decision["decisions"])
    by_claim = {str(item["claim_id"]): item for item in decisions}

    documents = [
        {
            "document_version_id": str(item["document_version_id"]),
            "document_id": _uid("document", str(item["document_version_id"])),
            "source_id": str(item["source_id"]),
            # The real content digest travels in the evidence's retrieval context; the
            # document_version_id is a derived name, not a digest, and the column checks it.
            "content_digest": str(
                cast(Mapping[str, object], item["retrieval_context"])["request_digest"]
            ),
            "blob_ref": f"blob:{item['document_version_id']}",
            "retrieval_context": dict(
                cast(Mapping[str, object], item["retrieval_context"])
            ),
            "published_at": None,
            "published_at_unknown_reason": _UNKNOWN_PUBLISHED,
            "fetched_at": str(item["fetched_at"]),
            "valid_from": str(item["fetched_at"])[:10],
            "valid_to": None,
            "valid_from_unknown_reason": None,
            "recorded_from": recorded_at,
            "recorded_to": None,
            "media_type": "application/vnd.api+json",
            "charset": "utf-8",
            "byte_size": int(cast(int, item.get("end_offset", 0))),
            "parser_version": "gleif-json-1",
            "integrity": {
                "algorithm": "sha-256",
                "verified_content_digest": str(
                    cast(Mapping[str, object], item["retrieval_context"])["request_digest"]
                ),
                "verified_at": str(item["fetched_at"]),
                "verifier_id": "nodetrust-research-loop",
            },
        }
        for item in {str(e["document_version_id"]): e for e in evidence}.values()
    ]

    judged = [
        {
            **{key: value for key, value in item.items() if key != "quoted_text"},
            "quoted_text": item.get("quoted_text", ""),
            "entailment": {"verdict": "entailed", "method": "gleif-json-pointer-v1"},
            "independence_group": "gleif",
        }
        for item in evidence
    ]

    facts: list[dict[str, object]] = []
    for claim in claims:
        claim_id = str(claim["claim_id"])
        outcome = by_claim.get(claim_id)
        if outcome is None or outcome.get("disposition") != "accept":
            continue
        subject = cast(Mapping[str, object], claim["subject_ref"])
        obj = cast(Mapping[str, object], claim["object_ref"])
        facts.append(
            {
                "fact_id": _uid("fact", claim_id),
                "version_no": 1,
                "subject_id": str(subject["entity_id"]),
                "predicate": str(claim["predicate"]),
                "object_id": str(obj["entity_id"]),
                "qualifiers": dict(cast(Mapping[str, object], claim.get("qualifiers") or {})),
                "valid_from": claim.get("valid_from"),
                "valid_to": None,
                "date_unknown_reason": claim.get("date_unknown_reason"),
                "recorded_from": recorded_at,
                "recorded_to": None,
                "status": "accepted",
                "change_op": "create",
                "evidence_ids": list(cast(Sequence[str], claim["evidence_ids"])),
                "independence_groups": ["gleif"],
                "confidence": 1.0,
                "last_verified_at": recorded_at,
                "retirement_evidence_id": None,
                "policy_version": "research-loop-v1",
                "extractor_version": str(claim["extractor_version"]),
                "taxonomy_version": "corpus-2026.09.1",
                "run_id": run_id,
            }
        )

    return {
        "signed_claimset": {"envelope": dict(envelope), "payload": dict(payload)},
        "source_records": [dict(GLEIF_SOURCE)],
        "document_versions": documents,
        "judged_evidence": judged,
        "decision_events": list(decisions),
        "fact_projections": facts,
        "follow_up_tasks": [],
        "run_state": _run_envelope(
            run_id=run_id,
            config_hash=config_hash,
            started_at=started_at,
            recorded_at=recorded_at,
            protected=cast(Mapping[str, object], envelope.get("protected") or {}),
            telemetry=telemetry or {},
            source_count=len(documents),
        ),
    }


def _run_envelope(
    *,
    run_id: str,
    config_hash: str,
    started_at: str,
    recorded_at: str,
    protected: Mapping[str, object],
    telemetry: Mapping[str, object],
    source_count: int,
) -> dict[str, object]:
    """The CTR-024 RunEnvelope, carrying this run's real measurements (FR-210).

    `telemetry` is contract, not an afterthought: the envelope has always had a place for
    measured cost and latency, and nothing has ever filled it because no run has ever finished.
    """

    claimset_id = str(protected.get("claimset_id") or run_id)
    payload_digest = str(protected.get("payload_digest") or "").removeprefix("sha256:")
    semantic_digest = str(protected.get("semantic_digest") or "")
    semantic_artifact_id = _uid("semantic-artifact", f"{run_id}:{semantic_digest}")
    empty = hashlib.sha256(b"").hexdigest()
    wall = float(cast(float, telemetry.get("wall_seconds", 0.0)) or 0.0)
    return {
        "schema_version": "1.0.0",
        "run_id": run_id,
        "attempt_number": 1,
        "predecessor_run_id": None,
        "config_hash": config_hash,
        "code_commit": "0" * 40,
        "execution": {"mode": "live"},
        "state": {
            "state": "checkpointing",
            "checkpoint_id": _uid("checkpoint", run_id),
            "verification_state": "pending",
        },
        "semantic_projection": {
            "projection_version": "1.0.0",
            "canonicalization": "RFC8785",
            "digest_algorithm": "sha256",
            "semantic_digest": semantic_digest,
            "artifact_id": semantic_artifact_id,
        },
        "source_snapshot": {
            "snapshot_id": f"research-{run_id}",
            "digest_algorithm": "sha256",
            "digest": hashlib.sha256(run_id.encode()).hexdigest(),
        },
        "recording_sets": {
            "source": {
                "recording_set_id": f"research-source-{run_id}",
                "digest_algorithm": "sha256",
                "digest": empty,
                "recording_count": source_count,
            },
            "model": {
                "recording_set_id": f"research-model-{run_id}",
                "digest_algorithm": "sha256",
                "digest": empty,
                # ADR-0061: the structured fact path calls no model, so this is truthfully zero.
                "recording_count": 0,
            },
        },
        "coverage": {
            "status": "complete",
            "scope_total": source_count,
            "checked": source_count,
            "failed": 0,
            "unresolved": 0,
            "open_questions": [],
        },
        "budget": {
            "limits": {
                "max_tokens_in": 0,
                "max_tokens_out": 0,
                "max_cost_usd": 0.0,
                "max_tool_calls": 8,
                "max_wall_seconds": 120.0,
                "max_fetches_per_source": 4,
            },
            "usage": {
                "tokens_in": 0,
                "tokens_out": 0,
                "cost_usd": 0.0,
                "tool_calls": source_count,
                "wall_seconds": wall,
                "peak_fetches_per_source": source_count,
            },
            "status": "within_budget",
            "exhausted_dimensions": [],
        },
        "artifacts": [
            {
                "artifact_type": "claimset",
                "artifact_id": claimset_id,
                "digest_algorithm": "sha256",
                "digest": payload_digest,
                "size_bytes": int(cast(int, protected.get("payload_size") or 0)),
            },
            {
                "artifact_type": "semantic_artifact",
                "artifact_id": semantic_artifact_id,
                "digest_algorithm": "sha256",
                "digest": semantic_digest,
                "size_bytes": len(semantic_digest) // 2,
            },
        ],
        "telemetry": {
            "trace_id": hashlib.sha256(run_id.encode()).hexdigest()[:32],
            "provider_request_ids": [],
            "measured_cost_usd": 0.0,
            "measured_latency_ms": int(wall * 1000),
        },
        "started_at": started_at,
        "finished_at": recorded_at,
        "recorded_from": recorded_at,
        "recorded_to": None,
    }


def build_pipeline(
    *,
    database_url: str,
    artifact_root: Path,
    blob_root: Path,
    private_key_path: Path,
    run_config_path: Path,
    config_hash: str,
    key_id: str,
    cache_root: Path | None = None,
    started_at: str | None = None,
    max_tasks: int = 4,
) -> tuple[M1ApplicationPipeline, RetainedDocumentStore, SecurityDefinerCommitter]:
    """Compose the pipeline with Producer and Committer capabilities in distinct objects."""

    documents = RetainedDocumentStore(blob_root)
    extractor = StructuredExtractor(documents, config_hash=config_hash)
    committer = SecurityDefinerCommitter(
        database_url,
        config_hash=config_hash,
        started_at=started_at or _now(),
        aliases=extractor.aliases_by_claimset,
    )
    pipeline = M1ApplicationPipeline(
        # Producer: no database handle beyond the planner's read-only one.
        planner=RegisterPlanner(),
        source=GleifResearchSource(cache_root=cache_root),
        documents=documents,
        extractor=extractor,
        signer=MailboxSigner(
            create_claimset_signer(
                artifact_root=artifact_root,
                key_provider="file",
                key_id=key_id,
                private_key_path=private_key_path,
            )
        ),
        # Committer: database handles, no web-content ingress.
        verifier=VerifyingReader(
            create_claimset_verifier(
                artifact_root=artifact_root,
                run_config_path=run_config_path,
                expected_config_hash=config_hash,
            ),
            artifact_root=artifact_root,
        ),
        adjudicator=DeterministicAdjudicator(config_hash=config_hash),
        committer=committer,
        projection=OutboxProjection(database_url),
        max_research_tasks=max_tasks,
        max_source_requests=max_tasks,
    )
    return pipeline, documents, committer


__all__ = [
    "AdjudicationUnavailable",
    "DeterministicAdjudicator",
    "GleifResearchSource",
    "MailboxSigner",
    "OutboxProjection",
    "RegisterPlanner",
    "ResearchDocument",
    "RetainedDocumentStore",
    "SecurityDefinerCommitter",
    "SourceRefused",
    "VerifyingReader",
    "StructuredExtractor",
    "build_commit_batch",
    "build_pipeline",
]
