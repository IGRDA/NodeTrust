"""Curated-corpus seeding from the committed manifest (ADR-0063).

Every identifier here is derived deterministically with `uuid5`, so a repeated seed writes the
same rows and the commit door's `ON CONFLICT DO NOTHING` makes idempotence structural rather
than a matter of care.
"""

from __future__ import annotations

import hashlib
import json
import os
import tomllib
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import NAMESPACE_URL, uuid4, uuid5

import psycopg
from nodetrust_resolution.sanctions import (
    CorpusCompany,
    SanctionedParty,
    UnresolvedCandidate,
    join_sanctions,
)
from nodetrust_sources.edgar import extract_ownership_filing, issuer_filings
from nodetrust_sources.gleif import extract_structured_gleif, traverse_children
from nodetrust_sources.ofac import extract_sdn, is_valid_lei
from nodetrust_sources.registry import CANONICAL_SOURCES
from psycopg.types.json import Jsonb

from .dev import DevCommandError, _read_dev_environment, ensure_dev_secrets

_ROOT = Path(__file__).resolve().parents[4]
_MANIFEST = _ROOT / "packages/sources/fixtures/corpus/manifest.toml"
_CACHE = Path(os.environ.get("NODETRUST_CORPUS_CACHE_DIR", _ROOT / ".dev-secrets" / "corpus-cache"))
_MAX_BYTES = 8 * 1024 * 1024
# SEC's fair-access policy requires a declaring contact and returns 403 without an
# email-shaped one. This is configuration, not a credential, and the default is deliberately a
# placeholder rather than any real person's address — operators set their own.
_UA = os.environ.get(
    "NODETRUST_SOURCE_USER_AGENT", "NodeTrust Research admin@nodetrust.local"
)

GLEIF_SOURCE = uuid5(NAMESPACE_URL, "nodetrust:source:gleif")
EDGAR_SOURCE = uuid5(NAMESPACE_URL, "nodetrust:source:sec-edgar")
OFAC_SOURCE = uuid5(NAMESPACE_URL, "nodetrust:source:ofac-sdn")


def _uid(kind: str, key: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"nodetrust:{kind}:{key}"))


def company_ref(lei: str) -> str:
    return _uid("company", f"lei:{lei}")


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def load_manifest(path: Path | None = None) -> dict[str, Any]:
    return tomllib.loads((path or _MANIFEST).read_text(encoding="utf-8"))


class FetchFailure(Exception):
    """A retained-document fetch that failed, carrying why."""


def _retrieve(name: str, url: str, accept: str) -> bytes:
    """One bounded live retrieval. Retains nothing — the caller decides what to keep."""

    request = Request(url, headers={"Accept": accept, "User-Agent": _UA})
    try:
        with urlopen(request, timeout=45) as response:  # noqa: S310 -- allowlisted public origins
            payload = cast(bytes, response.read(_MAX_BYTES + 1))
    except HTTPError as error:
        # `HTTPError` subclasses `OSError`, so a bare `except OSError` swallows a 403 and the
        # seed reports "0 filings" as though the issuer simply had none. Name it instead.
        raise FetchFailure(f"{url} returned HTTP {error.code}") from error
    except URLError as error:
        raise FetchFailure(f"{url} could not be reached: {error.reason}") from error
    if len(payload) > _MAX_BYTES:
        raise ValueError(f"{name} exceeds the corpus source bound")
    return payload


def _fetch(name: str, url: str, *, from_cache: bool, accept: str) -> bytes:
    _CACHE.mkdir(parents=True, exist_ok=True)
    target = _CACHE / name
    if target.is_file():
        return target.read_bytes()
    if from_cache:
        raise OSError(f"corpus cache entry {name} is unavailable")
    payload = _retrieve(name, url, accept)
    target.write_bytes(payload)
    target.chmod(0o600)
    return payload


# One retrieval seam for the whole corpus pipeline. Seeding, `corpus refresh` and
# `corpus delta` all walk the *same* manifest traversal; only the bytes differ. Threading the
# fetcher through rather than re-deriving each command's own URL list is what makes
# "re-fetch every manifest document" true by construction instead of by maintenance.
CorpusFetcher = Callable[[str, str, str], bytes]


