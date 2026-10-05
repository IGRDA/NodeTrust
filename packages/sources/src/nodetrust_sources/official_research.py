"""Official discovery targets. Retrieval still goes exclusively through the Source port."""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import urlsplit

# Landing pages and publication hosts, not third-party pre-linked reference graphs.
AUTHORITIES: dict[str, tuple[str, ...]] = {
    "US": ("ofac.treasury.gov", "sanctionslist.ofac.treas.gov"),
    "EU": ("finance.ec.europa.eu", "eur-lex.europa.eu", "data.europa.eu", "sanctionsmap.eu"),
    "UK": ("gov.uk", "assets.publishing.service.gov.uk", "sanctionslist.fcdo.gov.uk"),
    "UN": ("main.un.org", "scsanctions.un.org"),
}


def authority_for_url(url: str) -> str | None:
    host = (urlsplit(url).hostname or "").lower()
    for authority, hosts in AUTHORITIES.items():
        if host in hosts or any(host.endswith("." + item) for item in hosts):
            return authority
    return None


def sanctions_queries(question: str) -> list[str]:
    return [
        f"{question} sanctions designation site:ofac.treasury.gov",
        f"{question} restrictive measures sanctions site:eur-lex.europa.eu",
        f"{question} UK Sanctions List designation site:gov.uk",
        f"{question} Security Council consolidated sanctions list site:main.un.org",
    ]


def source_coverage(
    urls: Iterable[str], attempted: Iterable[str], checked_at: str
) -> list[dict[str, object]]:
    retained = list(urls)
    tried = list(attempted)
    return [
        {
            "authority": authority,
            "status": "documents_retrieved"
            if any(authority_for_url(u) == authority for u in retained)
            else "retrieval_incomplete"
            if any(authority_for_url(u) == authority for u in tried)
            else "not_checked",
            "checked_at": checked_at
            if any(authority_for_url(u) == authority for u in tried)
            else None,
            "source_urls": [u for u in retained if authority_for_url(u) == authority],
            "notice": "Document retrieval is not a complete list screening or an all-clear result.",
        }
        for authority in AUTHORITIES
    ]
