"""Deterministic SEC EDGAR ownership extraction (ADR-0061, FR-104).

Forms 3, 4 and 5 are the one place US officer and director relationships are published as
structured data with a stable identifier for the person. Reading a labelled XML element is
not an inference, so no model and no entailment judge is in this path — the same reasoning
ADR-0061 applies to GLEIF.
"""

from __future__ import annotations

import xml.etree.ElementTree as ElementTree
from collections.abc import Mapping
from typing import Final
from xml.sax.saxutils import escape

EXTRACTION_METHOD: Final = "edgar-form345-xpath-v1"

# SEC writes `true`/`1` and simply omits the element when the flag does not hold. Testing for
# `== "1"` therefore finds nobody at all, which is exactly the shape a captured fixture revealed.
_TRUE: Final = frozenset({"true", "1", "y", "yes"})


def _text(root: ElementTree.Element, path: str) -> str | None:
    element = root.find(path)
    if element is None or element.text is None:
        return None
    value = element.text.strip()
    return value or None


def _flag(root: ElementTree.Element, path: str) -> bool:
    value = _text(root, path)
    return value is not None and value.lower() in _TRUE


def _span(document: bytes, tag: str, value: str) -> dict[str, int]:
    """Byte range of `value` inside its own `<tag>` element in the retained filing.

    The parser hands back unescaped text, but the document holds the escaped form —
    "JPMORGAN CHASE & CO." is `JPMORGAN CHASE &amp; CO.` on the wire. The span must address
    the bytes that are actually retained, so the escaped form is what is located.
    """

    for candidate in (escape(value), value):
        encoded = candidate.encode("utf-8")
        start = document.find(f"<{tag}>".encode() + encoded)
        if start >= 0:
            value_start = start + len(tag) + 2
            return {"start": value_start, "end": value_start + len(encoded)}
    raise ValueError(f"EDGAR value for <{tag}> has no exact retained byte span")


def extract_ownership_filing(document: bytes) -> dict[str, object]:
    """Turn one retained Form 3/4/5 into evidence-addressable people and role facts."""

    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError as error:
        raise ValueError("EDGAR ownership filing is not well-formed XML") from error
    if root.tag != "ownershipDocument":
        raise ValueError("EDGAR document is not an ownership filing")

    issuer_cik = _text(root, "issuer/issuerCik")
    issuer_name = _text(root, "issuer/issuerName")
    if issuer_cik is None or issuer_name is None:
        raise ValueError("EDGAR ownership filing names no issuer")
    period = _text(root, "periodOfReport")

    issuer: dict[str, object] = {
        "cik": issuer_cik,
        "name": issuer_name,
        "ticker": _text(root, "issuer/issuerTradingSymbol"),
        "span": _span(document, "issuerName", issuer_name),
    }

    people: list[dict[str, object]] = []
    relationships: list[dict[str, object]] = []
    for owner in root.findall("reportingOwner"):
        name = _text(owner, "reportingOwnerId/rptOwnerName")
        cik = _text(owner, "reportingOwnerId/rptOwnerCik")
        if name is None or cik is None:
            # No stable identifier means no person we are willing to name (INV-107).
            continue
        people.append({"cik": cik, "name": name, "span": _span(document, "rptOwnerName", name)})

        title = _text(owner, "reportingOwnerRelationship/officerTitle")
        for path, predicate, role_title in (
            ("reportingOwnerRelationship/isDirector", "DIRECTOR_OF", None),
            ("reportingOwnerRelationship/isOfficer", "OFFICER_OF", title),
        ):
            if not _flag(owner, path):
                continue
            tag = path.rsplit("/", 1)[1]
            declared = _text(owner, path)
            relationships.append(
                {
                    "predicate": predicate,
                    "person_cik": cik,
                    "person_name": name,
                    "issuer_cik": issuer_cik,
                    "issuer_name": issuer_name,
                    "role_title": role_title,
                    "valid_from": period,
                    "pointer": f"/ownershipDocument/reportingOwner/{path}",
                    "span": _span(document, tag, declared) if declared else issuer["span"],
                }
            )

    return {
        "extraction_method": EXTRACTION_METHOD,
        "issuer": issuer,
        "people": people,
        "relationships": relationships,
    }


def issuer_filings(submissions: Mapping[str, object], *, forms: tuple[str, ...]) -> list[dict[str, str]]:
    """Select ownership filings from a retained `data.sec.gov` submissions index.

    `primaryDocument` points at the *rendered* document (`xslF345X06/form4.xml`); the
    machine-readable XML is the same filename without that prefix.
    """

    filings = submissions.get("filings")
    if not isinstance(filings, Mapping):
        return []
    recent = filings.get("recent")
    if not isinstance(recent, Mapping):
        return []
    accessions = recent.get("accessionNumber")
    types = recent.get("form")
    dates = recent.get("filingDate")
    documents = recent.get("primaryDocument")
    if not all(isinstance(value, list) for value in (accessions, types, dates, documents)):
        return []
    assert isinstance(accessions, list) and isinstance(types, list)
    assert isinstance(dates, list) and isinstance(documents, list)

    selected: list[dict[str, str]] = []
    for accession, form, date, document in zip(accessions, types, dates, documents, strict=False):
        if form not in forms:
            continue
        if not isinstance(accession, str) or not isinstance(document, str):
            continue
        selected.append(
            {
                "accession": accession.replace("-", ""),
                "form": str(form),
                "filed": str(date),
                "document": document.rsplit("/", 1)[-1],
            }
        )
    return selected