def cache_fetcher(*, from_cache: bool) -> CorpusFetcher:
    """The seeding fetcher: retained bytes if present, otherwise one bounded live retrieval."""

    def fetch(name: str, url: str, accept: str) -> bytes:
        return _fetch(name, url, from_cache=from_cache, accept=accept)

    return fetch


def live_fetcher() -> CorpusFetcher:
    """The refresh fetcher: always go to the register, never answer from what we retained."""

    def fetch(name: str, url: str, accept: str) -> bytes:
        return _retrieve(name, url, accept)

    return fetch


def retained_path(name: str) -> Path:
    """Where the seeding fetcher retained `name`."""

    return _CACHE / name


class _Batch:
    """Accumulates the rows one commit call will write, de-duplicated by identity."""

    def __init__(self) -> None:
        self.sources: dict[str, dict[str, object]] = {}
        self.documents: dict[str, dict[str, object]] = {}
        self.entities: dict[str, dict[str, object]] = {}
        self.evidence: dict[str, dict[str, object]] = {}
        self.aliases: dict[str, dict[str, object]] = {}
        self.facts: dict[str, dict[str, object]] = {}
        self.review_cases: dict[str, dict[str, object]] = {}

    def source(self, source_id: str, **fields: object) -> None:
        self.sources.setdefault(source_id, {"source_id": source_id, **fields})

    def document(self, key: str, **fields: object) -> None:
        self.documents.setdefault(key, {"document_version_id": key, **fields})

    def entity(self, entity_id: str, kind: str, state: str = "resolved") -> None:
        self.entities.setdefault(
            entity_id,
            {"entity_id": entity_id, "type": kind, "identity_state": state, "created_from": _now()},
        )

    def span(
        self, *, document_version_id: str, source_id: str, start: int, end: int, text: str,
        script: str = "Latn", language: object = None, group: str = "corpus",
        method: str = "structured-extraction-v1", context: Mapping[str, object] | None = None,
    ) -> str:
        evidence_id = _uid("evidence", f"{document_version_id}:{start}:{end}")
        self.evidence.setdefault(
            evidence_id,
            {
                "evidence_id": evidence_id, "document_version_id": document_version_id,
                "source_id": source_id, "start": start, "end": end, "quoted_text": text,
                "script": script, "language": language, "independence_group": group,
                "method": method,
                # Register context for the entity this span names. Carried here rather than on
                # the document, because a children page describes many companies at once.
                **dict(context or {}),
            },
        )
        return evidence_id

    def alias(
        self, *, entity_id: str, text: str, alias_type: str, script: str, language: object,
        evidence_id: str,
    ) -> None:
        alias_id = _uid("alias", f"{entity_id}:{alias_type}:{text}")
        self.aliases.setdefault(
            alias_id,
            {
                "alias_id": alias_id, "entity_id": entity_id, "text": text, "script": script,
                "language": language, "alias_type": alias_type, "evidence_id": evidence_id,
            },
        )

    def fact(
        self, *, subject_id: str, predicate: str, object_id: str, evidence_id: str,
        valid_from: object = None, percentage: object = None,
        percentage_unknown_reason: str | None = None, qualifiers: Mapping[str, object] | None = None,
        policy: str = "corpus-structured-v1", extractor: str = "structured-extraction-v1",
    ) -> None:
        fact_id = _uid("fact", f"{subject_id}:{predicate}:{object_id}")
        self.facts.setdefault(
            fact_id,
            {
                "fact_id": fact_id, "subject_id": subject_id, "predicate": predicate,
                "object_id": object_id, "evidence_id": evidence_id, "valid_from": valid_from,
                "percentage": percentage,
                "percentage_unknown_reason": percentage_unknown_reason,
                "qualifiers": dict(qualifiers or {}), "recorded_from": _now(),
                "policy_version": policy, "extractor_version": extractor,
                "claim_key": fact_id, "artifact_digest": fact_id,
            },
        )

    def review_case(
        self, *, case_type: str, subject_refs: Sequence[str], candidate_refs: Sequence[str],
        evidence_ids: Sequence[str], reason: str, run_id: str,
        metadata: Mapping[str, object] | None = None,
    ) -> None:
        """DOM-002: a vague relation or an unconfirmed identity is a ReviewCase, not an edge."""

        key = f"{case_type}:{sorted(subject_refs)}:{sorted(candidate_refs)}"
        case_id = _uid("review-case", key)
        self.review_cases.setdefault(
            case_id,
            {
                "review_case_id": case_id, "schema_version": "1.0.0", "case_type": case_type,
                "status": "open", "subject_refs": list(subject_refs),
                "candidate_refs": list(candidate_refs), "evidence_ids": list(evidence_ids),
                "reason": reason, "created_at": _now(), "run_id": run_id,
                "metadata": dict(metadata or {}),
            },
        )

    def payload(self) -> dict[str, object]:
        return {
            "sources": list(self.sources.values()),
            "documents": list(self.documents.values()),
            "entities": list(self.entities.values()),
            "evidence": list(self.evidence.values()),
            "aliases": list(self.aliases.values()),
            "facts": list(self.facts.values()),
        }

    def review_case_payload(self) -> dict[str, object]:
        return {"cases": list(self.review_cases.values())}


