"""The canonical CTR-023 source records for the corpus sources.

Both write doors — `commit_corpus_batch` (seeding) and `commit_claimset` (the research loop) —
insert sources, and `commit_claimset` treats `sources.record` as immutable: a second door
writing a differently-shaped record for the same `source_id` is rejected outright. That guard
is correct, so the fix is one definition rather than two shapes.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, Final, cast
from uuid import NAMESPACE_URL, uuid5

GLEIF_SOURCE_ID: Final = str(uuid5(NAMESPACE_URL, "nodetrust:source:gleif"))
EDGAR_SOURCE_ID: Final = str(uuid5(NAMESPACE_URL, "nodetrust:source:sec-edgar"))
OFAC_SOURCE_ID: Final = str(uuid5(NAMESPACE_URL, "nodetrust:source:ofac-sdn"))

_VALID_FROM: Final = "2026-01-01T00:00:00Z"


def _record(
    *,
    source_id: str,
    key: str,
    name: str,
    kind: str,
    terms_url: str,
    licence_id: str,
    licence_name: str,
    jurisdictions: list[str],
    predicates: list[str],
) -> dict[str, Any]:
    return {
        "source_id": source_id,
        "source_key": key,
        "source_version": 1,
        "name": name,
        "kind": kind,
        "adapter": {"adapter_id": key, "adapter_version": "1.0.0", "transport": "https"},
        "eligibility": {
            "source_class": "primary",
            "producer_use": "evidence",
            "policy_version": "source-policy-1",
            "reason": "Public official register approved for evidence.",
        },
        "predicate_authority": [
            {"predicate": predicate, "authority": "authoritative"} for predicate in predicates
        ],
        "independence": {
            "state": "known",
            "derivation": "origin",
            "independence_group": key,
            "source_family": key,
            "origin_source_ids": [source_id],
            "derived_from_source_ids": [],
            "assessment_method": "declared",
            "policy_version": "independence-policy-1",
            "unknown_reason": None,
        },
        "legal": {
            "access": {
                "classification": "public",
                "content_login_required": False,
                "terms_url": terms_url,
            },
            "licence": {
                "state": "known",
                "identifier": licence_id,
                "name": licence_name,
                "terms_url": terms_url,
                "redistribution": "citation_only",
                "retention": "project_lifetime",
                "attribution_required": True,
                "unknown_reason": None,
            },
            "robots": {
                "state": "not_applicable",
                "checked_at": None,
                "user_agent": None,
                "unknown_reason": None,
            },
            "terms": {
                "status": "accepted",
                "url": terms_url,
                "version": "2026-01",
                "reviewed_at": _VALID_FROM,
                "unknown_reason": None,
            },
        },
        "coverage": {
            "jurisdiction_scope": "explicit",
            "jurisdictions": jurisdictions,
            "jurisdiction_unknown_reason": None,
            "languages": ["en"],
            "language_unknown_reason": None,
        },
        "validity": {
            "valid_from": _VALID_FROM,
            "valid_from_unknown_reason": None,
            "valid_to": None,
            "valid_to_state": "open",
            "valid_to_unknown_reason": None,
        },
        "status": {"state": "active", "reason": None},
    }


GLEIF_SOURCE: Final = _record(
    source_id=GLEIF_SOURCE_ID,
    key="gleif",
    name="GLEIF Level 1 and Level 2",
    kind="registry",
    terms_url="https://www.gleif.org/en/meta/gleif-data-licensing",
    licence_id="CC0-1.0",
    licence_name="Creative Commons CC0 1.0",
    jurisdictions=["GLOBAL"],
    predicates=["DIRECT_PARENT_OF", "ULTIMATE_PARENT_OF", "REGISTERED_AT", "HEADQUARTERED_AT"],
)

EDGAR_SOURCE: Final = _record(
    source_id=EDGAR_SOURCE_ID,
    key="sec",
    name="SEC EDGAR ownership filings",
    kind="filing_system",
    terms_url="https://www.sec.gov/os/webmaster-faq#developers",
    licence_id="public-domain",
    licence_name="US Government public domain",
    jurisdictions=["US"],
    predicates=["DIRECTOR_OF", "OFFICER_OF"],
)

OFAC_SOURCE: Final = _record(
    source_id=OFAC_SOURCE_ID,
    key="ofac",
    name="OFAC Specially Designated Nationals list",
    kind="registry",
    terms_url="https://ofac.treasury.gov/",
    licence_id="public-domain",
    licence_name="US Government public domain",
    jurisdictions=["US"],
    predicates=["DESIGNATED_BY", "OWNED_OR_CONTROLLED_BY"],
)

# These records name original publications; they do not import reference graphs.
_ENFORCEMENT_PREDICATES: Final = [
    "FINED_BY",
    "SETTLED_WITH",
    "BANNED_BY",
    "DEBARRED_BY",
    "SUBJECT_TO_PROCEEDING_BY",
]
EU_SOURCE: Final = _record(
    source_id=str(uuid5(NAMESPACE_URL, "nodetrust:source:eu-official-publications")),
    key="eu-official-publications",
    name="European Union official legal publications",
    kind="registry",
    terms_url="https://eur-lex.europa.eu/content/legal-notice/legal-notice.html",
    licence_id="EU-2011-833",
    licence_name="EU document reuse policy; document exceptions apply",
    jurisdictions=["EU"],
    predicates=["DESIGNATED_BY", *_ENFORCEMENT_PREDICATES],
)
UK_SOURCE: Final = _record(
    source_id=str(uuid5(NAMESPACE_URL, "nodetrust:source:uk-sanctions-list")),
    key="uk-sanctions-list",
    name="UK Sanctions List and official government notices",
    kind="registry",
    terms_url="https://www.gov.uk/help/reuse-govuk-content",
    licence_id="OGL-3.0",
    licence_name="Open Government Licence v3.0; document exceptions apply",
    jurisdictions=["GB"],
    predicates=["DESIGNATED_BY", *_ENFORCEMENT_PREDICATES],
)
UN_SOURCE: Final = _record(
    source_id=str(uuid5(NAMESPACE_URL, "nodetrust:source:un-security-council")),
    key="un-security-council",
    name="UN Security Council sanctions publications",
    kind="registry",
    terms_url="https://www.un.org/en/about-us/terms-of-use",
    licence_id="UN-terms-of-use",
    licence_name="United Nations terms of use; citation only",
    jurisdictions=["GLOBAL"],
    predicates=["DESIGNATED_BY"],
)

CANONICAL_SOURCES: Final = (GLEIF_SOURCE, EDGAR_SOURCE, OFAC_SOURCE)

__all__ = [
    "CANONICAL_SOURCES",
    "EDGAR_SOURCE",
    "EDGAR_SOURCE_ID",
    "GLEIF_SOURCE",
    "GLEIF_SOURCE_ID",
    "OFAC_SOURCE",
    "OFAC_SOURCE_ID",
]


def web_source_registry() -> dict[str, dict[str, object]]:
    supplied = os.environ.get("NODETRUST_SOURCE_REGISTRY")
    if supplied:
        return cast(dict[str, dict[str, object]], json.loads(Path(supplied).read_text()))
    result = {}
    for host, record in [
        ("api.gleif.org", GLEIF_SOURCE),
        ("www.sec.gov", EDGAR_SOURCE),
        ("data.sec.gov", EDGAR_SOURCE),
        ("ofac.treasury.gov", OFAC_SOURCE),
        ("sanctionslist.ofac.treas.gov", OFAC_SOURCE),
        ("eur-lex.europa.eu", EU_SOURCE),
        ("finance.ec.europa.eu", EU_SOURCE),
        ("data.europa.eu", EU_SOURCE),
        ("www.gov.uk", UK_SOURCE),
        ("gov.uk", UK_SOURCE),
        ("assets.publishing.service.gov.uk", UK_SOURCE),
        ("sanctionslist.fcdo.gov.uk", UK_SOURCE),
        ("search-uk-sanctions-list.service.gov.uk", UK_SOURCE),
        ("main.un.org", UN_SOURCE),
        ("scsanctions.un.org", UN_SOURCE),
    ]:
        value = copy.deepcopy(record)
        value["source_id"] = str(uuid5(NAMESPACE_URL, "nodetrust:source:web:" + host))
        value["source_key"] = "web-" + host.replace(".", "-")
        value["independence"]["origin_source_ids"] = [value["source_id"]]
        value["adapter"] = {
            "adapter_id": "web-fetch",
            "adapter_version": "1.0.0",
            "transport": "html",
        }
        value["legal"]["robots"] = {
            "state": "unknown",
            "checked_at": None,
            "user_agent": None,
            "unknown_reason": "The Source port checks robots at retrieval time.",
        }
        # Expanded web authority gets a new identity so retained source records stay immutable.
        value["source_id"] = str(
            uuid5(NAMESPACE_URL, "nodetrust:source:web:intelligence-1:" + host)
        )
        value["source_key"] += "-intelligence-1"
        value["independence"]["origin_source_ids"] = [value["source_id"]]
        value["legal"]["terms"]["reviewed_at"] = "2026-09-19T00:00:00Z"
        value["legal"]["terms"]["version"] = "2026-09"
        if record is OFAC_SOURCE or record is EDGAR_SOURCE:
            value["predicate_authority"].extend(
                {"predicate": predicate, "authority": "authoritative"}
                for predicate in _ENFORCEMENT_PREDICATES
            )
        if record is GLEIF_SOURCE or record is EU_SOURCE or record is UN_SOURCE:
            value["coverage"]["jurisdiction_scope"] = "global"
            value["coverage"]["jurisdictions"] = []
        result[host] = value
    return result