def _register_document(
    batch: _Batch, *, document: bytes, url: str, source_id: str, method: str
) -> str:
    digest = hashlib.sha256(document).hexdigest()
    version_id = _uid("document-version", digest)
    batch.document(
        version_id,
        document_id=_uid("document", url),
        source_id=source_id,
        url=url,
        sha256=digest,
        blob_path=f"corpus/{digest}",
        fetched_at=_now(),
        retrieval_method=method,
        record={"url": url, "sha256": digest},
    )
    return version_id


def _ingest_gleif_record(
    batch: _Batch, *, document: bytes, url: str, record_pointer: str
) -> str | None:
    """Commit one LEI record: the company, its names, addresses, identifiers and parents."""

    try:
        extracted = cast(dict[str, Any], extract_structured_gleif(document, record_pointer=record_pointer))
    except (ValueError, KeyError, IndexError):
        return None
    entities = cast(Sequence[Mapping[str, object]], extracted["entities"])
    lei = str(entities[0]["lei"])
    version_id = _register_document(
        batch, document=document, url=url, source_id=str(GLEIF_SOURCE), method="gleif-rest-json"
    )
    subject = company_ref(lei)
    batch.entity(subject, "Company")

    properties = cast(Mapping[str, object], extracted.get("properties") or {})
    context: dict[str, object] = {"lei": lei, "jurisdiction": properties.get("jurisdiction")}

    def span_for(item: Mapping[str, object], *, script: str = "Latn", language: object = None) -> str:
        offsets = cast(Mapping[str, int], item["span"])
        start, end = int(offsets["start"]), int(offsets["end"])
        return batch.span(
            document_version_id=version_id, source_id=str(GLEIF_SOURCE), start=start, end=end,
            text=document[start:end].decode("utf-8", errors="replace"), script=script,
            language=language, group=f"gleif:{lei}", method="gleif-json-pointer-v1",
            context=context,
        )

    for alias in cast(Sequence[Mapping[str, object]], extracted["aliases"]):
        script = str(alias["script"])
        evidence_id = span_for(alias, script=script, language=alias.get("language"))
        batch.alias(
            entity_id=subject, text=str(alias["text"]), alias_type=str(alias["alias_type"]),
            script=script, language=alias.get("language"), evidence_id=evidence_id,
        )

    for address in cast(Sequence[Mapping[str, object]], extracted["addresses"]):
        address_id = _uid("address", str(address["address_key"]))
        batch.entity(address_id, "Address")
        evidence_id = span_for(address)
        batch.alias(
            entity_id=address_id, text=str(address["label"]), alias_type="legal_name",
            script="Latn", language=address.get("language"), evidence_id=evidence_id,
        )
        batch.fact(
            subject_id=subject, predicate=str(address["predicate"]), object_id=address_id,
            evidence_id=evidence_id,
            percentage_unknown_reason="An address is not an ownership relationship.",
        )

    for identifier in cast(Sequence[Mapping[str, object]], extracted["identifiers"]):
        identifier_id = _uid("registration", f"{identifier['scheme']}:{identifier['value']}")
        batch.entity(identifier_id, "RegistrationId")
        evidence_id = span_for(identifier)
        batch.alias(
            entity_id=identifier_id, text=str(identifier["label"]), alias_type="legal_name",
            script="Latn", language=None, evidence_id=evidence_id,
        )
        batch.fact(
            subject_id=subject, predicate="REGISTERED_AS", object_id=identifier_id,
            evidence_id=evidence_id,
            percentage_unknown_reason="A registration identifier is not an ownership relationship.",
        )

    for relationship in cast(Sequence[Mapping[str, object]], extracted["relationships"]):
        resource = str(relationship.get("parent_resource_url", ""))
        object_lei = resource.rstrip("/").rsplit("/", 1)[-1]
        if len(object_lei) != 20 or not object_lei.isalnum():
            continue
        object_id = company_ref(object_lei)
        # The counterparty is named by its own record when the corpus reaches it; until then it
        # is a placeholder, which DOM-001 makes first-class rather than a null.
        batch.entity(object_id, "Company", state="placeholder")
        batch.fact(
            subject_id=subject, predicate=str(relationship["predicate"]), object_id=object_id,
            evidence_id=span_for(relationship),
            percentage_unknown_reason=str(
                relationship.get("percentage_unknown_reason")
                or "GLEIF relationship records do not publish an ownership percentage."
            ),
            policy="gleif-structured-v1", extractor="gleif-json-pointer-v1",
        )
    return lei


def _seed_gleif(batch: _Batch, manifest: Mapping[str, Any], *, fetch: CorpusFetcher) -> dict[str, int]:
    defaults = cast(Mapping[str, Any], manifest.get("defaults", {}))
    depth = int(defaults.get("child_depth", 2))
    budget = int(defaults.get("child_budget", 6))
    relations = tuple(defaults.get("relations", ("direct-children",)))
    counts = {"roots": 0, "children": 0, "failed": 0}

    for group in cast(Sequence[Mapping[str, Any]], manifest.get("group", [])):
        lei = str(group["lei"])
        url = f"https://api.gleif.org/api/v1/lei-records/{lei}"
        try:
            document = fetch(f"gleif.{lei}.json", url, "application/vnd.api+json")
        except (FetchFailure, OSError, ValueError):
            counts["failed"] += 1
            continue
        if _ingest_gleif_record(batch, document=document, url=url, record_pointer="/data") is None:
            counts["failed"] += 1
            continue
        counts["roots"] += 1

        def fetch_page(node: str, relation: str, page: int) -> bytes | None:
            page_url = (
                f"https://api.gleif.org/api/v1/lei-records/{node}/{relation}"
                f"?page%5Bsize%5D=50&page%5Bnumber%5D={page}"
            )
            try:
                return fetch(
                    f"gleif.{node}.{relation}.{page}.json", page_url, "application/vnd.api+json"
                )
            except (FetchFailure, OSError, ValueError):
                # One relation or one page failing must not abort the root.
                return None

        walk = traverse_children(
            lei, fetch_page=fetch_page,
            relations=tuple(group.get("relations", relations)),
            depth=int(group.get("child_depth", depth)),
            budget=int(group.get("child_budget", budget)),
        )
        for child in walk.records:
            page_url = f"https://api.gleif.org/api/v1/lei-records/{lei}/children#{child.lei}"
            if _ingest_gleif_record(
                batch, document=child.document, url=page_url, record_pointer=child.pointer
            ) is not None:
                counts["children"] += 1
    return counts


def _seed_edgar(
    batch: _Batch, manifest: Mapping[str, Any], *, fetch: CorpusFetcher, per_issuer: int = 25
) -> dict[str, object]:
    counts: dict[str, object] = {"issuers": 0, "filings": 0, "people": 0, "failed": 0}
    failures: list[str] = []
    for group in cast(Sequence[Mapping[str, Any]], manifest.get("group", [])):
        cik = group.get("cik")
        if not isinstance(cik, str):
            continue
        index_url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        try:
            index = fetch(f"edgar.{cik}.json", index_url, "application/json")
            submissions = cast(Mapping[str, object], json.loads(index))
        except (FetchFailure, OSError, ValueError, json.JSONDecodeError) as error:
            failures.append(f"{cik}: {error}")
            counts["failed"] = int(cast(int, counts["failed"])) + 1
            continue
        counts["issuers"] = int(cast(int, counts["issuers"])) + 1
        issuer_ref = company_ref(str(group["lei"]))
        batch.entity(issuer_ref, "Company")

        for filing in issuer_filings(submissions, forms=("3", "4", "5"))[:per_issuer]:
            numeric_cik = str(int(cik))
            filing_url = (
                f"https://www.sec.gov/Archives/edgar/data/{numeric_cik}/"
                f"{filing['accession']}/{filing['document']}"
            )
            try:
                document = fetch(
                    f"edgar.{cik}.{filing['accession']}.xml", filing_url, "application/xml"
                )
                extracted = cast(dict[str, Any], extract_ownership_filing(document))
            except (FetchFailure, OSError, ValueError) as error:
                failures.append(f"{cik}/{filing['accession']}: {error}")
                counts["failed"] = int(cast(int, counts["failed"])) + 1
                continue
            counts["filings"] = int(cast(int, counts["filings"])) + 1
            version_id = _register_document(
                batch, document=document, url=filing_url, source_id=str(EDGAR_SOURCE),
                method="edgar-ownership-xml",
            )

            def span_for(item: Mapping[str, object]) -> str:
                offsets = cast(Mapping[str, int], item["span"])
                start, end = int(offsets["start"]), int(offsets["end"])
                return batch.span(
                    document_version_id=version_id, source_id=str(EDGAR_SOURCE), start=start,
                    end=end, text=document[start:end].decode("utf-8", errors="replace"),
                    group=f"edgar:{filing['accession']}", method="edgar-form345-xpath-v1",
                )

            for person in cast(Sequence[Mapping[str, object]], extracted["people"]):
                # INV-107: identity is the reporting owner's CIK, never the name.
                person_ref = _uid("person", f"cik:{person['cik']}")
                batch.entity(person_ref, "Person")
                batch.alias(
                    entity_id=person_ref, text=str(person["name"]), alias_type="legal_name",
                    script="Latn", language="en", evidence_id=span_for(person),
                )
                counts["people"] = int(cast(int, counts["people"])) + 1

            for role in cast(Sequence[Mapping[str, object]], extracted["relationships"]):
                person_ref = _uid("person", f"cik:{role['person_cik']}")
                title = role.get("role_title")
                batch.fact(
                    subject_id=person_ref, predicate=str(role["predicate"]), object_id=issuer_ref,
                    evidence_id=span_for(role), valid_from=role.get("valid_from"),
                    percentage_unknown_reason="A role is not an ownership share.",
                    qualifiers={"role_title": title} if title else {},
                    policy="edgar-structured-v1", extractor="edgar-form345-xpath-v1",
                )
    if failures:
        counts["failures"] = failures[:5]
    return counts


def _seed_ofac(batch: _Batch, *, fetch: CorpusFetcher, run_id: str) -> dict[str, int]:
    url: str = (
        "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN_ADVANCED.XML"
    )
    excerpt = _ROOT / "packages/sources/fixtures/corpus/ofac/sdn-advanced-excerpt.xml"
    try:
        document = fetch("ofac.sdn-advanced.xml", url, "application/xml")
    except (FetchFailure, OSError, ValueError):
        # The full export is 127 MB and exceeds the source bound; the committed excerpt keeps
        # the sanctioned subgraph reproducible offline.
        document = excerpt.read_bytes()
        url = f"file://{excerpt}"
    extracted = cast(dict[str, Any], extract_sdn(document))
    version_id = _register_document(
        batch, document=document, url=url, source_id=str(OFAC_SOURCE), method="ofac-sdn-advanced-xml"
    )
    authority_ref = _uid("authority", "OFAC")
    batch.entity(authority_ref, "Jurisdiction")

    counts = {
        "parties": 0, "designations": 0, "relationships": 0,
        "unresolved_candidates": 0, "excluded_relationships": 0,
    }
    profile_refs: dict[str, str] = {}

    # BEH-043: a name overlap is not a basis for a designation. `join_sanctions` needs the
    # corpus companies GLEIF has already put in this batch, each with the LEI its own retained
    # evidence carries — never assumed, always read back off what was actually committed.
    corpus_companies: list[CorpusCompany] = []
    company_name_evidence: dict[str, str] = {}
    for alias_row in batch.aliases.values():
        if alias_row.get("alias_type") != "legal_name":
            continue
        entity_id = str(alias_row["entity_id"])
        entity_row = batch.entities.get(entity_id)
        if entity_row is None or entity_row.get("type") != "Company":
            continue
        evidence_row = batch.evidence.get(str(alias_row["evidence_id"]), {})
        lei_value = evidence_row.get("lei")
        corpus_companies.append(
            CorpusCompany(
                entity_ref=entity_id,
                lei=str(lei_value) if isinstance(lei_value, str) else None,
                name=str(alias_row["text"]),
            )
        )
        company_name_evidence.setdefault(entity_id, str(alias_row["evidence_id"]))

    designation_by_profile: dict[str, Mapping[str, Any]] = {}
    for designation in cast(Sequence[Mapping[str, Any]], extracted["designations"]):
        designation_by_profile.setdefault(str(designation["profile_id"]), designation)

    def _party_name(party: Mapping[str, Any]) -> str:
        aliases = cast(Sequence[Mapping[str, Any]], party["aliases"])
        return str(next(
            (alias["text"] for alias in aliases if alias.get("alias_type") == "legal_name"),
            aliases[0]["text"],
        ))

    sanctioned_parties: list[SanctionedParty] = []
    for party in cast(Sequence[Mapping[str, Any]], extracted["parties"]):
        profile_id = str(party["profile_id"])
        lei = party.get("lei")
        matched_designation = designation_by_profile.get(profile_id)
        sanctioned_parties.append(
            SanctionedParty(
                profile_id=profile_id,
                name=_party_name(party),
                lei=str(lei) if isinstance(lei, str) else None,
                programme=(
                    str(matched_designation["programme"])
                    if matched_designation and matched_designation.get("programme") else None
                ),
                listed_on=(
                    str(matched_designation["listed_on"])
                    if matched_designation and matched_designation.get("listed_on") else None
                ),
            )
        )
    unresolved_by_profile: dict[str, list[UnresolvedCandidate]] = {}
    for candidate in join_sanctions(sanctioned_parties, corpus=corpus_companies).unresolved:
        unresolved_by_profile.setdefault(candidate.profile_id, []).append(candidate)

    for party in cast(Sequence[Mapping[str, Any]], extracted["parties"]):
        profile_id = str(party["profile_id"])
        lei = party.get("lei")
        # An entry carrying a checksum-valid LEI *is* the corpus company (BEH-043).
        ref = company_ref(str(lei)) if isinstance(lei, str) and is_valid_lei(lei) \
            else _uid("ofac-party", profile_id)
        profile_refs[profile_id] = ref
        batch.entity(ref, str(party["entity_type"]))
        counts["parties"] += 1
        first_evidence = ""
        for alias in cast(Sequence[Mapping[str, Any]], party["aliases"]):
            offsets = cast(Mapping[str, int], alias["span"])
            start, end = int(offsets["start"]), int(offsets["end"])
            evidence_id = batch.span(
                document_version_id=version_id, source_id=str(OFAC_SOURCE), start=start, end=end,
                text=document[start:end].decode("utf-8", errors="replace"),
                group=f"ofac:{profile_id}", method="ofac-sdn-advanced-v1",
            )
            first_evidence = first_evidence or evidence_id
            batch.alias(
                entity_id=ref, text=str(alias["text"]), alias_type=str(alias["alias_type"]),
                script=str(alias["script"]), language=None, evidence_id=evidence_id,
            )
        if first_evidence:
            batch.alias(
                entity_id=authority_ref, text="US Department of the Treasury, OFAC",
                alias_type="legal_name", script="Latn", language="en", evidence_id=first_evidence,
            )

        for candidate in unresolved_by_profile.get(profile_id, []):
            candidate_evidence = company_name_evidence.get(candidate.entity_ref)
            if not first_evidence or not candidate_evidence:
                continue
            batch.review_case(
                case_type="ambiguous_identity", subject_refs=[ref],
                candidate_refs=[candidate.entity_ref],
                evidence_ids=[first_evidence, candidate_evidence],
                reason=candidate.reason, run_id=run_id,
                metadata={
                    "label": candidate.label, "authority": candidate.authority,
                    "programme": candidate.programme,
                },
            )
            counts["unresolved_candidates"] += 1

    def ofac_span(item: Mapping[str, Any], profile_id: str) -> str | None:
        """Cite the element that declares this record, never an unrelated span."""

        offsets = item.get("span")
        if not isinstance(offsets, Mapping):
            return None
        start, end = int(offsets["start"]), int(offsets["end"])
        return batch.span(
            document_version_id=version_id, source_id=str(OFAC_SOURCE), start=start, end=end,
            text=document[start:end].decode("utf-8", errors="replace"),
            group=f"ofac:{profile_id}", method="ofac-sdn-advanced-v1",
        )

    for designation in cast(Sequence[Mapping[str, Any]], extracted["designations"]):
        subject_ref = profile_refs.get(str(designation["profile_id"]))
        if subject_ref is None:
            continue
        designation_evidence = ofac_span(designation, str(designation["profile_id"]))
        if designation_evidence is None:
            continue
        batch.fact(
            subject_id=subject_ref, predicate="DESIGNATED_BY", object_id=authority_ref,
            evidence_id=designation_evidence, valid_from=designation.get("listed_on"),
            percentage_unknown_reason="A designation is not an ownership relationship.",
            qualifiers={
                "programme": designation.get("programme"),
                "list": designation.get("list_name"),
            },
            policy="ofac-structured-v1", extractor="ofac-sdn-advanced-v1",
        )
        counts["designations"] += 1

    for relationship in cast(Sequence[Mapping[str, Any]], extracted["relationships"]):
        subject = profile_refs.get(str(relationship["from_profile_id"]))
        obj = profile_refs.get(str(relationship["to_profile_id"]))
        if subject is None or obj is None or subject == obj:
            continue
        relation_evidence = ofac_span(relationship, str(relationship["from_profile_id"]))
        if relation_evidence is None:
            continue
        batch.fact(
            subject_id=subject, predicate=str(relationship["predicate"]), object_id=obj,
            evidence_id=relation_evidence,
            percentage_unknown_reason="OFAC publishes the relation, not an ownership share.",
            policy="ofac-structured-v1", extractor="ofac-sdn-advanced-v1",
        )
        counts["relationships"] += 1

    # DOM-002: a vague relation's correct output is a ReviewCase, not a vague edge. OFAC's own
    # extractor already refused to guess a predicate for these; this is the only place that
    # refusal was previously discarded.
    for excluded in cast(Sequence[Mapping[str, Any]], extracted.get("excluded_relationships", [])):
        subject = profile_refs.get(str(excluded["from_profile_id"]))
        obj = profile_refs.get(str(excluded["to_profile_id"]))
        if subject is None or obj is None or subject == obj:
            continue
        relation_evidence = ofac_span(excluded, str(excluded["from_profile_id"]))
        if relation_evidence is None:
            continue
        batch.review_case(
            case_type="conflicting_claim", subject_refs=[subject], candidate_refs=[obj],
            evidence_ids=[relation_evidence], reason=str(excluded["reason"]), run_id=run_id,
            metadata={
                "relation_label": excluded.get("relation_label"),
                "relation_type_id": excluded.get("relation_type_id"),
                "authority": "OFAC",
            },
        )
        counts["excluded_relationships"] += 1
    return counts


def _database_url() -> str:
    configured = os.environ.get("NODETRUST_CORPUS_DATABASE_URL")
    if configured:
        return configured
    values = _read_dev_environment(ensure_dev_secrets())
    return (
        "postgresql://nodetrust_bootstrap:"
        f"{quote(values['POSTGRES_PASSWORD'], safe='')}@127.0.0.1:55432/nodetrust"
    )


def _commit(payload: Mapping[str, object]) -> Mapping[str, object]:
    try:
        with psycopg.connect(_database_url()) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            row = connection.execute(
                "SELECT public.commit_corpus_batch(%s::jsonb)", (Jsonb(payload),)
            ).fetchone()
            connection.commit()
            if row is None or not isinstance(row[0], Mapping):
                raise DevCommandError("corpus commit returned an invalid result")
            return cast(Mapping[str, object], row[0])
    except psycopg.Error as error:
        raise DevCommandError(f"corpus commit failed: {error}") from error


def _commit_review_cases(payload: Mapping[str, object]) -> Mapping[str, object]:
    """Committed in the same connection as the corpus batch, right after it, for atomicity.

    A case citing evidence the batch just retained can only pass its dangling-ref trigger once
    that evidence is durably committed — hence a second statement, not a merged payload, on the
    same connection before the shared `connection.commit()`.
    """

    cases = payload.get("cases")
    if not cases:
        return {"inserted": 0, "skipped": 0}
    try:
        with psycopg.connect(_database_url()) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            row = connection.execute(
                "SELECT public.commit_review_cases(%s::jsonb)", (Jsonb(payload),)
            ).fetchone()
            connection.commit()
            if row is None or not isinstance(row[0], Mapping):
                raise DevCommandError("review case commit returned an invalid result")
            return cast(Mapping[str, object], row[0])
    except psycopg.Error as error:
        raise DevCommandError(f"review case commit failed: {error}") from error


def build_corpus_batch(
    manifest: Mapping[str, Any], *, fetch: CorpusFetcher
) -> tuple[_Batch, dict[str, object]]:
    """Walk the whole manifest with `fetch` and return the batch it derives.

    Pure with respect to the database: nothing here writes. `seed_corpus` commits the batch;
    `corpus refresh` throws the facts away and keeps the documents; `corpus delta` runs it
    twice — once over retained bytes, once over freshly fetched bytes — and diffs the results.
    """

    batch = _Batch()
    # One canonical CTR-023 record per source, shared with the research loop's commit door
    # so `sources.record` is identical whichever door wrote it first.
    for record in CANONICAL_SOURCES:
        batch.sources.setdefault(str(record["source_id"]), dict(record))

    # A corpus seed has no RunConfig (CTR-015): it is not a model-run process. This identifies
    # the traversal that raised any ReviewCase in this batch, distinct from a research run.
    run_id = str(uuid4())
    counts: dict[str, object] = {
        "gleif": _seed_gleif(batch, manifest, fetch=fetch),
        "edgar": _seed_edgar(batch, manifest, fetch=fetch),
        "ofac": _seed_ofac(batch, fetch=fetch, run_id=run_id),
    }
    return batch, counts


def seed_corpus(*, from_cache: bool = False, manifest_path: Path | None = None) -> Mapping[str, object]:
    """Seed the curated corpus from the committed manifest."""

    manifest = load_manifest(manifest_path)
    batch, counts = build_corpus_batch(manifest, fetch=cache_fetcher(from_cache=from_cache))
    committed = _commit(batch.payload())
    committed_review_cases = _commit_review_cases(batch.review_case_payload())

    return {
        "corpus_version": manifest.get("corpus_version"),
        **counts,
        "prepared": {
            "entities": len(batch.entities), "aliases": len(batch.aliases),
            "facts": len(batch.facts), "documents": len(batch.documents),
            "review_cases": len(batch.review_cases),
        },
        "committed": dict(committed),
        "committed_review_cases": dict(committed_review_cases),
    }


# Public aliases. `corpus_delta` builds the same batch shape and commits through the same
# door, and importing underscored names across modules hides that from a reader.
CorpusBatch = _Batch
corpus_database_url = _database_url
derived_uuid = _uid
commit_corpus_batch = _commit


__all__ = [
    "CorpusBatch",
    "CorpusFetcher",
    "FetchFailure",
    "commit_corpus_batch",
    "corpus_database_url",
    "derived_uuid",
    "live_fetcher",
    "build_corpus_batch",
    "cache_fetcher",
    "company_ref",
    "load_manifest",
    "retained_path",
    "seed_corpus",
]
